"""Password hashing, JWT issuance and the authenticated-user dependency.

Implements the OAuth2 *password* flow: a client exchanges ``username`` +
``password`` at ``POST /auth/login`` for a signed JWT bearer token, which then
accompanies protected requests in the ``Authorization`` header.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordBearer

from .config import Settings, get_settings
from .platform.db import User, get_user_by_id

# Must point at the token endpoint so Swagger's "Authorize" works.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

# bcrypt only uses the first 72 bytes of a password; reject longer input instead
# of silently truncating it. Mirrored by the register schema.
MAX_PASSWORD_BYTES = 72

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="无效或过期的凭证",
    headers={"WWW-Authenticate": "Bearer"},
)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed_password.encode("utf-8"))
    except ValueError:
        # Malformed stored hash; treat as a failed check rather than a 500.
        return False


def create_access_token(user: User, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "iat": int(now.timestamp()),
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


async def get_current_user(token: str = Depends(oauth2_scheme)) -> User:
    """Validate the bearer token and load the (active) user it refers to."""
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _CREDENTIALS_EXCEPTION from exc

    try:
        user = await run_in_threadpool(get_user_by_id, settings, user_id)
    except Exception as exc:  # noqa: BLE001 - PostgreSQL unavailable
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="认证服务暂不可用",
        ) from exc

    if user is None or not user.is_active:
        raise _CREDENTIALS_EXCEPTION
    return user


__all__ = [
    "MAX_PASSWORD_BYTES",
    "create_access_token",
    "get_current_user",
    "hash_password",
    "oauth2_scheme",
    "verify_password",
]
