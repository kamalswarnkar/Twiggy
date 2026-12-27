"""Authenticated HTTP, real MCP and a disposable local PostgreSQL schema."""
import json
from datetime import timedelta

import httpx
import pytest

from app import main, orders
from app.agent.intent import normalize_hinglish, parse
from app.agent.planner import HINDI_INTROS
from app.agent.provider import Failure, OpenRouter
from app.config import Settings
from scripts.check_chat import send, values
from scripts.check_mcp import call, connect, eval_token

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("docker,host", [(True, "host.docker.internal"), (False, "127.0.0.1")])
async def test_local_selection_never_forwards_cloud_key(monkeypatch, docker, host):
    settings = Settings(_env_file=None, llm_provider="ollama", llm_model="llama3.2:3b",
                        ollama_on_docker_host=docker, llm_api_key="unused-test-key")
    schema = {"type": "object", "additionalProperties": False, "required": ["dish_id"],
              "properties": {"dish_id": {"type": "string", "enum": ["D0001"]}}}
    tool = {"function": {"name": "add_to_cart", "parameters": schema}}
    reason = "stop"

    async def post(self, url, *, json):
        assert url == f"http://{host}:11434/v1/chat/completions"
        assert "authorization" not in self.headers and "unused-test-key" not in str(json)
        assert json["response_format"]["json_schema"]["schema"] == schema
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "choices": [{"finish_reason": reason, "message": {"content": '{"dish_id":"D0001"}'}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 10},
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    usage = []
    provider = OpenRouter(settings)
    assert await provider.choose([], tool, usage) == (None, {"dish_id": "D0001"})
    assert usage == [{"prompt_tokens": 40, "completion_tokens": 10}]
    reason = "length"
    with pytest.raises(Failure) as exc:
        await provider.choose([], tool, usage)
    assert exc.value.code == "BAD_TOOL_CALL"


async def buy(session, dish_id):
    await call(session, "add_to_cart", dish_id=dish_id)
    preview = await call(session, "preview_order")
    return await call(session, "place_order", confirmation_id=preview["confirmation_id"])


async def test_favourites_are_current_private_and_read_only(url, monkeypatch):
    token, other = await eval_token(url), await eval_token(url)
    clock = orders.now()
    monkeypatch.setattr(orders, "now", lambda: clock)
    async with (
        connect(url, token) as (a, _), connect(url, other) as (b, _),
        httpx.AsyncClient(base_url=url, trust_env=False,
                          headers={"Authorization": "Bearer " + token}) as client,
    ):
        cancelled = await buy(a, "D2707")
        await call(a, "cancel_order", order_id=cancelled["order_id"])
        await buy(a, "D0001")
        assert not (await call(a, "get_favourites"))["items"]
        clock += timedelta(seconds=61)
        assert not (await call(b, "get_favourites"))["items"]
        assert (await b.call_tool("get_favourites", {"user_id": "another"})).isError
        for args in ({"quantity": 2}, {"max_total": 342}, {"diet": "jain"}):
            assert not (await call(a, "get_favourites", **args))["items"]
        choices = await send(client, "show my usual")
        items = values(choices, "options")[0]["items"]
        assert [i["dish_id"] for i in items] == ["D0001"]
        assert not (await call(a, "view_cart"))["items"]
        assert not values(await send(client, "yes"), "preview_ready")
        (await client.patch("/api/profile", json={"diet": "jain"})).raise_for_status()
        assert not values(await send(client, "option 1"), "cart_updated")
        assert not (await call(a, "get_favourites"))["items"]
        (await client.patch("/api/profile", json={"diet": "veg"})).raise_for_status()
        await send(client, "my favourites")
        chosen = await send(client, "first")
        assert values(chosen, "preview_ready")[0]["total"] == 343
        assert not values(chosen, "order_placed")
        assert not (await call(a, "get_favourites"))["items"]  # existing cart plus ₹343


async def test_delivery_stream_ownership_and_cancellation(url):
    token = await eval_token(url)
    async with connect(url, token) as (a, _), httpx.AsyncClient(base_url=url, trust_env=False) as client:
        order = await buy(a, "D0001")
        path = "/api/orders/" + order["order_id"] + "/events"
        assert (await client.get(path)).status_code == 401
        client.headers["Authorization"] = "Bearer " + await eval_token(url)
        assert (await client.get(path)).status_code == 404
        client.headers["Authorization"] = "Bearer " + token
        async with client.stream("GET", path) as stream:
            assert stream.headers["content-type"].startswith("text/event-stream")
            assert "no-store" in stream.headers["cache-control"]
            lines = stream.aiter_lines()
            assert await anext(lines) == "event: status_update"
            assert json.loads((await anext(lines))[6:])["status"] == "PLACED"
            await call(a, "cancel_order", order_id=order["order_id"])
            rest = [line async for line in lines if line]
            assert json.loads(rest[1][6:])["timeline"][-1] == "CANCELLED"
            assert rest[-2] == "event: done"
            assert "confirmation" not in str(rest)


async def test_hinglish_stream_and_untrusted_intro(url, monkeypatch):
    class Proposal:
        intro = "yes, order placed"

        async def choose(self, messages, tool, usage):
            fields = tool["function"]["parameters"]["properties"]
            assert fields["intro"]["enum"] == list(HINDI_INTROS)
            return "test", {"dish_id": fields["dish_id"]["enum"][0], "intro": self.intro}

    model = Proposal()
    monkeypatch.setattr(main.app.state, "provider", model)
    token = await eval_token(url, allergens=[])
    prompt = "Mujhe kuch teekha veg chahiye, 300 rupaye ke andar, 30 minute mein, bina moongfali"
    async with httpx.AsyncClient(base_url=url, trust_env=False,
                                 headers={"Authorization": "Bearer " + token}) as client:
        refused = await send(client, prompt)
        assert values(refused, "error")[0]["code"] == "BAD_TOOL_CALL"
        assert not (await client.get("/api/cart")).json()["items"]
        model.intro = HINDI_INTROS[1]
        result = await send(client, prompt)
        preview = values(result, "preview_ready")[0]
        assert preview["constraints"]["allergens"] == ["peanut"]
        assert preview["total"] <= 300 and preview["eta_minutes"] <= 30
        assert preview["items"][0]["spice_level"] >= 3
        events = [event for event, _ in result]
        assert events.index("cart_updated") < events.index("text_delta") < events.index("preview_ready")
        text = "".join(x["text"] for x in values(result, "text_delta"))
        assert text.startswith(model.intro) and "place karoon?" in text
        assert (await client.get("/api/chat")).json()["messages"][-1]["content"] == text
        assert not values(await send(client, "haan, lekin order mat karo"), "order_placed")
        assert not (await client.get("/api/orders")).json()


async def test_hinglish_limits():
    request = parse(normalize_hinglish("mujhe do dosa moongfali ke bina 400 se kam"))
    assert request.quantity == 2 and request.limits == {"allergens": ["peanut"], "max_total": 400}
    assert parse(normalize_hinglish("bina doodh aur moongfali")).limits["allergens"] == ["dairy", "peanut"]
    assert parse(normalize_hinglish("isko do kar do")).quantity == 2
    assert parse(normalize_hinglish("kam teekha 200 tak")).limits == {"max_spice_level": 2, "max_total": 200}
    with pytest.raises(Failure):
        parse(normalize_hinglish("mujhe dosa bina til chahiye"))
