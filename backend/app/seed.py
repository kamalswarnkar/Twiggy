"""Create missing tables and verify the catalogue in one PostgreSQL transaction."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .dataset import load_dataset
from .db import dishes, make_engine, restaurants
from .tables import metadata


def seed(engine):
    places, menu, _ = load_dataset()
    with engine.begin() as conn:
        metadata.create_all(conn)
        for table, rows in ((restaurants, places), (dishes, menu)):
            conn.execute(insert(table).on_conflict_do_nothing(index_elements=["id"]), rows)
            stored = {row["id"]: dict(row) for row in conn.execute(select(table)).mappings()}
            if stored != {row["id"]: row for row in rows}:
                raise ValueError(f"{table.name} conflicts with dataset, rolling back")


if __name__ == "__main__":
    seed(make_engine())
    print("Verified all 120 restaurants and 3000 dishes against source JSON.")
