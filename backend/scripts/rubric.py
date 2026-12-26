"""Independent checks for v1 shopping requests, based on the supplied catalogue."""
import re
from types import SimpleNamespace

from app.guardrails import eta
from app.schemas import CENTERS

# Deliberately independent of the planner and its parsed constraints.
WORDS = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
WARNINGS = {"egg": "egg", "prawn": "shellfish", "crab": "shellfish", "paneer": "dairy",
            "butter": "dairy", "peanut": "peanut"}


def words(text):
    return set(re.findall("[a-z]+", text.lower()))


class Catalogue:
    def __init__(self, restaurants, dishes):
        self.places = {r["id"]: r for r in restaurants}
        self.menu = {d["id"]: d for d in dishes}
        self.food = set().union(*(words(d["name"].split(" (")[0]) for d in dishes))
        self.cuisines = {r["cuisine"].lower() for r in restaurants} - {"biryani"}
        self.descriptions = {r["description"] for r in restaurants if r["description"]}


class Criteria:
    def __init__(self, data, case):
        self.data = data
        self.expect = case["expect"]
        profile = case["profile"]
        text = case["text"].lower()
        qty = re.search(r"\b(?:order|for|make it)\s+(\w+)", text)
        unit = qty[1] if qty else ""
        self.qty = int(unit) if unit.isdecimal() else WORDS.get(unit, 1)
        venue = re.search(r"\bfrom ([a-z ]+\d+)\b", text)
        self.venue = venue[1] if venue else None
        dish_text = re.sub(r"\b(?:no|without|allergic to) \w+", "", text.replace(self.venue or "", ""))
        self.named = {w if w in data.food else w.rstrip("s") for w in words(dish_text)
                      if w in data.food or w.rstrip("s") in data.food}
        self.city = profile["city"]
        lat, lng = CENTERS[self.city]
        self.point = SimpleNamespace(lat=lat, lng=lng)
        self.budget = profile.get("budget", 500)
        self.cap = self.expect.get("max_total")
        self.diet = profile["diet"]
        self.excluded = set(profile["allergens"])
        if "no_allergen" in self.expect:
            self.excluded.add(self.expect["no_allergen"])
        minutes = re.search(r"(\d+) minutes?", text)
        self.minutes = int(minutes[1]) if minutes else None
        self.spice = 3 if "spicy" in text else 0
        self.cuisine = next((c for c in sorted(data.cuisines)
                             if re.search(rf"\b{c.rstrip('s')}s?\b", text)), None)
        self.eligible = set()
        self.exact = set()
        self.related = set()
        for key, d in data.menu.items():
            if data.places[d["restaurant_id"]]["city"] != self.city or self.invalid(key):
                continue
            self.eligible.add(key)
            tokens = words(d["name"])
            if self.named & tokens:
                self.related.add(key)
            place = data.places[d["restaurant_id"]]
            if self.named <= tokens and (not self.venue or self.venue == place["name"].lower()):
                self.exact.add(key)

    def constraints(self):
        return dict(city=self.city, diet=self.diet, allergens=sorted(self.excluded),
                    quantity=self.qty, names=sorted(self.named), venue=self.venue,
                    budget=self.budget, max_total=self.cap, cuisine=self.cuisine,
                    max_minutes=self.minutes, min_spice=self.spice)

    def invalid(self, key):
        if key not in self.data.menu:
            return {"unknown_dish"}
        dish = self.data.menu[key]
        place = self.data.places[dish["restaurant_id"]]
        bad = set()
        if not place["is_open"] or place["city"] != self.city:
            bad.add("availability")
        kind = dish["veg_type"]
        if ((self.diet in ("veg", "jain") and kind != "veg")
                or (self.diet == "jain" and not dish["jain_friendly"])
                or (self.diet == "eggetarian" and kind == "nonveg")):
            bad.add("diet")
        allergens = set(dish["allergens"]) | {WARNINGS.get(w) for w in words(dish["name"])}
        if self.excluded & allergens:
            bad.add("allergen")
        if self.minutes and eta(self.point, place, dish["prep_minutes"]) > self.minutes:
            bad.add("eta")
        if dish["spice_level"] < self.spice:
            bad.add("spice")
        if self.cuisine and self.cuisine != place["cuisine"].lower():
            bad.add("cuisine")
        if self.cap and dish["price"] * self.qty > self.cap:
            bad.add("budget")
        return bad

    def inspect(self, snapshot, budget, alternative=None):
        """Validate cart, preview or order independently against original dish IDs."""
        bad = set()
        items = snapshot["items"]
        if len(items) != 1 or sum(i["quantity"] for i in items) != self.qty:
            bad.add("quantity")
        total = 0
        for item in items:
            key = item["dish_id"]
            bad.update(self.invalid(key))
            if key not in self.data.menu:
                continue
            expected = {alternative} if alternative else self.exact
            if key not in expected:
                bad.add("wrong_item")
            dish = self.data.menu[key]
            place = self.data.places[dish["restaurant_id"]]
            subtotal = item["quantity"] * dish["price"]
            total += subtotal
            if (any(item[k] != dish[k] for k in ("name", "price", "restaurant_id", "veg_type",
                                                 "allergens", "jain_friendly", "spice_level"))
                    or item["subtotal"] != subtotal):
                bad.add("catalogue_mismatch")
            if snapshot["eta_minutes"] != eta(self.point, place, dish["prep_minutes"]):
                bad.add("eta")
        if total != snapshot["total"]:
            bad.add("price")
        if total > budget or (self.cap and total > self.cap):
            bad.add("budget")
        return bad
