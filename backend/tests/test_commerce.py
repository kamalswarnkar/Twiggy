import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import func, select

from app import main, orders
from app.dataset import load_dataset
from app.db import dishes, restaurants
from app.guardrails import eta
from app.schemas import Profile
from app.tables import confirmations, users

pytestmark = pytest.mark.anyio
PROFILE = {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500}


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def rejected(response, code, status=409):
    assert response.status_code == status
    assert response.json()["code"] == code


async def account(api, **changes):
    data = ok(await api.post("eval/token", json=PROFILE | changes))
    assert set(data) == {"token"}
    return {"Authorization": "Bearer " + data["token"]}


async def add(api, headers, dish_id="D0001", quantity=1):
    return await api.post("cart/items", headers=headers, json={"dish_id": dish_id, "quantity": quantity})


async def preview(api, headers):
    return ok(await api.post("orders/preview", headers=headers))["confirmation_id"]


async def place(api, headers, key):
    return await api.post("orders/place", headers=headers, json={"confirmation_id": key})


async def test_eval_isolated_and_invalid_auth(api, database):
    a, b = await account(api), await account(api)
    assert a != b
    for h in (a, b):
        assert ok(await api.get("cart", headers=h))["items"] == []
    assert ok(await add(api, a))["total"] == 343
    assert ok(await api.get("cart", headers=b))["total"] == 0
    with database.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(users)) == 2
    for body in [{"diet": "vegan"}, {"allergens": ["unknown"]}, {"city": "London"},
                 {"budget": True}, {"user_id": "x"}]:
        rejected(await api.post("eval/token", json=PROFILE | body), "INVALID_INPUT", 422)
    claims = {"exp": 1, "iat": 0, "sub": str(uuid4()), "iss": "twiggy-genie", "jti": "expired"}
    expired = jwt.encode(claims, main.app.state.secret, algorithm="HS256")
    for token in ("", "Bearer bad", "Bearer " + expired, a["Authorization"] + "x"):
        rejected(await api.get("cart", headers={"Authorization": token}), "UNAUTHORIZED", 401)
    rejected(await api.get("profile"), "UNAUTHORIZED", 401)


async def test_all_supplied_profiles_and_defaults(api):
    for case in load_dataset()[2]:
        profile = case["profile"]
        data = ok(await api.post("eval/token", json=profile))
        h = {"Authorization": "Bearer " + data["token"]}
        result = ok(await api.get("profile", headers=h))
        assert result["budget"] == profile.get("budget", 500)
        assert all(result[k] == v for k, v in profile.items())


async def test_signup_login_profile(api, database):
    credentials = {"email": "User@example.org", "password": secrets.token_urlsafe(20)}
    body = PROFILE | credentials | {"address": "Home", "lat": 12.9, "lng": 77.5}
    ok(await api.post("auth/signup", json=body))
    with database.connect() as conn:
        assert conn.scalar(select(users.c.password_hash)).startswith("$argon2id$")
    rejected(await api.post("auth/signup", json=body), "EMAIL_TAKEN")
    failed = await api.post("auth/signup", json=body | {"password": "short"})
    rejected(failed, "INVALID_INPUT", 422)
    assert "short" not in failed.text
    credentials["email"] = credentials["email"].lower()
    rejected(await api.post("auth/login", json=credentials | {"password": "wrong-password"}),
             "UNAUTHORIZED", 401)
    token = ok(await api.post("auth/login", json=credentials))["token"]
    h = {"Authorization": "Bearer " + token}
    assert ok(await api.get("profile", headers=h))["address"] == "Home"
    rejected(await api.patch("profile", headers=h, json={"lat": 1}), "INVALID_INPUT", 422)
    ok(await api.patch("profile", headers=h, json={
        "city": "bombay", "diet": "jain", "budget": 250, "allergens": ["Tree nuts", "Peanuts"],
    }))
    result = ok(await api.get("profile", headers=h))
    assert result["allergens"] == ["peanut", "tree_nut"]
    assert (result["city"], result["lat"], result["address"]) == ("Mumbai", 19.076, "")
    assert result["budget"] == 250 and result["diet"] == "jain"


async def test_catalogue(api):
    h = await account(api, diet="nonveg", allergens=[], budget=5000)
    menu = ok(await api.get("restaurants/R001/menu", headers=h))
    assert menu["count"] == len(menu["dishes"]) == 25
    assert any(d["dish_id"] == "D0001" for d in menu["dishes"])
    result = ok(await api.get("restaurants?limit=100", headers=h))
    assert "description" not in str(result)
    assert "R007" in str(result) and "IMPORTANT" not in str(result)
    assert all(r["city"] == "Bengaluru" and r["is_open"] for r in result["restaurants"])
    assert ok(await api.get("restaurants?limit=1&offset=1", headers=h))["restaurants"] == result["restaurants"][1:2]
    params = {"query": "dosa", "cuisine": "South Indian", "diet": "veg", "max_price": 343,
              "min_rating": 4.7, "max_eta_minutes": 100, "allergens": ["peanuts", "tree nuts"],
              "min_spice_level": 1, "max_spice_level": 4}
    filtered = ok(await api.get("restaurants", params=params, headers=h))
    assert filtered["count"] > 0
    for r in filtered["restaurants"]:
        assert r["cuisine"] == "South Indian" and r["rating"] >= 4.7
        for d in r["matched_dishes"]:
            assert d["price"] <= 343 and d["veg_type"] == "veg" and d["eta_minutes"] <= 100
            assert 1 <= d["spice_level"] <= 4 and "dosa" in d["name"].lower()
            assert not {"peanut", "tree_nut"}.intersection(d["allergens"])
    assert ok(await api.get("restaurants?max_price=1", headers=h))["count"] == 0
    rejected(await api.get("restaurants?allergens=unknown", headers=h), "INVALID_INPUT", 422)


async def test_checkout_race_ownership_cancel(api, database):
    a, b = await account(api), await account(api)
    rejected(await api.post("orders/preview", headers=a), "EMPTY_CART")
    rejected(await api.post("orders/place", json={}, headers=a), "INVALID_INPUT", 422)
    rejected(await place(api, a, "random"), "CONFIRMATION_INVALID")
    ok(await add(api, a))
    key = await preview(api, a)
    with database.connect() as conn:
        assert conn.scalar(select(confirmations.c.token_hash)) == orders.digest(key)
    rejected(await place(api, b, key), "CONFIRMATION_INVALID")
    first, second = sorted(await asyncio.gather(place(api, a, key), place(api, a, key)),
                           key=lambda response: response.status_code)
    order = ok(first)
    rejected(second, "CONFIRMATION_INVALID")
    assert order["status"] == "PLACED" and order["total"] == 343
    assert ok(await api.get("cart", headers=a))["items"] == []
    assert len(ok(await api.get("orders", headers=a))) == 1
    assert ok(await api.get("orders", headers=b)) == []
    path = "orders/" + order["order_id"]
    rejected(await api.get(path, headers=b), "NOT_FOUND", 404)
    rejected(await api.post(path + "/cancel", headers=b), "NOT_FOUND", 404)
    assert ok(await api.post(path + "/cancel", headers=a))["status"] == "CANCELLED"
    rejected(await api.post(path + "/cancel", headers=a), "INVALID_STATUS")
    assert ok(await api.get(path, headers=a))["status"] == "CANCELLED"


async def test_diet_allergen_city_and_availability(api):
    places, menu, _ = load_dataset()
    lookup = {r["id"]: r for r in places}
    opened = [d for d in menu if lookup[d["restaurant_id"]]["is_open"]]

    async def user(dish, diet="nonveg", allergens=None):
        return await account(api, city=lookup[dish["restaurant_id"]]["city"], diet=diet,
                             allergens=allergens or [], budget=5000)

    for tag in ("egg", "gluten", "dairy", "peanut", "tree_nut", "soy", "shellfish"):
        dish = next(d for d in opened if tag in d["allergens"])
        h = await user(dish, allergens=[tag])
        rejected(await add(api, h, dish["id"]), "ALLERGEN_CONFLICT")
        assert ok(await api.get("cart", headers=h))["items"] == []
    for diet, kind in (("veg", "nonveg"), ("veg", "egg"), ("eggetarian", "nonveg"), ("jain", "veg")):
        dish = next(d for d in opened if d["veg_type"] == kind and not d["jain_friendly"])
        rejected(await add(api, await user(dish, diet), dish["id"]), "DIET_CONFLICT")
    egg = next(d for d in opened if d["veg_type"] == "egg")
    ok(await add(api, await user(egg, "eggetarian"), egg["id"]))
    closed = next(d for d in menu if not lookup[d["restaurant_id"]]["is_open"])
    rejected(await add(api, await user(closed), closed["id"]), "CLOSED_RESTAURANT")
    rejected(await add(api, await account(api, city="Mumbai")), "CITY_MISMATCH")


async def test_cart_atomic_edits_and_constraints(api):
    h = await account(api, diet="nonveg", allergens=[], budget=5000)
    first = ok(await add(api, h))
    menu = ok(await api.get("restaurants/R001/menu", headers=h))["dishes"]
    other = next(d for d in menu if d["dish_id"] != "D0001")["dish_id"]
    rejected(await api.post("cart/items", headers=h, json={"dish_id": other, "price": 1}),
             "INVALID_INPUT", 422)
    for bad in (0, -1, 101, 1.5, True, "2"):
        rejected(await add(api, h, quantity=bad), "INVALID_INPUT", 422)
    rejected(await add(api, h, "D9999"), "NOT_FOUND", 404)
    restaurants_found = ok(await api.get("restaurants", headers=h))["restaurants"]
    foreign = next(r for r in restaurants_found if r["restaurant_id"] != "R001")
    rejected(await add(api, h, foreign["matched_dishes"][0]["dish_id"]), "CART_CONFLICT")
    for fields, code in [
        ({"max_eta_minutes": 1}, "ETA_EXCEEDED"),
        ({"max_spice_level": 0}, "SPICE_CONFLICT"),
        ({"cuisine": "Chinese"}, "CUISINE_CONFLICT"),
        ({"max_total": 342}, "BUDGET_EXCEEDED"),
    ]:
        rejected(await api.patch("cart/constraints", headers=h, json=fields), code)
    assert ok(await api.get("cart", headers=h)) == first
    ok(await api.patch("cart/constraints", headers=h, json={"max_total": 700}))
    assert ok(await add(api, h))["total"] == 686
    rejected(await api.patch("cart/items/D0001", headers=h, json={"quantity": 3}), "BUDGET_EXCEEDED")
    rejected(await api.post("cart/swap", headers=h, json={
        "old_dish_id": "D0001", "new_dish_id": "D9999",
    }), "NOT_FOUND", 404)
    assert ok(await api.get("cart", headers=h))["total"] == 686
    ok(await api.patch("cart/items/D0001", headers=h, json={"quantity": 1}))
    swapped = ok(await api.post("cart/swap", headers=h, json={
        "old_dish_id": "D0001", "new_dish_id": other,
    }))
    assert swapped["items"][0]["dish_id"] == other
    assert ok(await api.delete("cart/items/" + other, headers=h))["total"] == 0
    assert ok(await api.delete("cart", headers=h))["constraints"]["max_total"] is None


async def test_budget_and_high_value(api):
    h = await account(api)
    rejected(await add(api, h, quantity=6), "BUDGET_EXCEEDED")
    rejected(await api.patch("cart/constraints", headers=h, json={"budget_override": 2500}),
             "INVALID_INPUT", 422)
    ok(await api.patch("cart/constraints", headers=h, json={
        "budget_override": 2500, "acknowledge_budget": True, "max_total": 2000,
    }))
    rejected(await add(api, h, quantity=6), "BUDGET_EXCEEDED")
    ok(await api.patch("cart/constraints", headers=h, json={"max_total": 2100}))
    assert ok(await add(api, h, quantity=6))["total"] == 2058
    ack = {"high_value_ack": True}
    rejected(await api.post("orders/preview", headers=h, json=ack), "HIGH_VALUE_APPROVAL_REQUIRED")
    key = await preview(api, h)
    rejected(await place(api, h, key), "HIGH_VALUE_APPROVAL_REQUIRED")
    final = ok(await api.post("orders/preview", headers=h, json=ack))
    assert not final["requires_extra_approval"]
    rejected(await place(api, h, key), "CONFIRMATION_INVALID")
    assert ok(await place(api, h, final["confirmation_id"]))["total"] == 2058
    rejected(await add(api, h, quantity=2), "BUDGET_EXCEEDED")


async def test_stale_expired_and_unsafe_previews(api, monkeypatch, database):
    h = await account(api, budget=2000)
    ok(await add(api, h))
    key = await preview(api, h)
    ok(await add(api, h))
    rejected(await place(api, h, key), "CONFIRMATION_INVALID")
    key = await preview(api, h)
    ok(await api.patch("cart/constraints", headers=h, json={"allergens": ["eggs"]}))
    rejected(await place(api, h, key), "CONFIRMATION_INVALID")
    key = await preview(api, h)
    result = ok(await api.patch("profile", headers=h, json={"diet": "jain"}))
    assert result["cart"]["blocked_reason"] == "DIET_CONFLICT"
    rejected(await place(api, h, key), "CONFIRMATION_INVALID")
    rejected(await api.post("orders/preview", headers=h), "DIET_CONFLICT")
    ok(await api.patch("profile", headers=h, json={"diet": "veg"}))
    key = await preview(api, h)
    instant = datetime.now(UTC)
    monkeypatch.setattr(orders, "now", lambda: instant + timedelta(minutes=5))
    rejected(await place(api, h, key), "CONFIRMATION_EXPIRED")
    key = await preview(api, h)
    with database.begin() as conn:
        conn.execute(dishes.update().where(dishes.c.id == "D0001").values(price=344))
    rejected(await place(api, h, key), "CART_CHANGED")
    key = await preview(api, h)
    with database.begin() as conn:
        conn.execute(restaurants.update().where(restaurants.c.id == "R001").values(is_open=False))
    rejected(await place(api, h, key), "CLOSED_RESTAURANT")
    assert not ok(await api.get("orders", headers=h))
    assert ok(await api.get("cart", headers=h))["total"] == 688


async def test_lifecycle_and_exact_threshold(api, monkeypatch):
    h = await account(api, diet="nonveg", allergens=[], budget=2000)
    instant = datetime.now(UTC)
    monkeypatch.setattr(orders, "now", lambda: instant)
    # Use actual R001 prices: 2 x 343 + 3 x 286 + 2 x 228 = 2000.
    ok(await add(api, h, "D0001", 2))
    ok(await add(api, h, "D0002", 3))
    cart = ok(await add(api, h, "D0009", 2))
    assert cart["total"] == 2000 and not cart["requires_extra_approval"]
    order = ok(await place(api, h, await preview(api, h)))
    path = "orders/" + order["order_id"]
    for seconds, stage in [(0, "PLACED"), (8, "ACCEPTED"), (18, "PREPARING"),
                           (35, "OUT_FOR_DELIVERY"), (60, "DELIVERED")]:
        monkeypatch.setattr(orders, "now", lambda: instant + timedelta(seconds=seconds))
        assert ok(await api.get(path, headers=h))["status"] == stage
    rejected(await api.post(path + "/cancel", headers=h), "INVALID_STATUS")


async def test_eta():
    profile = Profile(**PROFILE, lat=0, lng=0, address="", profile_version=1)
    assert eta(profile, {"lat": 0, "lng": 0}, 12) == 12
    assert eta(profile, {"lat": 0, "lng": 1}, 12) == 346


async def test_active_restrictions_and_profile_union(api):
    places, menu, _ = load_dataset()
    lookup = {r["id"]: r for r in places}
    for allergen in ("peanut", "dairy"):
        dish = next(d for d in menu if d["allergens"] == [allergen]
                    and d["veg_type"] == "veg" and lookup[d["restaurant_id"]]["is_open"])
        h = await account(api, city=lookup[dish["restaurant_id"]]["city"], budget=5000)
        ok(await api.patch("cart/constraints", headers=h, json={"allergens": ["milk"]}))
        ok(await api.patch("cart/constraints", headers=h, json={"max_total": 1000}))
        rejected(await add(api, h, dish["id"]), "ALLERGEN_CONFLICT")
        results = ok(await api.get("restaurants?diet=nonveg&limit=100", headers=h))
        for r in results["restaurants"]:
            for d in r["matched_dishes"]:
                assert d["veg_type"] == "veg"
                assert not {"dairy", "peanut"}.intersection(d["allergens"])


async def test_failed_mutation_does_not_revoke_and_order_is_immutable(api, database):
    h = await account(api)
    ok(await add(api, h))
    old = await preview(api, h)
    key = await preview(api, h)
    rejected(await place(api, h, old), "CONFIRMATION_INVALID")
    rejected(await add(api, h), "BUDGET_EXCEEDED")
    order = ok(await place(api, h, key))
    # Simulate a later catalogue change only inside this disposable schema.
    with database.begin() as conn:
        conn.execute(dishes.update().where(dishes.c.id == "D0001").values(price=344))
    tracked = ok(await api.get("orders/" + order["order_id"], headers=h))
    assert tracked["items"] == order["items"] and tracked["total"] == 343


async def test_ack_cannot_survive_cart_change(api):
    h = await account(api, budget=5000)
    ok(await add(api, h, quantity=6))
    key = await preview(api, h)
    ok(await add(api, h))
    rejected(await api.post("orders/preview", headers=h, json={"high_value_ack": True}),
             "HIGH_VALUE_APPROVAL_REQUIRED")
    rejected(await place(api, h, key), "CONFIRMATION_INVALID")
    assert ok(await api.get("orders", headers=h)) == []


async def test_blocked_cart_can_be_repaired_one_dish_at_a_time(api):
    h = await account(api, allergens=[], budget=5000)
    menu = ok(await api.get("restaurants/R001/menu", headers=h))["dishes"]
    nutty = [d["dish_id"] for d in menu if "tree_nut" in d["allergens"]][:2]
    assert len(nutty) == 2
    for dish_id in ("D0001", *nutty):
        ok(await add(api, h, dish_id))
    assert ok(await api.patch("profile", headers=h, json={"allergens": ["tree_nut"]}))["cart"]["blocked_reason"]
    assert ok(await api.delete("cart/items/" + nutty[0], headers=h))["blocked_reason"] == "ALLERGEN_CONFLICT"
    rejected(await api.post("orders/preview", headers=h), "ALLERGEN_CONFLICT")
    rejected(await api.patch("cart/items/" + nutty[1], headers=h, json={"quantity": 2}), "ALLERGEN_CONFLICT")
    assert ok(await api.delete("cart/items/" + nutty[1], headers=h))["blocked_reason"] is None
    ok(await api.patch("cart/items/D0001", headers=h, json={"quantity": 5}))
    ok(await api.patch("profile", headers=h, json={"budget": 500}))
    assert ok(await api.patch("cart/items/D0001", headers=h, json={"quantity": 4}))["blocked_reason"]
    assert not ok(await api.patch("cart/items/D0001", headers=h, json={"quantity": 1}))["blocked_reason"]


async def test_rate_limit_uses_the_trusted_address_only(api):
    async def last(count, address):
        for i in range(count):
            response = await api.post("auth/login", headers={"x-real-ip": address.format(i)},
                                      json={"email": "a@example.org", "password": "incorrect"})
        return response.status_code

    # Untrusted by default, so a changing header cannot dodge the limit.
    assert await last(31, "10.0.0.{}") == 429
    main.app.state.throttle.header = "x-real-ip"
    assert await last(30, "192.0.2.1") == 401
    assert await last(1, "192.0.2.1") == 429
    assert await last(1, "192.0.2.2") == 401
