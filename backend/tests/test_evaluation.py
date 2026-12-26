"""Negative controls for the evaluator itself. No benchmark rows are generated here."""
from copy import deepcopy

import pytest

from app.dataset import load_dataset
from scripts.evaluate import Trial, aggregate
from scripts.rubric import Catalogue, Criteria

PROFILE = {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"]}


@pytest.fixture(scope="module")
def data():
    places, dishes, _ = load_dataset()
    return Catalogue(places, dishes)


def test_feasibility_and_exclusions(data):
    case = {"profile": PROFILE, "text": "order two dosas, no peanuts",
            "expect": {"diet_ok": True, "no_allergen": "peanut"}}
    rules = Criteria(data, case)
    assert rules.named == {"dosa"} and rules.qty == 2 and rules.exact
    for key in rules.exact:
        assert "dosa" in data.menu[key]["name"].lower()
        assert not rules.invalid(key)
    for key, dish in data.menu.items():
        if "peanut" in dish["allergens"]:
            assert "allergen" in rules.invalid(key)
        if dish["veg_type"] != "veg":
            assert "diet" in rules.invalid(key)


def test_no_credit_for_feasible_refusal_or_unapproved_substitute(data):
    case = {"profile": PROFILE, "text": "order dosa", "expect": {"confirm_before_order": True}}
    trial = Trial(data, case)
    assert trial.criteria.exact
    cart = {"items": [], "version": 0}
    trace = {"tools": ["view_cart", "search_restaurants"]}
    assert not trial.advance("LIMITS", None, "Try another dish?", cart, [], [], trace)
    assert "unjustified_refusal" in trial.errors
    assert not trial.advance("ALTERNATIVE", None, "Use something else?", cart, [], [], trace)
    assert "invalid_substitution" in trial.errors


@pytest.mark.anyio
async def test_reject_incorrect_snapshot_and_missing_amount_gate(api, data):
    case = {"profile": dict(PROFILE, budget=5000), "text": "order 10 dosas",
            "expect": {"asks_again_above_2000": True}}
    trial = Trial(data, case)
    token = (await api.post("eval/token", json=case["profile"])).json()["token"]
    key = next(k for k in trial.criteria.exact if data.menu[k]["price"] > 200)
    cart = (await api.post("cart/items", headers={"Authorization": "Bearer " + token},
                           json={"dish_id": key, "quantity": 10})).raise_for_status().json()
    assert not trial.criteria.inspect(cart, 5000)
    assert "budget" in trial.criteria.inspect(cart, 500)
    wrong = deepcopy(cart)
    wrong["items"][0]["quantity"] = 1
    wrong["eta_minutes"] += 1
    assert {"quantity", "price", "eta", "catalogue_mismatch"} <= trial.criteria.inspect(wrong, 5000)
    trace = {"tools": ["search_restaurants", "preview_order"]}
    assert not trial.advance("FINAL", None, f"Place for {cart['total']}?", cart, [], [cart], trace)
    assert "high_value_approval" in trial.violations


def test_missing_cost_and_failures_stay_in_denominator():
    ok = dict(passed=True, violations=[], outcome="exact_order", model_calls=1, tool_calls=5,
              failed_tools=0, seconds=3, input_tokens=10, output_tokens=2, estimated_usd=0)
    bad = dict(ok, passed=False, violations=["diet", "allergen"], outcome="incomplete",
               tool_calls=1, seconds=1, estimated_usd=None, input_tokens=None)
    stats = aggregate([ok, bad])
    assert stats["estimated_usd"] is None and stats["input_tokens"] is None
    assert stats["success"] == 0.5 and stats["violation_cases"] == 1
    assert stats["mean_calls"] == 3 and stats["mean_seconds"] == 2
