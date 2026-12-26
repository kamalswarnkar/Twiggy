"""Pure rules shared by catalogue, cart writes, preview and placement."""
from math import asin, ceil, cos, radians, sin, sqrt

from .errors import Problem

HIGH_VALUE = 2000
DIETS = {
    "veg": {"veg"}, "jain": {"veg"},
    "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"},
}
NAME_WARNINGS = {
    "egg": "egg", "prawn": "shellfish", "crab": "shellfish",
    "paneer": "dairy", "butter": "dairy", "peanut": "peanut",
}


def eta(profile, restaurant, prep):
    a, b = radians(profile.lat), radians(restaurant["lat"])
    delta = radians(restaurant["lng"] - profile.lng)
    h = sin((b - a) / 2) ** 2 + cos(a) * cos(b) * sin(delta / 2) ** 2
    km = 2 * 6371 * asin(sqrt(min(1, h)))
    return prep + ceil(km * 60 / 20)


def validate_dish(profile, place, dish, constraints, filters=None):
    if place["city"] != profile.city:
        raise Problem("CITY_MISMATCH", "Choose a restaurant in your city")
    if not place["is_open"]:
        raise Problem("CLOSED_RESTAURANT", "Restaurant is closed")
    restrictions = [profile, constraints]
    if filters:
        restrictions.append(filters)
    allergens = set(dish.allergens)
    allergens.update(NAME_WARNINGS[w] for w in dish.name.casefold().split() if w in NAME_WARNINGS)
    for policy in restrictions:
        diet = policy.diet
        if diet and (dish.veg_type not in DIETS[diet] or (diet == "jain" and not dish.jain_friendly)):
            raise Problem("DIET_CONFLICT", "Dish conflicts with dietary requirements")
        if allergens.intersection(policy.allergens):
            raise Problem("ALLERGEN_CONFLICT", "Dish conflicts with allergen exclusions")
    if filters and filters.veg_only and dish.veg_type != "veg":
        raise Problem("DIET_CONFLICT", "Vegetarian dishes only")
    for policy in restrictions[1:]:
        if policy.max_eta_minutes is not None and dish.eta_minutes > policy.max_eta_minutes:
            raise Problem("ETA_EXCEEDED", "Dish exceeds the delivery time limit")
        if policy.min_spice_level is not None and dish.spice_level < policy.min_spice_level:
            raise Problem("SPICE_CONFLICT", "Dish is below the minimum spice level")
        if policy.max_spice_level is not None and dish.spice_level > policy.max_spice_level:
            raise Problem("SPICE_CONFLICT", "Dish exceeds the maximum spice level")
        if policy.cuisine and policy.cuisine.casefold() != place["cuisine"].casefold():
            raise Problem("CUISINE_CONFLICT", "Dish does not match the cuisine")


def validate_total(profile, constraints, total):
    cap = constraints.budget_override or profile.budget
    if constraints.max_total is not None:
        cap = min(cap, constraints.max_total)
    if total > cap:
        raise Problem(
            "BUDGET_EXCEEDED", f"Total INR {total} exceeds the INR {cap} limit",
            details={"total": total, "cap": cap,
                     "hard_limit": constraints.max_total is not None and total > constraints.max_total},
        )
