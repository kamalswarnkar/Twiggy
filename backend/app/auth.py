"""Password accounts and passwordless evaluator identities use the same JWT verifier."""
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .errors import Problem, unauthorized
from .schemas import CENTERS, Credentials, EvalProfile, Signup, Token
from .tables import carts, users

hasher = PasswordHasher()
ISSUER = "twiggy-genie"


def issue(user_id, secret):
    now = datetime.now(UTC)
    claims = {
        "iss": ISSUER, "sub": str(user_id), "iat": now,
        "exp": now + timedelta(hours=24), "jti": str(uuid4()),
    }
    return Token(token=jwt.encode(claims, secret, algorithm="HS256"))


def verify(token, secret):
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], issuer=ISSUER,
            options={"require": ["exp", "iat", "sub", "jti"]},
        )
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized() from None


def register(conn, profile: EvalProfile, secret):
    uid = uuid4()
    values = profile.model_dump(include={"diet", "city", "budget", "allergens"})
    values.update(id=uid, email=f"{uid}@eval.invalid", address="")
    if isinstance(profile, Signup):
        values.update(
            email=profile.email.casefold(), address=profile.address,
            password_hash=hasher.hash(profile.password.get_secret_value()),
        )
    lat, lng = CENTERS[profile.city]
    if isinstance(profile, Signup) and profile.lat is not None:
        lat, lng = profile.lat, profile.lng
    stmt = insert(users).values(**values, lat=lat, lng=lng).on_conflict_do_nothing()
    if conn.scalar(stmt.returning(users.c.id)) is None:
        raise Problem("EMAIL_TAKEN", "Email already registered")
    conn.execute(carts.insert().values(id=uuid4(), user_id=uid))
    return issue(uid, secret)


def login(conn, credentials: Credentials, secret):
    row = conn.execute(
        select(users.c.id, users.c.password_hash)
        .where(users.c.email == credentials.email.casefold())
    ).first()
    if not row or not row.password_hash:
        raise unauthorized()
    try:
        hasher.verify(row.password_hash, credentials.password.get_secret_value())
    except VerificationError:
        raise unauthorized() from None
    return issue(row.id, secret)
