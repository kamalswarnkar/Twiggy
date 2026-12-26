from sqlalchemy import func, select

from .db import dishes, restaurants
from .errors import Problem, missing
from .guardrails import eta, validate_dish, validate_total
from .schemas import Dish, Filters, Match, Menu, Restaurant, Results

# Only project public metadata. The underlying descriptions are untrusted.
R = restaurants.c
D = dishes.c
PUBLIC = (R.id.label("restaurant_id"), R.name, R.city, R.cuisine, R.rating,
          R.is_open, R.open_hours, R.price_band, R.lat, R.lng)


def load_dishes(conn, profile, *, ids=None, place_id=None, filters=None):
    statement = select(
        *PUBLIC, D.id.label("dish_id"), D.name.label("dish_name"),
        D.rating.label("dish_rating"), D.veg_type, D.jain_friendly, D.spice_level,
        D.allergens, D.price, D.prep_minutes,
    ).select_from(restaurants.join(dishes))
    if ids is not None:
        # Keep current prices and availability stable until cart/checkout commit.
        statement = statement.where(D.id.in_(ids)).order_by(D.id).with_for_update(read=True)
    else:
        statement = statement.where(R.city == profile.city, R.is_open.is_(True))
        if place_id:
            statement = statement.where(R.id == place_id)
        if filters.cuisine:
            statement = statement.where(func.lower(R.cuisine) == filters.cuisine.lower())
        if filters.min_rating is not None:
            statement = statement.where(R.rating >= filters.min_rating)
        if filters.max_price is not None:
            statement = statement.where(D.price <= filters.max_price)
        if filters.max_total is not None:
            statement = statement.where(D.price <= filters.max_total)
        if filters.query:
            for word in filters.query.lower().split():
                statement = statement.where(
                    func.lower(R.name + " " + R.cuisine + " " + D.name).contains(word, autoescape=True)
                )
    for row in conn.execute(statement).mappings():
        dish = Dish(
            dish_id=row["dish_id"], restaurant_id=row["restaurant_id"],
            name=row["dish_name"], rating=row["dish_rating"], price=row["price"],
            veg_type=row["veg_type"], jain_friendly=row["jain_friendly"],
            spice_level=row["spice_level"], allergens=row["allergens"],
            prep_minutes=row["prep_minutes"], eta_minutes=eta(profile, row, row["prep_minutes"]),
        )
        yield row, dish


def rank(dish):
    return dish.eta_minutes, -dish.rating, dish.dish_id


def search(session, filters: Filters, place_id=None):
    groups = {}
    limits = session.constraints
    if filters.lower_spice and filters.max_spice_level is not None:
        # Explore a requested milder swap without editing the current order.
        limits = limits.model_copy(update={"min_spice_level": None})
    if place_id:
        row = session.conn.execute(
            select(*PUBLIC).where(R.id == place_id, R.city == session.profile.city)
        ).mappings().first()
        if not row:
            raise missing()
        place = Restaurant.model_validate(row)
    for row, dish in load_dishes(session.conn, session.profile, place_id=place_id, filters=filters):
        try:
            validate_dish(session.profile, row, dish, limits, filters)
            validate_total(session.profile, session.constraints, dish.price)
        except Problem:
            continue
        if dish.restaurant_id not in groups:
            groups[dish.restaurant_id] = Match(**row, matched_dishes=[])
        groups[dish.restaurant_id].matched_dishes.append(dish)
    for group in groups.values():
        group.matched_dishes.sort(key=rank)
    page = slice(filters.offset, filters.offset + filters.limit)
    if place_id:
        menu = groups[place_id].matched_dishes if place_id in groups else []
        return Menu(**place.model_dump(), dishes=menu[page], count=len(menu))
    results = sorted(groups.values(), key=lambda g: (
        g.matched_dishes[0].eta_minutes, -g.rating, g.restaurant_id,
    ))
    return Results(restaurants=results[page], count=len(results))
