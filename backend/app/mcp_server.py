"""Authenticated MCP transport and typed adapters for the commerce service."""
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from anyio import to_thread
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import auth, catalogue, orders
from .commerce import Commerce
from .errors import Problem, unauthorized
from .schemas import (
    Add, Approval, Cart, Constraints, Dish, DishID, EditLimits, EvalProfile, Filters, Input, Menu,
    Order, Place, Preview, Quantity, Results, Swap, Update,
)

logger = logging.getLogger(__name__)
server = Server("twiggy-genie")


class MenuInput(Filters):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")
    limit: int = Field(default=25, ge=1, le=100)


class EditInput(Update):
    dish_id: DishID


class OrderInput(Input):
    order_id: UUID


class FavouriteInput(EditLimits):
    quantity: Quantity = 1


class Favourites(BaseModel):
    items: list[Dish]


class ConstraintInput(Constraints):
    expected_version: int | None = Field(default=None, ge=0)


def patch_constraints(session, args):
    if args.expected_version is not None and args.expected_version != session.version:
        raise Problem("CART_CHANGED", "Review your updated cart before changing limits")
    patch = args.model_dump(exclude_unset=True, exclude={"expected_version"})
    return session.set_constraints(Constraints.model_validate(patch))


@dataclass(frozen=True)
class Adapter:
    description: str
    arguments: type[Input]
    output: type[BaseModel]
    execute: Callable
    write: bool = False


def public_profile(session, args):
    # Limit agent-facing data to ordering preferences. No address or coordinates.
    return EvalProfile(**session.profile.model_dump(include=set(EvalProfile.model_fields)))


TOOLS = {
    "search_restaurants": Adapter(
        "Find open restaurants in your city with eligible dishes, IDs, INR prices and ETA. "
        "Allergens are exclusions. Filters are exploratory. Persist limits with set_order_constraints.",
        Filters, Results, catalogue.search,
    ),
    "get_menu": Adapter(
        "List eligible dishes by original restaurant_id. Closed restaurants have empty menus.",
        MenuInput, Menu, lambda s, a: catalogue.search(s, a, a.restaurant_id),
    ),
    "add_to_cart": Adapter(
        "Increment quantity by original dish_id. Optional limits tighten the whole order. "
        "Use one restaurant per cart. Prices and restrictions are checked by the server.",
        Add, Cart, Commerce.add, write=True,
    ),
    "view_cart": Adapter(
        "Read your current items, quantities, INR total, ETA, constraints and any blocked reason.",
        Input, Cart, lambda s, a: s.view(),
    ),
    "preview_order": Adapter(
        "Revalidate and display the cart. Returns a five-minute confirmation_id. "
        "If requires_extra_approval, first obtain separate approval of the high amount, "
        "then repeat with high_value_ack=true. Wait for final approval before placing.",
        Approval, Preview, lambda s, a: orders.preview(s, a.high_value_ack), write=True,
    ),
    "place_order": Adapter(
        "Only after explicit approval, use the latest single-use confirmation_id to place "
        "the simulated order. Returns order_id. Never retry blindly.",
        Place, Order, lambda s, a: orders.place(s, a.confirmation_id), write=True,
    ),
    "track_order": Adapter(
        "Look up your order_id for current delivery status and timeline.",
        OrderInput, Order, lambda s, a: orders.track(s, a.order_id),
    ),
    "cancel_order": Adapter(
        "Cancel your PLACED or ACCEPTED order by order_id only after user confirmation.",
        OrderInput, Order, lambda s, a: orders.track(s, a.order_id, cancel=True), write=True,
    ),
    "get_profile": Adapter(
        "Read city, diet, allergen exclusions and default INR budget.", Input, EvalProfile, public_profile,
    ),
    "get_favourites": Adapter(
        "Suggest up to three dishes from your delivered orders that fit your current cart, "
        "profile and optional tighter limits. Prices are current per serving. No cart changes.",
        FavouriteInput, Favourites, orders.favourites,
    ),
    "set_order_constraints": Adapter(
        "Patch current order limits. Omitted fields persist. Allergens are extra exclusions. "
        "Change limits only as requested. An explicit budget_override in INR requires "
        "acknowledge_budget=true after approval and cannot bypass max_total.",
        ConstraintInput, Cart, patch_constraints, write=True,
    ),
    "update_cart_item": Adapter(
        "Set the absolute quantity of a cart dish. Zero removes that dish. Reductions always "
        "succeed. Check blocked_reason for anything left that still breaks a limit.",
        EditInput, Cart, lambda s, a: s.update(a.dish_id, a.quantity, a), write=True,
    ),
    "replace_cart_item": Adapter(
        "Atomically swap old_dish_id for new_dish_id, retaining quantity unless specified.",
        Swap, Cart, Commerce.swap, write=True,
    ),
    "clear_cart": Adapter(
        "Remove all items and reset order constraints only when requested.",
        Input, Cart, lambda s, a: s.clear(), write=True,
    ),
}


@server.list_tools()
async def list_tools():
    return [
        types.Tool(
            name=name, description=tool.description,
            inputSchema=tool.arguments.model_json_schema(),
            outputSchema=tool.output.model_json_schema(mode="serialization"),
            annotations=types.ToolAnnotations(
                readOnlyHint=not tool.write, destructiveHint=tool.write, openWorldHint=False,
            ),
        )
        for name, tool in TOOLS.items()
    ]


def run_tool(engine, uid, tool, data):
    # One worker owns the full transaction, including serialization before commit.
    with engine.begin() as conn:
        session = Commerce(conn, uid, write=tool.write)
        result = tool.output.model_validate(tool.execute(session, data))
        return result.model_dump(mode="json")


def failure(code, message, details=None):
    error = {"code": code, "message": message}
    if details:
        error["details"] = details
    return types.CallToolResult(
        isError=True, structuredContent=error,
        content=[types.TextContent(type="text", text=json.dumps(error))],
    )


# Pydantic validates the same models used for discovery. The SDK's default
# input validator can echo rejected secrets and rejects supported allergen aliases.
@server.call_tool(validate_input=False)
async def call_tool(name, arguments):
    tool = TOOLS.get(name)
    if not tool:
        return failure("UNKNOWN_TOOL", "Use a tool listed by tools/list")
    try:
        data = tool.arguments.model_validate_json(json.dumps(arguments), strict=True)
    except ValidationError:
        if name == "place_order" and not arguments.get("confirmation_id"):
            return failure("CONFIRMATION_REQUIRED", "Preview the cart and supply confirmation_id")
        return failure("INVALID_INPUT", "Check the required fields, types and allowed values")
    try:
        request = server.request_context.request
        return await to_thread.run_sync(
            run_tool, request.app.state.engine, request.state.uid, tool, data,
        )
    except Problem as exc:
        return failure(exc.code, exc.message, exc.details)
    except Exception as exc:
        # The SDK would otherwise send exception text to the untrusted caller.
        logger.error("MCP %s failed (%s)", name, type(exc).__name__)
        return failure("INTERNAL_ERROR", "Tool failed. Check current state before retrying.")


def make_manager(settings):
    def entries(value):
        return [item.strip() for item in value.split(",") if item.strip()]

    return StreamableHTTPSessionManager(
        app=server, stateless=True, json_response=True, max_request_body_size=64 * 1024,
        security_settings=TransportSecuritySettings(
            allowed_hosts=entries(settings.mcp_allowed_hosts),
            allowed_origins=entries(settings.mcp_allowed_origins),
        ),
    )


class MCPTransport:
    """Exact ASGI route. Authenticate before SDK initialization, discovery or calls."""

    async def __call__(self, scope, receive, send):
        request = Request(scope)
        state = request.app.state
        headers = request.headers.getlist("authorization")
        parts = headers[0].split() if len(headers) == 1 else []
        try:
            if len(parts) != 2 or parts[0].lower() != "bearer":
                raise unauthorized()
            request.state.uid = auth.verify(parts[1], state.secret)
        except Problem:
            response = JSONResponse(
                {"code": "UNAUTHORIZED", "message": "Valid bearer token required"},
                status_code=401, headers={"WWW-Authenticate": "Bearer"},
            )
            return await response(scope, receive, send)
        await state.mcp.handle_request(scope, receive, send)
