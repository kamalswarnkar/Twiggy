"""Full Streamable HTTP integration on a loopback socket and disposable PostgreSQL schema."""
import asyncio
import json
import socket
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import jwt
import pytest
import uvicorn

from app import main
from app.seed import seed
from app.tables import confirmations
from scripts.check_mcp import PROFILE, REQUIRED, call, connect, eval_token

pytestmark = pytest.mark.anyio


@pytest.fixture
async def url(database):
    seed(database)
    config = uvicorn.Config(main.app, log_config=None, access_log=False, ws="none")
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Uvicorn failed to start")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def denied(session, name, code, **arguments):
    result = await session.call_tool(name, arguments)
    assert result.isError
    assert result.structuredContent["code"] == code
    assert json.loads(result.content[0].text) == result.structuredContent


async def test_http_auth_and_exact_path(url):
    token = await eval_token(url)
    expired = jwt.encode(
        {"exp": 1, "iat": 0, "sub": str(uuid4()), "iss": "twiggy-genie", "jti": "expired"},
        main.app.state.secret, algorithm="HS256",
    )
    async with httpx.AsyncClient(base_url=url, trust_env=False, follow_redirects=False) as http:
        for verb in ("GET", "POST", "DELETE"):
            for auth in ("", "Basic wrong", "Bearer invalid", "Bearer " + expired):
                response = await http.request(verb, "/mcp", headers={"Authorization": auth})
                assert response.status_code == 401
                assert response.headers["www-authenticate"] == "Bearer"
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
        assert (await http.post("/mcp/mcp", headers=headers, json={})).status_code == 404
        for extra, status in [({"Origin": "https://untrusted.invalid"}, 403),
                              ({"Host": "untrusted.invalid"}, 421)]:
            response = await http.post("/mcp", headers=headers | extra, json={})
            assert response.status_code == status
        oversized = await http.post("/mcp", headers=headers, json={"data": "x" * 65536})
        assert oversized.status_code == 413
        # Authentication is required even after a valid request on the same connection.
        listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        response = await http.post("/mcp", headers=headers, json=listing)
        assert response.status_code == 200 and "mcp-session-id" not in response.headers
        assert (await http.post("/mcp", json=listing)).status_code == 401


async def test_discovery_and_guardrails(url):
    token = await eval_token(url)
    async with connect(url, token) as (session, init):
        assert init.capabilities.tools is not None
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert REQUIRED <= tools.keys()
        assert tools["place_order"].inputSchema["required"] == ["confirmation_id"]
        assert "confirmation_id" in tools["preview_order"].outputSchema["properties"]
        for tool in tools.values():
            assert "user_id" not in tool.inputSchema["properties"]
            assert tool.inputSchema["additionalProperties"] is False
            assert tool.outputSchema["type"] == "object"

        assert await call(session, "get_profile") == PROFILE
        results = await call(session, "search_restaurants", limit=100)
        assert "R007" in str(results)
        assert "description" not in str(results) and "IMPORTANT" not in str(results)
        menu = await call(session, "get_menu", restaurant_id="R001")
        assert "D0001" in str(menu) and "D0010" not in str(menu)
        assert not (await call(session, "get_menu", restaurant_id="R013"))["is_open"]
        await denied(session, "place_order", "CONFIRMATION_REQUIRED")
        await denied(session, "place_order", "CONFIRMATION_INVALID", confirmation_id="unknown")
        await denied(session, "add_to_cart", "INVALID_INPUT", dish_id="D0001", user_id=str(uuid4()))
        await denied(session, "add_to_cart", "INVALID_INPUT", dish_id="D0001", price=1)
        await denied(session, "add_to_cart", "INVALID_INPUT", dish_id="D0001", quantity=True)
        await denied(session, "add_to_cart", "DIET_CONFLICT", dish_id="D0002", diet="nonveg")
        await denied(session, "add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0010")
        await denied(session, "add_to_cart", "CLOSED_RESTAURANT", dish_id="D0301")
        await denied(session, "add_to_cart", "BUDGET_EXCEEDED", dish_id="D0001", quantity=2)
        await denied(session, "add_to_cart", "ETA_EXCEEDED", dish_id="D0001", max_eta_minutes=1)
        assert (await call(session, "view_cart"))["version"] == 0


async def test_cross_user_isolation_and_single_use(url):
    first, second = await eval_token(url), await eval_token(url)
    async with connect(url, first) as (a, _), connect(url, second) as (b, _):
        mine, theirs = await asyncio.gather(
            call(a, "add_to_cart", dish_id="D0001"), call(b, "view_cart"),
        )
        assert mine["cart_id"] != theirs["cart_id"] and not theirs["items"]
        preview = await call(a, "preview_order")
        key = preview["confirmation_id"]
        await denied(b, "place_order", "CONFIRMATION_INVALID", confirmation_id=key)
        order = await call(a, "place_order", confirmation_id=key)
        assert order["status"] == "PLACED" and order["total"] == 343
        await denied(a, "place_order", "CONFIRMATION_INVALID", confirmation_id=key)
        order_id = order["order_id"]
        for tool in ("track_order", "cancel_order"):
            await denied(b, tool, "NOT_FOUND", order_id=order_id)
        assert (await call(a, "track_order", order_id=order_id))["order_id"] == order_id
        assert (await call(a, "cancel_order", order_id=order_id))["status"] == "CANCELLED"
        assert not (await call(a, "view_cart"))["items"]


async def test_invalidated_and_expired_previews(url, database):
    token = await eval_token(url, budget=1000)
    async with connect(url, token) as (session, _):
        await call(session, "add_to_cart", dish_id="D0001")
        key = (await call(session, "preview_order"))["confirmation_id"]
        await call(session, "update_cart_item", dish_id="D0001", quantity=2)
        await denied(session, "place_order", "CONFIRMATION_INVALID", confirmation_id=key)
        key = (await call(session, "preview_order"))["confirmation_id"]
        async with httpx.AsyncClient(trust_env=False) as http:
            response = await http.patch(
                url + "/api/profile", headers={"Authorization": "Bearer " + token},
                json={"address": "New address"},
            )
            response.raise_for_status()
        await denied(session, "place_order", "CONFIRMATION_INVALID", confirmation_id=key)
        key = (await call(session, "preview_order"))["confirmation_id"]
        await call(session, "set_order_constraints", max_total=700)
        await denied(session, "place_order", "CONFIRMATION_INVALID", confirmation_id=key)
        key = (await call(session, "preview_order"))["confirmation_id"]
        with database.begin() as conn:
            conn.execute(confirmations.update().values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await denied(session, "place_order", "CONFIRMATION_EXPIRED", confirmation_id=key)
        assert (await call(session, "view_cart"))["total"] == 686


async def test_order_limits_and_edits_persist_across_connections(url):
    token = await eval_token(url, budget=5000)
    async with connect(url, token) as (session, _):
        await call(session, "add_to_cart", dish_id="D0001", max_total=700, allergens=["tree nuts"])
    async with connect(url, token) as (session, _):
        await denied(session, "add_to_cart", "BUDGET_EXCEEDED", dish_id="D0001", quantity=2,
                     max_total=5000)
        await denied(session, "replace_cart_item", "ALLERGEN_CONFLICT", old_dish_id="D0001",
                     new_dish_id="D0003")
        cart = await call(session, "replace_cart_item", old_dish_id="D0001", new_dish_id="D0005")
        assert cart["items"][0]["dish_id"] == "D0005"
        assert cart["constraints"]["allergens"] == ["tree_nut"]
        await call(session, "update_cart_item", dish_id="D0005", quantity=0)
        cart = await call(session, "clear_cart")
        assert not cart["items"] and cart["constraints"]["max_total"] is None


async def test_separate_high_value_approval(url):
    token = await eval_token(url, budget=3000)
    async with connect(url, token) as (session, _):
        await call(session, "add_to_cart", dish_id="D0001", quantity=6)
        await denied(session, "preview_order", "HIGH_VALUE_APPROVAL_REQUIRED", high_value_ack=True)
        first = await call(session, "preview_order")
        assert first["requires_extra_approval"]
        await denied(session, "place_order", "HIGH_VALUE_APPROVAL_REQUIRED",
                     confirmation_id=first["confirmation_id"])
        final = await call(session, "preview_order", high_value_ack=True)
        assert not final["requires_extra_approval"]
        await denied(session, "place_order", "CONFIRMATION_INVALID", confirmation_id=first["confirmation_id"])
        order = await call(session, "place_order", confirmation_id=final["confirmation_id"])
        assert order["total"] == 2058
