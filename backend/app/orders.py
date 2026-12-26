"""Server-owned confirmation state and accelerated, time-based simulated orders."""
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select

from .errors import Problem, missing
from .schemas import Dish, Order, Preview
from .tables import confirmations, order_items, orders

STAGES = (
    (0, "PLACED"), (8, "ACCEPTED"), (18, "PREPARING"),
    (35, "OUT_FOR_DELIVERY"), (60, "DELIVERED"),
)


def now():
    return datetime.now(UTC)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def checked_cart(session):
    cart = session.snapshot(session.quantities())
    if not cart.items:
        raise Problem("EMPTY_CART", "Add a dish before checkout")
    # Includes item IDs, quantities, prices, ETA, constraints and cart version.
    return cart, digest(json.dumps(cart.model_dump(mode="json"), sort_keys=True))


def require_ack():
    raise Problem("HIGH_VALUE_APPROVAL_REQUIRED", "Preview first and separately acknowledge the total")


def preview(session, high_value_ack=False):
    cart, fingerprint = checked_cart(session)
    if high_value_ack:
        prior = session.conn.execute(
            select(confirmations).where(
                session.active_confirmations(),
                confirmations.c.fingerprint == fingerprint,
                confirmations.c.profile_version == session.profile.profile_version,
                confirmations.c.high_value_ack.is_(False),
            ).with_for_update()
        ).first()
        if not cart.requires_extra_approval or not prior or prior.expires_at <= now():
            require_ack()
    session.revoke()
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(minutes=5)
    session.conn.execute(confirmations.insert().values(
        token_hash=digest(token), cart_id=session.cart_id, user_id=session.uid,
        version=session.version, profile_version=session.profile.profile_version,
        fingerprint=fingerprint, total=cart.total, expires_at=expires,
        high_value_ack=high_value_ack,
    ))
    return Preview(
        **cart.model_dump(exclude={"requires_extra_approval"}),
        requires_extra_approval=cart.requires_extra_approval and not high_value_ack,
        confirmation_id=token, expires_at=expires,
    )


def place(session, token):
    key = digest(token)
    row = session.conn.execute(
        select(confirmations).where(
            session.active_confirmations(), confirmations.c.token_hash == key,
        ).with_for_update()
    ).first()
    if not row:
        raise Problem("CONFIRMATION_INVALID", "Get a new preview before ordering")
    cart, fingerprint = checked_cart(session)
    instant = now()
    if row.expires_at <= instant:
        raise Problem("CONFIRMATION_EXPIRED", "Preview expired, request a new one")
    if (row.version != cart.version or row.profile_version != session.profile.profile_version
            or row.fingerprint != fingerprint or row.total != cart.total):
        raise Problem("CART_CHANGED", "Review the updated cart")
    if cart.requires_extra_approval and not row.high_value_ack:
        require_ack()

    order_id = uuid4()
    session.conn.execute(
        confirmations.update().where(confirmations.c.token_hash == key).values(used_at=instant)
    )
    session.conn.execute(orders.insert().values(
        id=order_id, user_id=session.uid, confirmation_hash=key,
        restaurant_id=cart.items[0].restaurant_id, total=cart.total,
        eta_minutes=cart.eta_minutes, placed_at=instant,
    ))
    session.conn.execute(order_items.insert(), [
        {"order_id": order_id, "dish_id": item.dish_id, "snapshot": item.model_dump()}
        for item in cart.items
    ])
    session.clear()
    return track(session, order_id)


def timeline(placed_at, cancelled_at, instant):
    elapsed = max(0, ((cancelled_at or instant) - placed_at).total_seconds())
    stages = [name for start, name in STAGES if elapsed >= start]
    if cancelled_at:
        stages.append("CANCELLED")
    return stages


def track(session, order_id, *, cancel=False):
    query = select(orders).where(orders.c.id == order_id, orders.c.user_id == session.uid)
    row = session.conn.execute(query.with_for_update() if cancel else query).first()
    if not row:
        raise missing()
    instant = now()
    stages = timeline(row.placed_at, row.cancelled_at, instant)
    cancelled = row.cancelled_at
    if cancel:
        if stages[-1] not in ("PLACED", "ACCEPTED"):
            raise Problem("INVALID_STATUS", "Order cannot be cancelled at this stage")
        cancelled = instant
        session.conn.execute(orders.update().where(
            orders.c.id == order_id, orders.c.user_id == session.uid
        ).values(cancelled_at=instant))
        stages.append("CANCELLED")
    items = session.conn.scalars(
        select(order_items.c.snapshot).where(order_items.c.order_id == row.id)
        .order_by(order_items.c.dish_id)
    ).all()
    return Order(
        order_id=row.id, restaurant_id=row.restaurant_id, items=items, status=stages[-1],
        total=row.total, eta_minutes=row.eta_minutes, placed_at=row.placed_at,
        cancelled_at=cancelled, timeline=stages,
    )


def history(session):
    ids = session.conn.scalars(
        select(orders.c.id).where(orders.c.user_id == session.uid)
        .order_by(orders.c.placed_at.desc(), orders.c.id)
    ).all()
    return [track(session, key) for key in ids]


def favourites(session, limits):
    """Rank delivered dish IDs for this user. Never reuse historical prices or permissions."""
    delivered = now() - timedelta(seconds=STAGES[-1][0])
    dish = order_items.c.dish_id
    ranked = session.conn.scalars(
        select(dish).select_from(order_items.join(orders)).where(
            orders.c.user_id == session.uid, orders.c.cancelled_at.is_(None),
            orders.c.placed_at <= delivered,
        ).group_by(dish).order_by(
            func.count().desc(), func.max(orders.c.placed_at).desc(), dish,
        ).limit(20)
    ).all()
    # This read-only tool owns a request-local Commerce instance. Project each
    # addition through the same full-cart checks as add_to_cart, without saving.
    session.tighten(limits)
    quantities = session.quantities()
    items = []
    for key in ranked:
        try:
            cart = session.snapshot({**quantities, key: quantities.get(key, 0) + limits.quantity})
        except Problem:
            continue
        item = next(i for i in cart.items if i.dish_id == key)
        items.append(Dish.model_validate(item.model_dump()))
        if len(items) == 3:
            break
    return {"items": items}
