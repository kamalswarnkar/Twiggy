"""Authenticated SSE endpoint. Never hold a commerce transaction during inference."""
import asyncio
import json
import logging
import re
from contextlib import suppress
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import Field, ValidationError, field_validator

from . import auth
from .agent import state
from .agent.client import connect
from .agent.provider import Failure, OpenRouter
from .agent.runner import Turn
from .api import bearer
from .errors import Problem, unauthorized
from .schemas import Input

router = APIRouter()
logger = logging.getLogger(__name__)


class Message(Input):
    message: str = Field(min_length=1, max_length=1500)
    reply_to: UUID | None = None

    @field_validator("message")
    @classmethod
    def public_text(cls, value):
        # Refuse pasted credentials before storage, event output or model input.
        if not value.strip() or re.search(
            r"(?i)(bearer\s+|sk-[a-z0-9_-]{12,}|[a-z0-9_-]{40,}|"
            r"(?:password|api[_ ]?key|confirmation_id)\s*[:=])", value
        ):
            raise ValueError("Enter an order request without credentials")
        return value.strip()


def identity(request: Request, credentials=Depends(bearer)):
    if not credentials:
        raise unauthorized()
    return auth.verify(credentials.credentials, request.app.state.secret), credentials.credentials


@router.get("/api/chat")
def history(request: Request, account=Depends(identity)):
    return {"messages": state.history(request.app.state.engine, account[0])}


async def produce(app, uid, token, body, emit):
    turn_id, messages, prior, order_id = await to_thread.run_sync(
        state.begin, app.engine, app.secret, uid, body.reply_to,
    )
    turn = None
    pending = {}
    limits = prior.get("limits", {})
    answer = None
    try:
        async with asyncio.timeout(95):
            async with connect(app.mcp_url, token, emit) as tools:
                turn = Turn(tools, app.provider, messages, prior, order_id, emit)
                try:
                    answer = await turn.run(body.message)
                    pending = turn.pending
                except Failure as exc:
                    answer = exc.message
                    emit("error", code=exc.code, message=answer)
                except ValidationError:
                    answer = "Please check your quantities, time and spending limits."
                    emit("error", code="INVALID_INPUT", message=answer)
    except asyncio.CancelledError:
        pending = {}
        raise
    except Exception as exc:
        pending = {}
        logger.warning("Chat transport failed (%s)", type(exc).__name__)
        answer = "Connection interrupted. Check your cart and orders before retrying."
        emit("error", code="TRANSPORT_ERROR", message=answer)
    finally:
        if answer:
            messages.extend([
                {"role": "user", "content": body.message},
                {"role": "assistant", "content": (turn.prefix if turn else "") + answer},
            ])
        # A failed or cancelled turn loses its approval, never the customer's limits.
        limits = turn.limits if turn else limits
        if limits:
            pending = {"limits": limits, **pending}
        await asyncio.shield(to_thread.run_sync(
            state.finish, app.engine, app.secret, uid, turn_id, messages, pending,
        ))
    emit("text_delta", text=answer)
    emit("done", turn_id=str(turn_id), stage=pending.get("stage", "BUILDING"),
         tool_calls=turn.tools.count if turn else 0, usage=turn.usage if turn else [],
         model=app.provider.settings.llm_model if isinstance(app.provider, OpenRouter) else None)


@router.post("/api/chat", response_class=StreamingResponse)
async def chat(body: Message, request: Request, account=Depends(identity)):
    # Eval tokens are free to mint, so limit inference by client address, not by user.
    request.app.state.throttle.check(request, 30)
    queue = asyncio.Queue()

    def emit(event, **data):
        queue.put_nowait(f"event: {event}\ndata: {json.dumps(data)}\n\n")

    async def worker():
        try:
            await produce(request.app.state, *account, body, emit)
        except Problem as exc:
            emit("error", code=exc.code, message=exc.message)
            emit("done")
        except Exception as exc:
            logger.error("Chat unavailable (%s)", type(exc).__name__)
            emit("error", code="CHAT_UNAVAILABLE", message="Check your order state before retrying.")
            emit("done")
        finally:
            queue.put_nowait(None)

    async def stream():
        # Keep the SDK session's task group in one task, including on disconnect.
        task = asyncio.create_task(worker())
        try:
            while (event := await queue.get()) is not None:
                yield event
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
    })
