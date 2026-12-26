from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel, ConfigDict, EmailStr, Field, SecretStr, StrictBool,
    field_validator, model_validator,
)

from .dataset import Allergen, City

CENTERS = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
Money = Annotated[int, Field(strict=True, gt=0, le=10_000_000)]
Quantity = Annotated[int, Field(strict=True, ge=1, le=100)]
DishID = Annotated[str, Field(pattern=r"^D[0-9]{4}$")]
Spice = Annotated[int, Field(strict=True, ge=0, le=5)]
ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "tree_nuts": "tree_nut", "treenut": "tree_nut", "treenuts": "tree_nut",
    "milk": "dairy", "eggs": "egg", "soya": "soy", "soybean": "soy",
    "shell_fish": "shellfish",
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("allergens", mode="before", check_fields=False)
    @classmethod
    def normalize(cls, values):
        if not isinstance(values, list) or len(values) > 32:
            raise ValueError("Supply an allergen list")
        names = set()
        for value in values:
            if not isinstance(value, str):
                raise ValueError("Invalid allergen")
            key = "_".join(value.lower().replace("-", " ").split())
            names.add(ALIASES.get(key, key))
        return sorted(names)

    @field_validator("city", mode="before", check_fields=False)
    @classmethod
    def city_name(cls, value):
        if not isinstance(value, str):
            raise ValueError("Invalid city")
        key = value.strip().title()
        return {"Bangalore": "Bengaluru", "Bombay": "Mumbai", "New Delhi": "Delhi"}.get(key, key)


class EvalProfile(Input):
    diet: Diet
    allergens: list[Allergen]
    city: City
    budget: Money = 500


class Credentials(Input):
    email: EmailStr
    password: SecretStr = Field(min_length=8, max_length=256)


class Address(Input):
    address: str = Field(default="", max_length=500)
    lat: float | None = Field(default=None, ge=-90, le=90, strict=True)
    lng: float | None = Field(default=None, ge=-180, le=180, strict=True)

    @model_validator(mode="after")
    def pair(self):
        if ("lat" in self.model_fields_set) != ("lng" in self.model_fields_set):
            raise ValueError("Provide both coordinates")
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Provide both coordinates")
        return self


class Signup(EvalProfile, Credentials, Address):
    pass


class ProfilePatch(Address):
    diet: Diet | None = None
    allergens: list[Allergen] = Field(default_factory=list)
    city: City | None = None
    budget: Money | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set or any(
            getattr(self, key) is None for key in self.model_fields_set - {"lat", "lng"}
        ):
            raise ValueError("Provide valid profile fields")
        return self


class Profile(EvalProfile):
    address: str
    lat: float
    lng: float
    profile_version: int


class Token(BaseModel):
    token: str


class Constraints(Input):
    diet: Diet | None = None
    allergens: list[Allergen] = Field(default_factory=list)
    max_total: Money | None = None
    max_eta_minutes: Annotated[int, Field(strict=True, gt=0, le=1440)] | None = None
    min_spice_level: Spice | None = None
    max_spice_level: Spice | None = None
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)
    budget_override: Money | None = None
    acknowledge_budget: StrictBool = False

    @model_validator(mode="after")
    def valid(self):
        if self.acknowledge_budget != (self.budget_override is not None):
            raise ValueError("An override requires a specific acknowledged amount")
        if self.min_spice_level is not None and self.max_spice_level is not None:
            if self.min_spice_level > self.max_spice_level:
                raise ValueError("Invalid spice range")
        return self


class Filters(Input):
    lower_spice: bool = False
    query: str | None = Field(default=None, max_length=100)
    cuisine: str | None = Field(default=None, max_length=80)
    diet: Diet | None = None
    veg_only: bool = False
    allergens: list[Allergen] = Field(default_factory=list)
    max_price: int | None = Field(default=None, gt=0)
    max_total: int | None = Field(default=None, gt=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    min_spice_level: int | None = Field(default=None, ge=0, le=5)
    max_spice_level: int | None = Field(default=None, ge=0, le=5)
    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class EditLimits(Input):
    expected_version: int | None = Field(default=None, ge=0, strict=True)
    max_total: Money | None = None
    max_eta_minutes: Annotated[int, Field(strict=True, gt=0, le=1440)] | None = None
    allergens: list[Allergen] = Field(default_factory=list)
    diet: Diet | None = None
    min_spice_level: Spice | None = None
    max_spice_level: Spice | None = None
    cuisine: str | None = Field(default=None, min_length=1, max_length=80)


class Add(EditLimits):
    dish_id: DishID
    quantity: Quantity = 1


class Update(EditLimits):
    quantity: int = Field(strict=True, ge=0, le=100)


class Swap(EditLimits):
    lower_spice: bool = False
    old_dish_id: DishID
    new_dish_id: DishID
    quantity: Quantity | None = None


class Approval(Input):
    high_value_ack: StrictBool = False


class Place(Input):
    confirmation_id: str = Field(min_length=1, max_length=128)


class Dish(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    price: int
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    allergens: list[Allergen]
    prep_minutes: int
    eta_minutes: int
    spice_level: int
    rating: float


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: City
    cuisine: str
    rating: float
    is_open: bool
    price_band: int
    open_hours: str


class Match(Restaurant):
    matched_dishes: list[Dish]


class Results(BaseModel):
    restaurants: list[Match]
    count: int


class Menu(Restaurant):
    dishes: list[Dish]
    count: int


class Item(Dish):
    quantity: int
    subtotal: int


class Cart(BaseModel):
    cart_id: UUID
    version: int
    items: list[Item]
    total: int
    eta_minutes: int
    constraints: Constraints
    requires_extra_approval: bool
    blocked_reason: str | None = None


class Preview(Cart):
    confirmation_id: str
    expires_at: datetime


class Order(BaseModel):
    order_id: UUID
    restaurant_id: str
    items: list[Item]
    status: str
    total: int
    eta_minutes: int
    placed_at: datetime
    cancelled_at: datetime | None
    timeline: list[str]
