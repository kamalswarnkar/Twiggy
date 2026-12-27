"""One authenticated user and one short transaction per operation."""
from datetime import UTC, datetime

from sqlalchemy import select

from .catalogue import load_dishes
from .errors import Problem, missing, unauthorized
from .guardrails import HIGH_VALUE, validate_dish, validate_total
from .schemas import CENTERS, Cart, Constraints, Item, Profile
from .tables import cart_items, carts, confirmations, users


class Commerce:
    def __init__(self, conn, uid, *, write):
        self.conn = conn
        self.uid = uid
        # Acquire locks in the same order for every writer. Shared locks keep
        # multi-query reads consistent without serializing readers.
        user = conn.execute(
            select(*(users.c[name] for name in Profile.model_fields))
            .where(users.c.id == uid).with_for_update(read=not write)
        ).mappings().first()
        if not user:
            raise unauthorized()
        self.profile = Profile.model_validate(user)
        row = conn.execute(
            select(carts).where(carts.c.user_id == uid).with_for_update(read=not write)
        ).one()
        self.cart_id = row.id
        self.version = row.version
        self.constraints = Constraints.model_validate(row.constraints)

    def active_confirmations(self):
        c = confirmations.c
        return (
            (c.user_id == self.uid) & (c.cart_id == self.cart_id)
            & c.used_at.is_(None) & c.revoked_at.is_(None)
        )

    def revoke(self):
        self.conn.execute(
            confirmations.update().where(self.active_confirmations())
            .values(revoked_at=datetime.now(UTC))
        )

    def _advance(self):
        self.version += 1
        self.conn.execute(
            carts.update().where(carts.c.user_id == self.uid, carts.c.id == self.cart_id)
            .values(version=self.version, constraints=self.constraints.model_dump())
        )
        self.revoke()

    def edit_profile(self, patch):
        changes = patch.model_dump(exclude_unset=True)
        city = changes.get("city", self.profile.city)
        if city != self.profile.city:
            changes.setdefault("address", "")
        if (city != self.profile.city and "lat" not in changes) or (
            "lat" in changes and changes["lat"] is None
        ):
            changes["lat"], changes["lng"] = CENTERS[city]
        changes["profile_version"] = self.profile.profile_version + 1
        self.conn.execute(users.update().where(users.c.id == self.uid).values(**changes))
        self.profile = self.profile.model_copy(update=changes)
        # A safety update must succeed even if the old cart is now unsafe.
        self.constraints = self.constraints.model_copy(
            update={"budget_override": None, "acknowledge_budget": False}
        )
        self._advance()
        return self.view()

    def quantities(self):
        return dict(self.conn.execute(
            select(cart_items.c.dish_id, cart_items.c.quantity)
            .where(cart_items.c.cart_id == self.cart_id)
        ).all())

    def snapshot(self, quantities, *, allow_blocked=False):
        items = []
        blocked = None
        places = set()
        total = 0
        if quantities:
            for place, dish in load_dishes(self.conn, self.profile, ids=list(quantities)):
                places.add(dish.restaurant_id)
                quantity = quantities[dish.dish_id]
                if not 1 <= quantity <= 100:
                    raise Problem("INVALID_QUANTITY", "Choose 1 to 100 units per dish", 422)
                subtotal = dish.price * quantity
                total += subtotal
                items.append(Item(**dish.model_dump(), quantity=quantity, subtotal=subtotal))
                try:
                    validate_dish(self.profile, place, dish, self.constraints)
                except Problem as exc:
                    if not allow_blocked:
                        raise
                    blocked = blocked or exc.code
            if len(items) != len(quantities):
                raise missing()
            if len(places) > 1:
                raise Problem("CART_CONFLICT", "Clear the cart or swap before changing restaurants")
            try:
                validate_total(self.profile, self.constraints, total)
            except Problem as exc:
                if not allow_blocked:
                    raise
                blocked = blocked or exc.code
        return Cart(
            cart_id=self.cart_id, version=self.version, items=items, total=total,
            eta_minutes=max((item.eta_minutes for item in items), default=0),
            constraints=self.constraints, requires_extra_approval=total > HIGH_VALUE,
            blocked_reason=blocked,
        )

    def view(self):
        return self.snapshot(self.quantities(), allow_blocked=True)

    def set_constraints(self, patch):
        # Omitted fields survive the turn. A client must explicitly change a cap.
        changes = patch.model_dump(exclude_unset=True)
        if "budget_override" in changes:
            changes["acknowledge_budget"] = patch.acknowledge_budget
        try:
            self.constraints = Constraints.model_validate(self.constraints.model_dump() | changes)
        except ValueError:
            raise Problem("INVALID_CONSTRAINTS", "Check spice range and budget acknowledgement", 422)
        cart = self.snapshot(self.quantities())
        self._advance()
        cart.version = self.version
        return cart

    def _save(self, quantities, *, allow_blocked=False):
        # Validate the complete proposed cart before touching any item rows.
        cart = self.snapshot(quantities, allow_blocked=allow_blocked)
        self.conn.execute(cart_items.delete().where(cart_items.c.cart_id == self.cart_id))
        if quantities:
            self.conn.execute(cart_items.insert(), [
                {"cart_id": self.cart_id, "dish_id": key, "quantity": qty}
                for key, qty in quantities.items()
            ])
        self._advance()
        cart.version = self.version
        return cart

    def tighten(self, item):
        # Inline restrictions can only tighten the current order. They persist
        # together with the item after the projected cart passes every check.
        limits = self.constraints
        if item.expected_version is not None and item.expected_version != self.version:
            raise Problem("CART_CHANGED", "Cart changed. Review it before editing")
        for field in ("max_total", "max_eta_minutes", "max_spice_level"):
            proposed = getattr(item, field)
            current = getattr(limits, field)
            if proposed is not None and (current is None or proposed < current):
                setattr(limits, field, proposed)
        if item.min_spice_level is not None:
            limits.min_spice_level = max(limits.min_spice_level or 0, item.min_spice_level)
        if item.cuisine:
            if limits.cuisine and limits.cuisine.casefold() != item.cuisine.casefold():
                raise Problem("CUISINE_CONFLICT", "Change the active cuisine first")
            limits.cuisine = item.cuisine
        if (limits.min_spice_level or 0) > (5 if limits.max_spice_level is None else limits.max_spice_level):
            raise Problem("SPICE_CONFLICT", "Incompatible spice limits")
        limits.allergens = sorted(set(limits.allergens).union(item.allergens))
        diets = ("jain", "veg", "eggetarian", "nonveg")
        if item.diet and (not limits.diet or diets.index(item.diet) < diets.index(limits.diet)):
            limits.diet = item.diet

    def add(self, item):
        self.tighten(item)
        quantities = self.quantities()
        quantities[item.dish_id] = quantities.get(item.dish_id, 0) + item.quantity
        return self._save(quantities)

    def update(self, dish_id, quantity, limits=None):
        if limits:
            self.tighten(limits)
        quantities = self.quantities()
        if dish_id not in quantities:
            raise missing()
        # Taking food out is always allowed. Otherwise a cart blocked by a profile change
        # could not be repaired one dish at a time. Preview and placement still check it all.
        reducing = quantity < quantities[dish_id]
        if quantity:
            quantities[dish_id] = quantity
        else:
            del quantities[dish_id]
        return self._save(quantities, allow_blocked=reducing)

    def swap(self, swap):
        quantities = self.quantities()
        if swap.old_dish_id not in quantities:
            raise missing()
        if swap.lower_spice:
            current = self.snapshot(quantities)
            previous_spice = next(i.spice_level for i in current.items if i.dish_id == swap.old_dish_id)
            if swap.max_spice_level is None or swap.max_spice_level >= previous_spice:
                raise Problem("SPICE_CONFLICT", "Specify a lower spice ceiling")
            self.constraints.min_spice_level = None
        self.tighten(swap)
        previous = quantities.pop(swap.old_dish_id)
        quantities[swap.new_dish_id] = quantities.get(swap.new_dish_id, 0) + (swap.quantity or previous)
        return self._save(quantities)

    def clear(self):
        self.constraints = Constraints()
        return self._save({})
