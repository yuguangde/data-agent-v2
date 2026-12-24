"""Authentication endpoints: register, login (OAuth2 password flow), current user."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, ConfigDict, Field, field_serializer
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..platform.db import User, create_user, get_user_by_username
from ..platform.ids import next_id
from ..security import (
    MAX_PASSWORD_BYTES,
    create_access_token,
    get_current_user,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=MAX_PASSWORD_BYTES)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    is_active: bool = True
    created_at: datetime | None = None

    @field_serializer("id")
    def _serialize_id(self, value: int) -> str:
        return str(value)


def _auth_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="认证服务暂不可用"
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest) -> UserOut:
    settings = get_settings()
    try:
        existing = await run_in_threadpool(get_user_by_username, settings, body.username)
        if existing is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已被占用")
        user = await run_in_threadpool(
            create_user,
            settings,
            user_id=next_id(),
            username=body.username,
            hashed_password=hash_password(body.password),
        )
    except HTTPException:
        raise
    except IntegrityError as exc:  # unique constraint race
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="用户名已被占用"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - PostgreSQL unavailable
        raise _auth_unavailable(exc) from exc
    return UserOut.model_validate(user)


@router.post("/login", response_model=TokenResponse)
async def login(form: OAuth2PasswordRequestForm = Depends()) -> TokenResponse:
    settings = get_settings()
    try:
        user = await run_in_threadpool(get_user_by_username, settings, form.username)
    except Exception as exc:  # noqa: BLE001 - PostgreSQL unavailable
        raise _auth_unavailable(exc) from exc

    if user is None or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="账号已被停用")

    return TokenResponse(access_token=create_access_token(user, settings))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


__all__ = ["router"]
