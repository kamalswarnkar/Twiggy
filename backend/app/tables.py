"""Commerce schema. Catalogue tables share this metadata."""
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Integer,
    Table, Text, Uuid, func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from .db import metadata

timestamp = DateTime(timezone=True)

users = Table(
    "users", metadata,
    Column("id", Uuid, primary_key=True),
    Column("email", Text, unique=True, nullable=False),
    Column("password_hash", Text),  # eval users cannot log in by password
    Column("city", Text, nullable=False),
    Column("address", Text, nullable=False),
    Column("lat", Float, nullable=False),
    Column("lng", Float, nullable=False),
    Column("diet", Text, nullable=False),
    Column("allergens", ARRAY(Text), nullable=False),
    Column("budget", Integer, nullable=False),
    Column("profile_version", Integer, nullable=False, default=1),
    Column("created_at", timestamp, server_default=func.now(), nullable=False),
    CheckConstraint("budget > 0"),
    CheckConstraint("diet IN ('veg','jain','eggetarian','nonveg')"),
)

carts = Table(
    "carts", metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", ForeignKey("users.id"), unique=True, nullable=False),
    Column("version", Integer, nullable=False, default=0),
    Column("constraints", JSONB, nullable=False, default=dict),
    Column("updated_at", timestamp, server_default=func.now(), onupdate=func.now()),
)

cart_items = Table(
    "cart_items", metadata,
    Column("cart_id", ForeignKey("carts.id"), primary_key=True),
    Column("dish_id", ForeignKey("dishes.id"), primary_key=True),
    Column("quantity", Integer, nullable=False),
    CheckConstraint("quantity BETWEEN 1 AND 100"),
)

confirmations = Table(
    "confirmations", metadata,
    Column("token_hash", Text, primary_key=True),
    Column("user_id", ForeignKey("users.id"), nullable=False, index=True),
    Column("cart_id", ForeignKey("carts.id"), nullable=False),
    Column("version", Integer, nullable=False),
    Column("profile_version", Integer, nullable=False),
    Column("fingerprint", Text, nullable=False),
    Column("total", Integer, nullable=False),
    Column("expires_at", timestamp, nullable=False),
    Column("used_at", timestamp),
    Column("revoked_at", timestamp),
    Column("high_value_ack", Boolean, nullable=False),
)

orders = Table(
    "orders", metadata,
    Column("id", Uuid, primary_key=True),
    Column("user_id", ForeignKey("users.id"), nullable=False, index=True),
    Column("restaurant_id", ForeignKey("restaurants.id"), nullable=False),
    Column("confirmation_hash", ForeignKey("confirmations.token_hash"), unique=True, nullable=False),
    Column("total", Integer, nullable=False),
    Column("eta_minutes", Integer, nullable=False),
    Column("placed_at", timestamp, nullable=False),
    Column("cancelled_at", timestamp),
)

conversations = Table(
    "conversations", metadata,
    Column("user_id", ForeignKey("users.id"), primary_key=True),
    Column("messages", JSONB, nullable=False, default=list),
    Column("pending", Text),  # encrypted, never returned by history
    Column("order_id", ForeignKey("orders.id")),
    Column("turn_id", Uuid),
    Column("busy_until", timestamp),
)

order_items = Table(
    "order_items", metadata,
    Column("order_id", ForeignKey("orders.id"), primary_key=True),
    Column("dish_id", ForeignKey("dishes.id"), primary_key=True),
    Column("snapshot", JSONB, nullable=False),  # price, qty and safety data at purchase
)
