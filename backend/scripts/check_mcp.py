"""Live SDK smoke check. Creates one isolated eval user and cancels a simulated order."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from importlib.metadata import version

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

REQUIRED = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


async def eval_token(base_url, **overrides):
    async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
        response = await client.post(base_url + "/api/eval/token", json=PROFILE | overrides)
        response.raise_for_status()
        body = response.json()
        if set(body) != {"token"} or not body["token"]:
            raise RuntimeError("Invalid evaluator response")
        return body["token"]


@asynccontextmanager
async def connect(base_url, token):
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + token}, follow_redirects=False, trust_env=False,
        timeout=30,
    ) as http:
        async with streamable_http_client(base_url + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                yield session, init


async def call(session, name, **arguments):
    result = await session.call_tool(name, arguments)
    if result.isError or result.structuredContent is None:
        code = (result.structuredContent or {}).get("code", "MISSING_RESULT")
        raise RuntimeError(f"{name} failed: {code}")
    return result.structuredContent


async def smoke(base_url):
    token = await eval_token(base_url)
    async with connect(base_url, token) as (session, init):
        tools = (await session.list_tools()).tools
        names = {tool.name for tool in tools}
        if not REQUIRED <= names:
            raise RuntimeError(f"Missing tools: {REQUIRED - names}")
        for tool in tools:
            if not tool.outputSchema or "user_id" in tool.inputSchema["properties"]:
                raise RuntimeError(f"Unexpected schema for {tool.name}")
        print("SDK", version("mcp"), "protocol", init.protocolVersion, "server", init.serverInfo.name)
        print("Discovered", len(tools), "typed tools:", ", ".join(sorted(names)))
        results = await call(session, "search_restaurants", query="dosa")
        menu = await call(session, "get_menu", restaurant_id="R001")
        if not results["count"] or not any(d["dish_id"] == "D0001" for d in menu["dishes"]):
            raise RuntimeError("Original catalogue lookup failed")
        await call(session, "add_to_cart", dish_id="D0001")
        cart = await call(session, "view_cart")
        preview = await call(session, "preview_order")
        if cart["total"] != 343 or preview["total"] != cart["total"] or preview["requires_extra_approval"]:
            raise RuntimeError("Unexpected checkout terms")
        # Explicit simulated approval by this test harness only.
        order = await call(session, "place_order", confirmation_id=preview["confirmation_id"])
        status = await call(session, "track_order", order_id=order["order_id"])
        cancelled = await call(session, "cancel_order", order_id=order["order_id"])
        if cancelled["status"] != "CANCELLED" or (await call(session, "view_cart"))["items"]:
            raise RuntimeError("Unexpected cancellation or cart state")
        print("R001 D0001 INR", cart["total"], status["status"], "->", cancelled["status"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    base = parser.parse_args().base_url.rstrip("/")
    url = httpx.URL(base)
    if url.scheme != "https" and url.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Use HTTPS outside localhost")
    asyncio.run(smoke(base))
