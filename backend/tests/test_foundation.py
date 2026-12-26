import httpx
import pytest
from sqlalchemy import select

from app import main
from app.dataset import check_csv, load_dataset
from app.db import dishes, restaurants
from app.seed import seed


def test_supplied_dataset():
    places, menu, intents = load_dataset()
    assert (len(places), len(menu), len(intents)) == (120, 3000, 40)
    assert sum(d["spice_level"] == 0 for d in menu) == 430
    assert sum("budget" not in i["profile"] for i in intents) == 39


def test_csv_mismatch_fails(tmp_path):
    path = tmp_path / "fixture.csv"
    path.write_text("id,price\nA,10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="differs"):
        check_csv(path, [{"id": "A", "price": 11}])


@pytest.mark.anyio
@pytest.mark.parametrize("anyio_backend", ["asyncio"])
async def test_readiness_and_repeat_seed(database, anyio_backend):
    transport = httpx.ASGITransport(app=main.app)
    async with main.lifespan(main.app), httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        unavailable = await client.get("/healthz")
        assert unavailable.status_code == 503
        assert unavailable.json() == {"detail": "Catalogue unavailable"}
        seed(database)
        seed(database)
        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        with database.connect() as conn:
            places, menu, _ = load_dataset()
            for table, source in ((restaurants, places), (dishes, menu)):
                stored = conn.execute(select(table).order_by(table.c.id)).mappings().all()
                assert stored == sorted(source, key=lambda row: row["id"])


def test_conflicting_record_rolls_back_import(database):
    seed(database)
    with database.begin() as conn:
        conn.execute(dishes.delete().where(dishes.c.id == "D0001"))
        conn.execute(dishes.update().where(dishes.c.id == "D0002").values(price=0))
    with pytest.raises(ValueError, match="conflicts"):
        seed(database)
    with database.connect() as conn:
        assert conn.scalar(select(dishes.c.id).where(dishes.c.id == "D0001")) is None
