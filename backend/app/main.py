from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .db import dishes, make_engine, restaurants
from .api import Throttle, router
from .config import Settings
from .errors import Problem
from .mcp_server import MCPTransport, make_manager
from .agent.provider import OpenRouter
from .chat import router as chat_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    if not settings.jwt_secret or len(settings.jwt_secret.get_secret_value().strip()) < 32:
        raise RuntimeError("Set JWT_SECRET to a random secret of at least 32 characters")
    app.state.secret = settings.jwt_secret.get_secret_value()
    app.state.eval_enabled = settings.eval_endpoint_enabled
    app.state.throttle = Throttle(settings.client_ip_header)
    app.state.mcp = make_manager(settings)
    app.state.mcp_url = settings.mcp_base_url
    app.state.provider = OpenRouter(settings)
    app.state.engine = make_engine()
    try:
        async with app.state.mcp.run():
            yield
    finally:
        app.state.engine.dispose()


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.include_router(router)
app.include_router(chat_router)
app.add_route("/mcp", MCPTransport(), methods=["POST", "GET", "DELETE"])


@app.exception_handler(Problem)
async def domain_error(request, error):
    headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else {}
    return JSONResponse(
        {"code": error.code, "message": error.message}, status_code=error.status, headers=headers
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    # FastAPI's default details can echo passwords and confirmation IDs.
    fields = [str(e["loc"][1]) for e in error.errors() if len(e["loc"]) > 1]
    return JSONResponse(
        {"code": "INVALID_INPUT", "message": "Check request fields", "fields": fields},
        status_code=422,
    )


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
