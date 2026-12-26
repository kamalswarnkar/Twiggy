from uuid import uuid4

import httpx
import pytest
from sqlalchemy import URL, create_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app import main
from app.config import Settings
from app.seed import seed


@pytest.fixture
def database(monkeypatch):
    # Use a unique schema on the local Compose database, never a hosted DATABASE_URL.
    password = Settings().postgres_password
    if not password:
        pytest.fail("Configure local POSTGRES_PASSWORD and start the Compose database")
    url = URL.create(
        "postgresql+psycopg", username="twiggy", password=password.get_secret_value(),
        host="127.0.0.1", port=55432, database="twiggy",
    )
    engine = create_engine(url)
    schema = "test_" + uuid4().hex
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
    isolated = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    monkeypatch.setattr(main, "make_engine", lambda: isolated)
    try:
        yield isolated
    finally:
        isolated.dispose()
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def api(database):
    seed(database)
    async with main.lifespan(main.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test/api/"
    ) as client:
        yield client
