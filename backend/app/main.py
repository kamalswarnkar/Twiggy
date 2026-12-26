from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .db import dishes, make_engine, restaurants


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = make_engine()
    try:
        yield
    finally:
        app.state.engine.dispose()


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)


@app.get("/healthz")
def health():
    # Synchronous route runs in FastAPI's worker pool, leaving the event loop free.
    counts = select(
        select(func.count()).select_from(restaurants).scalar_subquery(),
        select(func.count()).select_from(dishes).scalar_subquery(),
    )
    try:
        with app.state.engine.connect() as conn:
            ready = conn.execute(counts).one() == (120, 3000)
    except SQLAlchemyError:
        ready = False
    if not ready:
        raise HTTPException(503, "Catalogue unavailable")
    return {"status": "ok"}
