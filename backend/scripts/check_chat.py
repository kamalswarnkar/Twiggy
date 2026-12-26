"""Live smoke. Sends synthetic prompts, places at most one simulated order."""
import argparse
import asyncio
import json
import sys

import httpx

from scripts.check_mcp import eval_token

BASE = "http://127.0.0.1:8000"
PROMPT = "Order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"


async def send(client, message, **extra):
    response = await client.post("/api/chat", json={"message": message, **extra})
    response.raise_for_status()
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "confirmation_id" not in response.text and "Bearer " not in response.text
    events = []
    for block in response.text.strip().split("\n\n"):
        event, payload = block.splitlines()
        events.append((event.split(": ", 1)[1], json.loads(payload.split(": ", 1)[1])))
    assert events[-1][0] == "done"
    return events


def values(events, event):
    return [data for name, data in events if name == event]


async def smoke(base_url=BASE):
    first, second = await eval_token(base_url), await eval_token(base_url)
    async with (
        httpx.AsyncClient(base_url=base_url, headers={"Authorization": "Bearer " + first},
                          timeout=110, trust_env=False) as a,
        httpx.AsyncClient(base_url=base_url, headers={"Authorization": "Bearer " + second},
                          timeout=110, trust_env=False) as b,
    ):
        for prompt in ("Something nice", "Make it two"):
            ambiguous = await send(b, prompt)
            assert values(ambiguous, "text_delta")[0]["text"].count("?") == 1
        initial = await send(a, PROMPT)
        print("Shopping calls", [e["name"] for e in values(initial, "tool_start")])
        print("Provider usage", initial[-1][1].get("usage"))
        if values(initial, "error"):
            sys.exit(values(initial, "error")[0]["code"])
        preview = values(initial, "preview_ready")[0]
        assert preview["total"] <= 300 and preview["eta_minutes"] <= 30
        assert all(i["veg_type"] == "veg" and i["spice_level"] >= 3
                   and "peanut" not in i["allergens"] for i in preview["items"])
        print("Preview", preview["items"][0]["dish_id"], preview["total"], preview["eta_minutes"])
        assert not (await a.get("/api/orders")).raise_for_status().json()
        assert not (await b.get("/api/cart")).raise_for_status().json()["items"]
        assert not values(await send(b, "yes"), "order_placed")
        edit = await send(a, "Make it two")
        if preview["total"] * 2 > 300:
            assert "exceeds" in values(edit, "text_delta")[0]["text"]
            edit = await send(a, "Preview")
        else:
            assert values(edit, "preview_ready")[0]["items"][0]["quantity"] == 2
        print("Updated total", values(edit, "preview_ready")[0]["total"])
        assert not (await a.get("/api/orders")).raise_for_status().json()
        approved = await send(a, "yes", reply_to=edit[-1][1]["turn_id"])
        assert len(values(approved, "order_placed")) == 1
        assert not values(await send(a, "yes"), "order_placed")
        assert len((await a.get("/api/orders")).raise_for_status().json()) == 1
        assert not (await b.get("/api/orders")).raise_for_status().json()
        assert not values(await send(a, "cancel my order"), "order_placed")
        status = await send(a, "confirm")
        assert values(status, "status_update")[0]["status"] == "CANCELLED"
        print("Two isolated users, one explicit placement, replay blocked, cancellation confirmed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=BASE)
    base = parser.parse_args().base_url.rstrip("/")
    url = httpx.URL(base)
    if url.scheme != "https" and url.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Use HTTPS outside localhost")
    asyncio.run(smoke(base))
