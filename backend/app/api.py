"""Synchronous FastAPI adapters. Keep service transactions within worker calls."""
from collections import defaultdict, deque
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field

from . import auth, catalogue, orders
from .commerce import Commerce
from .errors import Problem, missing, unauthorized
from .schemas import (
    Add, Approval, Cart, Constraints, Credentials, DishID, EvalProfile, Filters, Menu,
    Order, Place, Preview, Profile, ProfilePatch, Results, Signup, Swap, Token, Update,
)

router = APIRouter(prefix="/api")
bearer = HTTPBearer(auto_error=False)


class Throttle:
    """Single-process guard for public account routes, keyed by direct peer."""

    def __init__(self):
        self.requests = defaultdict(deque)
        self.lock = Lock()

    def check(self, request, limit):
        key = (request.client.host if request.client else "unknown", request.url.path)
        with self.lock:
            cutoff = monotonic() - 60
            if len(self.requests) >= 1024:
                for peer in list(self.requests):
                    if self.requests[peer][-1] <= cutoff:
                        del self.requests[peer]
            queue = self.requests[key]
            while queue and queue[0] <= cutoff:
                queue.popleft()
            if len(queue) >= limit:
                raise Problem("RATE_LIMITED", "Try again in a minute", 429)
            queue.append(monotonic())


def current(request: Request, credentials: Annotated[
    HTTPAuthorizationCredentials | None, Depends(bearer)
]):
    if not credentials:
        raise unauthorized()
    uid = auth.verify(credentials.credentials, request.app.state.secret)
    with request.app.state.engine.begin() as conn:
        yield Commerce(conn, uid, write=request.method != "GET")


Session = Annotated[Commerce, Depends(current, scope="function")]


@router.post("/eval/token")
def eval_token(body: EvalProfile, request: Request) -> Token:
    state = request.app.state
    if not state.eval_enabled:
        raise missing()
    state.throttle.check(request, 120)
    with state.engine.begin() as conn:
        return auth.register(conn, body, state.secret)


@router.post("/auth/signup")
def signup(body: Signup, request: Request) -> Token:
    state = request.app.state
    state.throttle.check(request, 30)
    with state.engine.begin() as conn:
        return auth.register(conn, body, state.secret)


@router.post("/auth/login")
def login(body: Credentials, request: Request) -> Token:
    state = request.app.state
    state.throttle.check(request, 30)
    with state.engine.begin() as conn:
        return auth.login(conn, body, state.secret)


@router.get("/profile")
def profile(session: Session) -> Profile:
    return session.profile


class UpdatedProfile(Profile):
    cart: Cart


@router.patch("/profile")
def edit_profile(body: ProfilePatch, session: Session) -> UpdatedProfile:
    cart = session.edit_profile(body)
    return UpdatedProfile(**session.profile.model_dump(), cart=cart)


@router.get("/restaurants")
def search(session: Session, filters: Annotated[Filters, Query()]) -> Results:
    return catalogue.search(session, filters)


class MenuFilters(Filters):
    limit: int = Field(default=25, ge=1, le=100)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, session: Session, filters: Annotated[MenuFilters, Query()]) -> Menu:
    return catalogue.search(session, filters, restaurant_id)


@router.get("/cart")
def view_cart(session: Session) -> Cart:
    return session.view()


@router.patch("/cart/constraints")
def constraints(body: Constraints, session: Session) -> Cart:
    return session.set_constraints(body)


@router.post("/cart/items")
def add(body: Add, session: Session) -> Cart:
    return session.add(body)


@router.patch("/cart/items/{dish_id}")
def update(dish_id: DishID, body: Update, session: Session) -> Cart:
    return session.update(dish_id, body.quantity, body)


@router.delete("/cart/items/{dish_id}")
def remove(dish_id: DishID, session: Session) -> Cart:
    return session.update(dish_id, 0)


@router.post("/cart/swap")
def swap(body: Swap, session: Session) -> Cart:
    return session.swap(body)


@router.delete("/cart")
def clear(session: Session) -> Cart:
    return session.clear()


@router.post("/orders/preview")
def preview(session: Session, body: Approval = Approval()) -> Preview:
    return orders.preview(session, body.high_value_ack)


@router.post("/orders/place")
def place(body: Place, session: Session) -> Order:
    return orders.place(session, body.confirmation_id)


@router.get("/orders")
def history(session: Session) -> list[Order]:
    return orders.history(session)


@router.get("/orders/{order_id}")
def track(order_id: UUID, session: Session) -> Order:
    return orders.track(session, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: UUID, session: Session) -> Order:
    return orders.track(session, order_id, cancel=True)
