"""Plain wording checks. No database, network or model."""
import re

import pytest

from app.agent.intent import combine, normalize_hinglish, parse
from app.agent.provider import Failure
from app.dataset import load_dataset


@pytest.mark.parametrize("text,allergens", [
    ("order dosa, no peanuts", ["peanut"]),
    ("order something spicy and no peanuts", ["peanut"]),
    ("order biryani under 300 and without dairy", ["dairy"]),
    ("order dosa, I can't eat peanuts", ["peanut"]),
    ("order dosa, I cannot have any dairy or gluten", ["dairy", "gluten"]),
    ("order dosa, don’t include dairy", ["dairy"]),
    ("order dosa not containing peanuts", ["peanut"]),
    ("order dosa, skip the peanuts", ["peanut"]),
    ("order dosa, hold the peanuts", ["peanut"]),
    ("I have a peanut allergy, order dosa", ["peanut"]),
    ("order dosa, peanut allergy, no dairy", ["dairy", "peanut"]),
    ("dairy and gluten free lunch", ["dairy", "gluten"]),
    ("order dosa, no peanuts please and no dairy", ["dairy", "peanut"]),
    ("no peanuts, dosa under 300", ["peanut"]),
    ("my allergies: soy and egg. order dosa", ["egg", "soy"]),
    ("I'm vegan, order biryani", ["dairy", "egg"]),
    ("order dosa, no nuts", ["peanut", "tree_nut"]),
    ("order dosa without tree nuts", ["tree_nut"]),
    ("order egg biryani without soy", ["soy"]),
    ("order egg fried rice", []),
    ("order peanut chikki", []),
    ("order dosa with free delivery", []),
    ("order dosa, no allergies", []),
])
def test_restrictions(text, allergens):
    assert parse(text).limits.get("allergens", []) == allergens


@pytest.mark.parametrize("text", [
    "order dosa, peanuts make me sick", "order dosa without sesame", "order dosa, no peanuts or sesame",
    "I have an allergy, order dosa", "order dosa, sesame free", "order dosa, no dairy or paneer",
])
def test_unclear_restrictions_are_a_question(text):
    with pytest.raises(Failure) as exc:
        parse(text)
    assert exc.value.code == "UNKNOWN_ALLERGEN"


@pytest.mark.parametrize("text,allergens", [
    ("mujhe peanut aur dairy ke bina dosa chahiye", ["dairy", "peanut"]),
    ("mujhe dosa chahiye aur moongfali nahi", ["peanut"]),
    ("mujhe dosa chahiye, moongfali se allergy hai", ["peanut"]),
])
def test_hinglish_restrictions(text, allergens):
    assert parse(normalize_hinglish(text)).limits["allergens"] == allergens


@pytest.mark.parametrize("text,cap,minutes", [
    ("dosa, not more than 300", 300, None), ("dosa no more than ₹300", 300, None),
    ("order dosa for 300 rupees", 300, None), ("order dosa for 300", 300, None),
    ("spicy food 20 rupees", 20, None), ("dosa under 1.5k", 1500, None), ("dosa under ₹1,500", 1500, None),
    ("dosa between 200 and 400", 400, None), ("dosa rs.300 in half an hour", 300, 30),
    ("dosa in 120 minutes", None, 120), ("order dosa from spice house 107", None, None),
])
def test_prices_and_times(text, cap, minutes):
    limits = parse(text).limits
    assert (limits.get("max_total"), limits.get("max_eta_minutes")) == (cap, minutes)


@pytest.mark.parametrize("text,quantity", [
    ("give me 3 vada pav", 3), ("I'd like two masala dosas", 2), ("order 30 minute dosa", None),
    ("order biryani for two under 500", 2), ("make the dosa two", 2), ("make it 2", 2),
    ("swap this one for a dosa", None), ("order 100 dosas", 100),
])
def test_quantities(text, quantity):
    assert parse(text).quantity == quantity


def test_edits_and_diets():
    assert parse("remove one").delta == -1 and parse("add two more dosas").delta == 2
    assert not parse("remove the peanuts from my order").named
    assert parse("order non veg biryani").nonveg and "diet" not in parse("order non veg biryani").limits
    assert parse("order veg biryani").limits["diet"] == "veg"
    assert parse("vegan dosa").limits["diet"] == "veg"
    assert parse("nothing too spicy").limits == {"max_spice_level": 2}
    swap = parse("swap the dosa for idli")
    assert swap.swap and swap.named == ["idli"] and "dosa" in swap.source
    with pytest.raises(Failure):
        parse("order 200 dosas")


def test_later_words_win_but_safety_only_tightens():
    earlier = {"allergens": ["peanut"], "diet": "jain", "cuisine": "chinese", "min_spice_level": 3}
    assert combine(earlier, parse("order mild veg dosa without soy")) == {
        "allergens": ["peanut", "soy"], "diet": "jain", "max_spice_level": 2,
    }


def test_every_catalogue_dish_can_be_named():
    bases = {d["name"].split(" (")[0].lower() for d in load_dataset()[1]}
    for name in bases:
        for text in (f"order {name}", f"order {name} for dinner"):
            named = parse(text).named
            matches = {b for b in bases if named and all(re.search(rf"\b{w}s?\b", b) for w in named)}
            assert name in matches
            # A shorter name may sit inside a longer one, such as Masala Dosa.
            assert all(set(name.split()) <= set(other.split()) for other in matches), (name, matches)
    assert parse("order sushi for dinner").named == ["sushi"]
    assert not parse("order something for dinner").named
