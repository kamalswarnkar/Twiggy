"""A single owner-scoped thread. A short database lease rejects overlapping turns."""
import base64
import hashlib
import json
from datetime import timedelta
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from ..errors import Problem, unauthorized
from ..tables import conversations as chat, orders, users
from .intent import safety

APPROVAL_SECONDS = 300


def cipher(secret):
    key = hashlib.sha256(b"twiggy-chat-v1:" + secret.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def history(engine, uid):
    with engine.connect() as conn:
        return conn.scalar(select(chat.c.messages).where(chat.c.user_id == uid)) or []


def begin(engine, secret, uid, reply_to):
    with engine.begin() as conn:
        if not conn.scalar(select(users.c.id).where(users.c.id == uid)):
            raise unauthorized()
        conn.execute(insert(chat).values(user_id=uid).on_conflict_do_nothing())
        row = conn.execute(select(chat).where(chat.c.user_id == uid).with_for_update()).one()
        now = conn.scalar(select(func.clock_timestamp()))
        if row.busy_until and row.busy_until > now:
            raise Problem("TURN_BUSY", "Wait for the current turn to finish")
        if reply_to and reply_to != row.turn_id:
            raise Problem("STALE_TURN", "Review the latest response first")
        # Read the latest order from its own table. It may have been placed over MCP,
        # or by a turn whose browser disconnected before the reply was saved.
        order_id = conn.scalar(select(orders.c.id).where(orders.c.user_id == uid)
                               .order_by(orders.c.placed_at.desc()).limit(1))
        turn_id = uuid4()
        # Consume the previous approval opportunity before any network calls.
        conn.execute(chat.update().where(chat.c.user_id == uid).values(
            turn_id=turn_id, busy_until=now + timedelta(seconds=120), pending=None,
        ))
    pending = {}
    if row.pending:
        try:
            box = cipher(secret)
            pending = json.loads(box.decrypt(row.pending.encode()))
            if now.timestamp() - box.extract_timestamp(row.pending.encode()) > APPROVAL_SECONDS:
                # Approvals expire. A stated allergy or diet does not.
                pending = {"limits": safety(pending.get("limits", {}))}
        except InvalidToken:
            pass
    return turn_id, row.messages, pending, order_id


def finish(engine, secret, uid, turn_id, messages, pending):
    sealed = cipher(secret).encrypt(json.dumps(pending).encode()).decode() if pending else None
    with engine.begin() as conn:
        changed = conn.execute(chat.update().where(
            chat.c.user_id == uid, chat.c.turn_id == turn_id,
        ).values(messages=messages[-20:], pending=sealed, busy_until=None))
        if changed.rowcount != 1:
            raise Problem("STALE_TURN", "The conversation changed. Check your cart.")
