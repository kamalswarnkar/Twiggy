"""Conservative interpretation of explicit limits. Unknown exclusions require clarification."""
import re
from dataclasses import dataclass
from typing import get_args

from ..schemas import ALIASES, Allergen, Constraints
from .provider import Failure

YES = {"yes", "confirm", "haan", "yes please", "yes confirm", "confirm order"}
NO = {"no", "no thanks", "stop", "never mind", "nevermind", "cancel"}
NUMBERS = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
NUMBER = r"\d+|" + "|".join(NUMBERS)
VENUE = re.compile(r"\bfrom ([a-z ]+\d+)\b")
FOOD = re.compile(
    r"\b(?:biryani|dosa|paneer|prawn|crab|chicken|rice|noodle|thali|idli|curry|salad|"
    r"vada|paratha|masala|chikki|brownie|chaat|sambar|pizza|burger|fish|roll|kathi|"
    r"khichdi|tikka|rasmalai|dumpling|mutton|puri|custard|rajma|manchurian|soup|egg)s?\b"
)
CUISINES = ("south indian", "north indian", "chinese", "street food", "biryani",
            "seafood", "healthy", "desserts")
ALLERGENS = {**{name: name for name in get_args(Allergen)}, **ALIASES}
ALLERGENS.update({"nuts": "tree_nut", "nut": "tree_nut", "soybeans": "soy"})


def clean(message):
    return " ".join(message.lower().split()).strip(" .!?")


HINGLISH = re.compile(
    r"\b(mujhe|chahiye|teekha|tikha|teekhi|kam teekha|bina|nahi|nahin|mat|dikhao|"
    r"batao|rupaye|ke andar|se kam|bagair|moongfali|mungfali|kar do|karo|mera|meri|kuch)\b"
)


def normalize_hinglish(text):
    """Translate a small set of explicit limits. Never translate a phrase into approval."""
    text = re.sub(r"\b(?:moongfali|mungfali)\b", "peanut", text)
    text = re.sub(r"\b(?:doodh|dudh)\b", "dairy", text)
    text = re.sub(r"\b(?:anda|ande)\b", "egg", text)
    text = re.sub(r"\b(?:kam (?:teekha|tikha|spicy))\b", "mild", text)
    text = re.sub(r"\b(?:teekha|teekhi|tikha)\b", "spicy", text)
    text = re.sub(r"\b(?:dikhao|batao)\b", "show", text)
    text = re.sub(r"\b(\w+) ke (?:bina|bagair)\b", r"without \1", text)
    text = re.sub(r"\b(?:bina|bagair)\b", "without", text)
    text = re.sub(r"\b(?:aur|ya)\b", "and", text)
    text = re.sub(r"\b(\d+)\s*(?:rupaye|rupees?|rs\.?)?\s*(?:ke (?:andar|neeche)|se kam|tak)\b",
                  r"under \1", text)
    text = re.sub(r"\b(\d+)\s*(?:rupaye|rupees?)\b", r"₹\1", text)
    text = re.sub(r"\b(\w+)\s+(?:nahi|nahin)(?: chahiye)?\b", r"without \1", text)
    if re.search(r"\b(?:mat|nahin|nahi|allergy hai|se allergy)\b", text):
        raise Failure("CLARIFY", "Kya avoid karna hai? Please specify the restriction in English.")
    if re.fullmatch(r"(?:isko |ise )?(?:do|2) kar do", text):
        return "make it two"
    text = re.sub(r"\bmujhe (ek|do|teen|\d+) (?=[a-z])", lambda m: "order " +
                  {"ek": "one", "do": "two", "teen": "three"}.get(m[1], m[1]) + " ", text)
    return text


def exclusions(text):
    value = re.sub(r"tree[ _-]?nuts?", "tree_nut", text)
    value = re.sub(r"(\w+)[ -]free\b", r"without \1", value)
    value = re.sub(r"\b(and|or)\s+(?:no|without|avoid)\s+", r"\1 ", value)
    tags = set()
    for match in re.finditer(
        r"\b(?:allergic to|allergy to|avoid|without|no|exclude)\s+([a-z_]+(?:\s*(?:\band\b|\bor\b|,)\s*[a-z_]+)*)",
        value,
    ):
        for word in re.split(r"\s*(?:\band\b|\bor\b|,)\s*", match[1]):
            if word in {"i", "please", "under", "budget", "with", "in", "for", "order", "get", "add"}:
                break
            if word not in ALLERGENS:
                raise Failure("UNKNOWN_ALLERGEN", "I can't verify that exclusion. Which listed allergen should I avoid?")
            tags.add(ALLERGENS[word])
            if word in {"nut", "nuts"}:
                tags.add("peanut")
    if re.search(r"\ballerg(?:y|ic|ies)\b", text) and not tags:
        raise Failure("UNKNOWN_ALLERGEN", "Which listed allergen should I avoid?")
    return sorted(tags)


def get_limits(text):
    limits = {}
    allergens = exclusions(text)
    if allergens:
        limits["allergens"] = allergens
    for pattern, diet in [(r"jain", "jain"), (r"egg[ei]tarian", "eggetarian"),
                          (r"veg(?:etarian)?", "veg")]:
        if re.search(r"\b(" + pattern + r")\b", text.replace("non-veg", "nonveg")):
            limits["diet"] = diet
            break
    if re.search(r"\b(?:not spicy|mild|low spice)\b", text):
        limits["max_spice_level"] = 2
    elif re.search(r"\bspicy\b", text) and "less spicy" not in text:
        limits["min_spice_level"] = 3
    for name in CUISINES:
        if name != "biryani" and re.search(r"\b" + name.rstrip("s") + r"s?\b", text):
            limits["cuisine"] = name
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    for match in re.finditer(r"(\d+)\s*(?:mins?|minutes?)\b", text):
        limits["max_eta_minutes"] = min(int(match[1]), limits.get("max_eta_minutes", 1440))
    prices = re.findall(
        r"(?:under|below|within|up to|max(?:imum)?|budget(?: of)?|less than|at most|₹|rs\.?|inr)"
        r"\s*(?:₹|rs\.?|inr)?\s*(\d+)\b(?!\s*(?:mins?|minutes?)\b)", text,
    )
    if prices:
        limits["max_total"] = min(map(int, prices))
    Constraints.model_validate(limits)
    return limits


@dataclass
class Intent:
    limits: dict
    quantity: int | None
    edit: bool
    swap: bool
    named: list[str]
    browse: bool


def parse(text):
    text = clean(text)
    limits = get_limits(text)
    swap = bool(re.search(r"\b(swap|replace|instead|less spicy)\b", text))
    edit = bool(re.search(r"\b(make (?:it|that)|quantity|change (?:it|quantity)|double it|remove)\b", text))
    match = re.search(
        rf"\b(?:make (?:it|that)|quantity(?: to)?|change it to|for|order|add|get me|i want)\s+"
        rf"({NUMBER})\b(?!\s*(?:minutes?|mins?|rupees|rs)\b)", text,
    ) or re.match(rf"^({NUMBER})\s+[a-z]", text)
    quantity = None
    if match:
        quantity = NUMBERS.get(match[1]) or int(match[1])
        if not 1 <= quantity <= 100:
            raise Failure("QUANTITY", "How many servings do you want, from 1 to 100?")
    target = re.split(r"\b(?:with|for|to)\b", text, maxsplit=1)[-1] if swap else text
    target = re.sub(r"\b(?:no|without|avoid|allergic to)\s+\w+|\b\w+[ -]free\b", "", target)
    names = [word.rstrip("s") for word in FOOD.findall(VENUE.sub("", target))]
    return Intent(limits, quantity, edit, swap, names,
                  bool(re.search(r"\b(show|find|list|suggest|recommend|options|menu|browse|how much|what is)\b", text)))
