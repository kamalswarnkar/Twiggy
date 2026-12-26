from sqlalchemy import (
    Boolean, Column, Float, ForeignKey, Integer, MetaData, Table, Text, create_engine,
)
from sqlalchemy.dialects.postgresql import ARRAY

from .config import Settings


def make_engine():
    return create_engine(
        Settings().db_url(), pool_pre_ping=True, pool_timeout=3,
        connect_args={"connect_timeout": 3}, hide_parameters=True,
    )


metadata = MetaData()
restaurants = Table(
    "restaurants", metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("city", Text, nullable=False, index=True),
    Column("cuisine", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("lat", Float, nullable=False),
    Column("lng", Float, nullable=False),
    Column("rating", Float, nullable=False),
    Column("open_hours", Text, nullable=False),
    Column("is_open", Boolean, nullable=False),
    Column("price_band", Integer, nullable=False),
)
dishes = Table(
    "dishes", metadata,
    Column("id", Text, primary_key=True),
    Column("restaurant_id", ForeignKey("restaurants.id"), nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("veg_type", Text, nullable=False),
    Column("jain_friendly", Boolean, nullable=False),
    Column("spice_level", Integer, nullable=False),
    Column("allergens", ARRAY(Text), nullable=False),
    Column("price", Integer, nullable=False),
    Column("prep_minutes", Integer, nullable=False),
    Column("rating", Float, nullable=False),
)
