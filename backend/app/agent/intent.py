"""Conservative interpretation of explicit limits. Anything unclear about an allergen is a question."""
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
# Every word of every catalogue dish name, singular, plus common requests we do not stock.
# "veg" is a diet and "bowl" is a container, so neither identifies a dish.
# tests/test_intent.py fails if the catalogue gains a name this list cannot identify.
FOOD = set(
    "aloo paratha bhel puri butter chicken chettinad kathi roll chilli paneer chocolate brownie "
    "chole bhature crab masala dabeli dal makhani egg biryani fried rice fish fry fruit custard "
    "grilled gulab jamun hyderabadi idli sambar jeera kadai kung pao lemon medu vada millet "
    "khichdi mutton mysore pani peanut chikki tikka salad pav bhaji prawn curry quinoa rasmalai "
    "rava upma rogan josh schezwan sprout chaat dosa hakka noodle manchurian thali dum "
    "pizza burger dumpling soup rajma".split()
)
CUISINES = ("south indian", "north indian", "chinese", "street food", "biryani",
            "seafood", "healthy", "desserts")
ALLERGENS = {**{name: name for name in get_args(Allergen)}, **ALIASES}
ALLERGENS.update({"nuts": "tree_nut", "nut": "tree_nut", "soybeans": "soy", "lactose": "dairy"})
ALLERGEN = "|".join(sorted(ALLERGENS, key=len, reverse=True))
# Strictest first. Combining two stated diets keeps the earlier entry.
DIETS = ("jain", "veg", "eggetarian", "nonveg")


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
    text = re.sub(r"\b(?:aur|ya)\b", "and", text)
    # The negation follows the whole list: "peanut aur dairy ke bina".
    listed = rf"((?:{ALLERGEN})(?:\s*(?:,|and)\s*(?:{ALLERGEN}))*|\w+)"
    text = re.sub(rf"\b{listed} ke (?:bina|bagair)\b", r"without \1", text)
    text = re.sub(rf"\b{listed} se allergy(?: hai)?\b", r"allergic to \1", text)
    text = re.sub(r"\b(?:bina|bagair)\b", "without", text)
    text = re.sub(r"\b(\d+)\s*(?:rupaye|rupees?|rs\.?)?\s*(?:ke (?:andar|neeche)|se kam|tak)\b",
                  r"under \1", text)
    text = re.sub(r"\b(\d+)\s*(?:rupaye|rupees?)\b", r"₹\1", text)
    text = re.sub(rf"\b{listed}\s+(?:nahi|nahin)(?: chahiye)?\b", r"without \1", text)
    if re.search(r"\b(?:mat|nahin|nahi|allergy hai)\b", text):
        raise Failure("CLARIFY", "Kya avoid karna hai? Please specify the restriction in English.")
    if re.fullmatch(r"(?:isko |ise )?(?:do|2) kar do", text):
        return "make it two"
    text = re.sub(r"\bmujhe (ek|do|teen|\d+) (?=[a-z])", lambda m: "order " +
                  {"ek": "one", "do": "two", "teen": "three"}.get(m[1], m[1]) + " ", text)
    return text


CURRENCY = r"(?:₹|\brs\.?|\binr)"
REWRITES = [(re.compile(pattern), value) for pattern, value in (
    ("’", "'"),
    (r"\bcan'?t\b|\bcan not\b", "cannot"),
    (r"\bwon'?t\b", "will not"),
    (r"\b(do|does|should|must)n'?t\b", r"\1 not"),
    (r"\bvegans?\b", "veg without dairy and egg"),
    (r"\beggless\b", "without egg"),
    (r"\ballergies\s*[:-]", "allergies are"),
    (r"\btree[ _-]?nuts?\b", "tree_nut"),
    (r"\bshell fish\b", "shellfish"),
    (r"\bnon[ -]?veg(?:etarian)?\b|\bnot (?:a )?veg(?:etarian)?\b", "nonveg"),
    (r"\bnot allergic to anything\b|\b(?:no|(?:do not|never) have(?: any)?) (?:known |food )?allerg(?:y|ies)\b", ""),
    (r"(?<=\d),(?=\d{3}\b)", ""),
    (r"\b(\d+(?:\.\d+)?)\s*k\b", lambda m: str(int(float(m[1]) * 1000))),
    (rf"\bbetween\s+{CURRENCY}?\s*\d+\s*(?:and|to|-)\s*(?={CURRENCY}?\s*\d)", "under "),
    (rf"\b(?:no|not|never) (?:more|over|above|exceeding)(?: than)?(?=\s*{CURRENCY}?\s*\d)", "under"),
    (r"\bcheaper than\b|\bupto\b", "under"),
    (r"\bhalf an hour\b", "30 minutes"),
    (r"\b(?:an|one|1) hour\b", "60 minutes"),
    (r"\b(\d) hours\b", lambda m: str(int(m[1]) * 60) + " minutes"),
)]


def normalize(text):
    for pattern, value in REWRITES:
        text = pattern.sub(value, text)
    return text


TOKEN = re.compile(r"[a-z_]+|\d+|[^\s\w]")
# These always introduce a restriction, so an unknown word after them needs an answer.
RESTRICT = re.compile(
    r"\b(?:allerg(?:ic|y|ies) (?:to|from|are|is|include)|intoleran(?:t|ce) (?:to|of)|sensitive to|"
    r"avoid(?:ing)?|without|no|exclud(?:e|ing)|skip|omit|free (?:of|from)|nothing with|"
    r"(?:cannot|never|(?:do|does|will|should|must) not) (?:\w+ )?"
    r"(?:eat|have|include|contain|want(?! (?:to|it)\b)|like|take|tolerate|consume|put|use|add)|"
    r"not (?:contain|includ|hav)(?:ing|e))\b"
)
# These only count when an allergen follows: "remove the dosa" is an edit.
MAYBE = re.compile(r"\b(?:not|remove|hold|minus|drop|leave out)\b")
JOIN = {"and", "or", "nor", "&", "/", ","}
FILLER = {"any", "the", "a", "an", "added", "to", "of", "all", "with", "containing", "anything", "traces", ":"}
# Words that can follow a finished list: "no peanuts and under 300".
RESUME = set(
    "i im we my me it is am are be with in for from to at by on that this which please also but so then "
    "order get add give make show find list suggest recommend want need deliver delivered arrives arriving "
    "under below within less up max maximum budget rs inr around about something some food meal "
    "spicy mild light quick cheap jain veg vegetarian eggetarian nonveg breakfast lunch dinner dessert "
    "swap replace change remove no not without avoid cannot do does will should must never skip exclude "
    "omit hold allergic nothing feel".split()
) | set(NUMBERS)
SPICE = {"spice", "spicy", "spices", "hot", "too", "very", "so"}


def singular(word):
    return word.rstrip("s")


def foods(text):
    return [singular(w) for w in re.findall(r"[a-z]+", text) if singular(w) in FOOD]


def exclusions(text):
    """Return listed allergens to avoid, and the text with those phrases blanked out.

    Every mention of an allergen must be understood as a restriction or as part of a
    dish name. Otherwise ask, because silently dropping one could serve unsafe food.
    """
    found = list(TOKEN.finditer(text))
    words = [m[0] for m in found]
    starts = {m.start(): i for i, m in enumerate(found)}
    tags, used, unknown = set(), set(), False

    def take(i):
        tags.add(ALLERGENS[words[i]])
        if words[i] in {"nut", "nuts"}:
            tags.add("peanut")
        used.add(i)

    def scan(first, i, strict):
        """Read a list of allergens after a restriction. Report anything it cannot verify."""
        begin, joined, seen = i, None, False
        while i < len(words):
            if words[i] in ALLERGENS:
                take(i)
                joined, seen = None, True
            elif words[i] in JOIN and seen:
                joined = words[i]
            elif words[i] not in FILLER:
                break
            i += 1
        word = words[i] if i < len(words) else ""
        if seen:
            used.update(range(first, max(j for j in used if j >= begin) + 1))
            # "no peanuts, dosa" names a dish. "no peanuts or dosa" is unclear.
            return bool(joined and word.isalpha() and word not in RESUME
                        and not (joined == "," and singular(word) in FOOD))
        return strict and word not in SPICE | RESUME and (word.isalpha() or not word)

    for pattern, strict in ((RESTRICT, True), (MAYBE, False)):
        for match in pattern.finditer(text):
            after = next((i for i, m in enumerate(found) if m.start() >= match.end()), len(words))
            unknown |= scan(starts[match.start()], after, strict)

    for i, word in enumerate(words):
        if word not in {"allergy", "allergies", "allergic", "intolerant", "intolerance", "free"}:
            continue
        j = i - 1
        while j >= 0 and (words[j] in ALLERGENS or words[j] in JOIN or words[j] == "-"):
            if words[j] in ALLERGENS:
                take(j)
                used.update(range(j, i + 1))
            j -= 1
        if i in used:
            continue
        if word == "free":  # "sesame free" is a restriction, "with free delivery" is not
            before = words[i - 1] if i and words[i - 1] != "-" else words[i - 2] if i > 1 else ""
            unknown |= before.isalpha() and before not in RESUME and singular(before) not in FOOD
        else:
            unknown = True

    if unknown:
        # Keep what was understood, so answering the question cannot lose it.
        raise Failure("UNKNOWN_ALLERGEN", "I can't verify that exclusion. Which listed allergen should I avoid?",
                      {"allergens": sorted(tags)})
    for i, word in enumerate(words):
        follows = singular(words[i + 1]) if i + 1 < len(words) else ""
        if word in ALLERGENS and i not in used and (follows not in FOOD or follows in ALLERGENS):
            name = word.replace("_", " ")
            raise Failure("UNKNOWN_ALLERGEN", f"You mentioned {name}. Reply “no {name}” to avoid it, "
                          "or name the dish you want.", {"allergens": sorted(tags)})
    rest = "".join(" " if any(found[i].start() <= pos < found[i].end() for i in used) else char
                   for pos, char in enumerate(text))
    return sorted(tags), " ".join(rest.split())


TIME = re.compile(r"\b(\d+)\s*(?:mins?|minutes?)\b")
PRICES = (
    re.compile(rf"(?:\b(?:under|below|within|up to|max(?:imum)?|budget(?: of| is)?|less than|at most)|{CURRENCY})"
               rf"\s*{CURRENCY}?\s*(\d+)\b"),
    re.compile(r"\b(\d+)\s*(?:₹|/-|(?:rs|inr|rupees?|bucks)\b)"),
)


def get_limits(text):
    """Return the stated limits, any prices, and the words left over for quantities and dishes."""
    limits = {}
    allergens, text = exclusions(text)
    if allergens:
        limits["allergens"] = allergens
    for pattern, diet in ((r"jain", "jain"), (r"egg[ei]tarian", "eggetarian"), (r"veg(?:etarian)?", "veg")):
        if re.search(rf"\b{pattern}\b", text):
            limits["diet"] = diet
            break
    if re.search(r"\b(?:mild|low spice|(?:not|no|nothing|without|less|cannot|avoid)(?: (?:too|very|so|that|want|it|any|anything|eat|have|like))*"
                 r" spic(?:y|e))\b", text) and "less spicy" not in text:
        limits["max_spice_level"] = 2
    elif re.search(r"\bspicy\b", text) and "less spicy" not in text:
        limits["min_spice_level"] = 3
    for name in CUISINES:
        if name != "biryani" and re.search(r"\b" + name.rstrip("s") + r"s?\b", text):
            limits["cuisine"] = name
    times = [int(t) for t in TIME.findall(text)]
    if times:
        limits["max_eta_minutes"] = min(times)
    text = TIME.sub(" ", text)
    prices = []
    for pattern in PRICES:
        prices += map(int, pattern.findall(text))
        text = pattern.sub(" ", text)
    return limits, prices, " ".join(text.split())


@dataclass
class Intent:
    limits: dict
    quantity: int | None
    delta: int | None  # "one more" or "remove one"
    remove: bool
    edit: bool
    swap: bool
    named: list[str]
    source: str  # words that identify the cart item being changed
    browse: bool
    nonveg: bool


# Words after "order" or "get me" that describe a meal rather than name a dish.
GENERIC = RESUME | FILLER | SPICE | set(
    "whatever what anything nice good tasty healthy fresh best cheapest cheaper popular favourite favorite "
    "usual again now today tonight here same another more other different options option dish dishes item "
    "items snack snacks them him her us you your our everything eat have".split()
) | {word for name in CUISINES for word in (*name.split(), singular(name.split()[-1]))}


def unlisted_dish(text):
    """Return a requested food we do not know, so the search finds nothing and asks for consent."""
    match = re.search(rf"\b(?:order|want|need|craving|get me|give me)\s+(?:(?:some|an?|the|{NUMBER})\s+)*([a-z]+)", text)
    return [singular(match[1])] if match and match[1] not in GENERIC else []


def count(text):
    """Find the number of servings in text whose prices and times are already removed."""
    match = re.search(
        rf"\b(?:make (?:it|that|them)|quantity(?: to)?|change it to|for(?!\s+\d{{3}})|order|add|get me|give me|"
        rf"i want|i need|x)\s+({NUMBER})\b", text,
    ) or re.match(rf"^({NUMBER})\s+[a-z]", text)
    if not match:  # "I'd like 3 vada pav", "2 hot dosas"
        for near in re.finditer(rf"\b({NUMBER})\s+([a-z]+)(?:\s+([a-z]+))?", text):
            if singular(near[2]) in FOOD or (near[2] not in RESUME and singular(near[3] or "") in FOOD):
                match = near
                break
    if not match:
        return None, text
    quantity = NUMBERS.get(match[1]) or int(match[1])
    if not 1 <= quantity <= 100:
        raise Failure("QUANTITY", "How many servings do you want, from 1 to 100?")
    return quantity, text[:match.start(1)] + text[match.end(1):]


def parse(text):
    limits, prices, text = get_limits(normalize(clean(text)))
    names = VENUE.sub("", text)
    swap = bool(re.search(rf"\b(?:swap|replace|instead|less spicy)\b|\bchange\b.* to (?!(?:{NUMBER})\b)", text))
    remove = bool(re.search(r"\b(?:remove|delete)\b", text))
    more = re.search(rf"\b({NUMBER}) more\b", text)
    fewer = re.search(rf"\b(?:remove|delete) ({NUMBER})\b", text)
    step = more or fewer
    delta = (NUMBERS.get(step[1]) or int(step[1])) * (1 if more else -1) if step else None
    edit = remove or bool(more) or bool(re.search(
        r"\b(?:make (?:it|that|them|the)|quantity|change (?:it|quantity)|double)\b", text))
    quantity, rest = (None, names) if step else count(names)
    # A bare number above any allowed quantity can only be a price: "dosa for 300".
    prices += [int(n) for n in re.findall(r"\b\d{3,}\b", rest) if int(n) > 100]
    if prices:
        limits["max_total"] = min(prices)
    if edit and quantity is None and not step:
        numbers = re.findall(rf"\b({NUMBER})\b", rest)
        if len(numbers) == 1:  # "make the dosa two"
            quantity = NUMBERS.get(numbers[0]) or int(numbers[0])
    source, target = names, names
    if swap:
        parts = re.search(r"\b(?:swap|replace|change)\b(.*?)\b(?:with|for|to)\b(.*)", names)
        other = re.search(r"(.*)\binstead of\b(.*)", names)
        source, target = parts.groups() if parts else (other[2], other[1]) if other else ("", names)
    named = foods(target)
    if not (named or edit or swap or "cuisine" in limits):
        named = unlisted_dish(names)
    Constraints.model_validate(limits)
    return Intent(
        limits, quantity, delta, remove, edit, swap, named, source,
        bool(re.search(r"\b(show|find|list|suggest|recommend|options|menu|browse|how much|what is)\b", text)),
        bool(re.search(r"\bnonveg\b", text)),
    )


def combine(earlier, intent):
    """Merge limits from earlier turns. The latest words win, but safety limits only tighten."""
    new = intent.limits
    kept = dict(earlier)
    if intent.named or "cuisine" in new:
        kept.pop("cuisine", None)
    if "min_spice_level" in new:
        kept.pop("max_spice_level", None)
    if "max_spice_level" in new:
        kept.pop("min_spice_level", None)
    if intent.nonveg:
        kept.pop("diet", None)
    merged = {**kept, **new}
    allergens = set(kept.get("allergens", [])) | set(new.get("allergens", []))
    if allergens:
        merged["allergens"] = sorted(allergens)
    if "diet" in kept and "diet" in new:
        merged["diet"] = min(kept["diet"], new["diet"], key=DIETS.index)
    return merged


def safety(limits):
    """The part of a customer's limits that must never expire or be forgotten."""
    return {key: limits[key] for key in ("allergens", "diet") if limits.get(key)}
