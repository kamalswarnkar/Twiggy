"""Read the supplied v1 catalogue and check both representations before import."""
import csv
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from .config import ROOT

City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Allergen = Literal["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]


class Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Restaurant(Record):
    id: str
    name: str
    city: City
    cuisine: str
    description: str
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    rating: float = Field(ge=0, le=5)
    open_hours: str
    is_open: bool
    price_band: int = Field(ge=1, le=4)


class Dish(Record):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)  # v1 contains 430 zeros
    allergens: list[Allergen]
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0, le=5)


class Profile(Record):
    city: City
    allergens: list[Allergen]
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    budget: int | None = Field(default=None, gt=0)


class Intent(Record):
    id: int
    profile: Profile
    text: str = Field(min_length=1)
    expect: dict[str, bool | int | str] = Field(min_length=1)


def check_csv(path: Path, rows: list[dict]):
    with path.open(encoding="utf-8", newline="") as file:
        for line, (raw, row) in enumerate(zip(csv.DictReader(file), rows, strict=True), 2):
            expected = {
                k: ";".join(v) if isinstance(v, list) else str(v)
                for k, v in row.items()
            }
            if raw != expected:
                raise ValueError(f"{path.name} differs from JSON at record {line - 1}")


def load_dataset(folder: Path = ROOT / "dataset"):
    def read(name, model, ids):
        rows = json.loads((folder / f"{name}.json").read_bytes())
        TypeAdapter(list[model]).validate_python(rows)
        if Counter(row["id"] for row in rows) != Counter(ids):
            raise ValueError(f"{name}: missing, duplicate or unexpected IDs")
        if name != "intents":
            check_csv(folder / f"{name}.csv", rows)
        return rows  # import original dictionaries, without injecting model defaults

    restaurants = read("restaurants", Restaurant, [f"R{i:03}" for i in range(1, 121)])
    dishes = read("dishes", Dish, [f"D{i:04}" for i in range(1, 3001)])
    intents = read("intents", Intent, range(1, 41))
    if Counter(d["restaurant_id"] for d in dishes) != {r["id"]: 25 for r in restaurants}:
        raise ValueError("Expected 25 dishes per restaurant and no orphan dishes")
    if len({r["city"] for r in restaurants}) != 6:
        raise ValueError("Expected all six cities")
    return restaurants, dishes, intents


if __name__ == "__main__":
    restaurants, dishes, intents = load_dataset()
    print(len(restaurants), "restaurants,", len(dishes), "dishes,", len(intents), "intents")
    print("Cities", Counter(r["city"] for r in restaurants))
    print("Open", Counter(r["is_open"] for r in restaurants))
    print("Dish types", Counter(d["veg_type"] for d in dishes))
    print("Spice", Counter(d["spice_level"] for d in dishes))
    print("Allergens", Counter(a for d in dishes for a in d["allergens"]))
    print("Profile diets", Counter(i["profile"]["diet"] for i in intents))
    print("Expectations", Counter(k for i in intents for k in i["expect"]))
