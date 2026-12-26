"""External HTTPS and persistence check. Retain credentials in memory only."""
import argparse
import asyncio
import secrets

import httpx

from scripts.check_chat import send, values
from scripts.check_mcp import PROFILE, call, connect, eval_token


async def check(origin, pause):
    async with httpx.AsyncClient(base_url=origin, trust_env=False, timeout=45,
                                 follow_redirects=False) as api:
        root = await api.get("/")
        assert root.status_code == 200 and "Twiggy Genie" in root.text
        assert (await api.get("/healthz")).json() == {"status": "ok"}
        for url in ("/api/cart", "/api/orders", "/api/chat", "/mcp"):
            assert (await api.get(url)).status_code == 401
        assert (await api.post("/mcp", headers={"Authorization": "Bearer invalid"})).status_code == 401
        for site in (origin, "https://untrusted.invalid"):
            response = await api.options("/api/chat", headers={
                "Origin": site, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, content-type",
            })
            allowed = response.headers.get("access-control-allow-origin")
            assert allowed == (origin if site == origin else None)
        print("Public UI, health, auth and CORS checks passed")
        credentials = {"email": f"check-{secrets.token_hex(10)}@example.org",
                       "password": secrets.token_urlsafe(24)}
        account = {**PROFILE, **credentials, "budget": 3000, "address": "Simulation only"}
        signup = (await api.post("/api/auth/signup", json=account)).raise_for_status()
        assert "no-store" in signup.headers["cache-control"]
        token = signup.json()["token"]
        api.headers["Authorization"] = "Bearer " + token
        other = await eval_token(origin)
        async with connect(origin, token) as (session, _), connect(origin, other) as (second, _):
            for dish, code in (("D0010", "ALLERGEN_CONFLICT"), ("D0002", "DIET_CONFLICT"),
                               ("D0301", "CLOSED_RESTAURANT")):
                response = await session.call_tool("add_to_cart", {"dish_id": dish})
                assert response.isError and response.structuredContent["code"] == code
            assert not (await call(session, "view_cart"))["items"]
            await call(session, "add_to_cart", dish_id="D0001", quantity=6)
            first = await call(session, "preview_order")
            assert first["total"] == 2058 and first["requires_extra_approval"]
            for client, code in ((session, "HIGH_VALUE_APPROVAL_REQUIRED"),
                                 (second, "CONFIRMATION_INVALID")):
                rejected = await client.call_tool("place_order", {"confirmation_id": first["confirmation_id"]})
                assert rejected.isError and rejected.structuredContent["code"] == code
            assert not (await api.get("/api/orders")).raise_for_status().json()
            # Scripted simulation only. Separate high-value and final approvals.
            final = await call(session, "preview_order", high_value_ack=True)
            assert not final["requires_extra_approval"]
            placed = await call(session, "place_order", confirmation_id=final["confirmation_id"])
            assert placed["total"] == 2058
            for tool in ("track_order", "cancel_order"):
                denied = await second.call_tool(tool, {"order_id": placed["order_id"]})
                assert denied.isError and denied.structuredContent["code"] == "NOT_FOUND"
            assert not (await call(second, "view_cart"))["items"]
            cart = await call(session, "add_to_cart", dish_id="D0001")
        assert values(await send(api, "show my cart"), "cart_updated") == [cart]
        history = (await api.get("/api/chat")).raise_for_status().json()
        assert history["messages"]
        print("Direct guardrails, two-user isolation, high-value approvals and chat passed")
        if pause:
            input("Redeploy the application, then press Enter to verify persisted state. ")
        assert (await api.get("/api/cart")).raise_for_status().json() == cart
        api.headers.pop("Authorization")
        auth = (await api.post("/api/auth/login", json=credentials)).raise_for_status()
        api.headers["Authorization"] = "Bearer " + auth.json()["token"]
        profile = (await api.get("/api/profile")).raise_for_status().json()
        assert profile["address"] == account["address"] and profile["budget"] == 3000
        assert (await api.get("/api/chat")).raise_for_status().json() == history
        orders = (await api.get("/api/orders")).raise_for_status().json()
        assert len(orders) == 1 and orders[0]["order_id"] == placed["order_id"]
        assert (await api.get("/api/cart")).raise_for_status().json() == cart
        print("Prior token, login, profile, cart, chat and order persistence passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--pause-for-redeploy", action="store_true")
    args = parser.parse_args()
    origin = args.base_url.rstrip("/")
    if httpx.URL(origin).scheme != "https" or not __debug__:
        parser.error("Use HTTPS and enable assertions")
    asyncio.run(check(origin, args.pause_for_redeploy))
