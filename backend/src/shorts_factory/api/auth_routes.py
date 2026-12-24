"""Authentication endpoints: register, login, logout, current user."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..auth.service import (
    AuthError,
    AuthService,
    InvalidCredentialsError,
    UsernameExistsError,
)
from ..db.database import Database
from ..models import User
from .auth_deps import CurrentUser, extract_token

router = APIRouter(prefix="/auth", tags=["auth"])

_db: Database | None = None


def init_auth_routes(db: Database) -> None:
    global _db
    _db = db


def _service() -> AuthService:
    if _db is None:
        raise RuntimeError("auth routes not initialized")
    return AuthService(_db)


class UserResponse(BaseModel):
    id: str
    username: str
    display_name: str
    is_admin: bool


class AuthTokenResponse(BaseModel):
    token: str
    user: UserResponse


class AuthStatusResponse(BaseModel):
    has_users: bool


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=4, max_length=200)
    display_name: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=200)


def _to_user_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        is_admin=user.is_admin,
    )


@router.get("/status", response_model=AuthStatusResponse)
def auth_status() -> AuthStatusResponse:
    """Return whether at least one user account exists yet."""
    return AuthStatusResponse(has_users=_service().user_count() > 0)


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(body: RegisterRequest) -> AuthTokenResponse:
    svc = _service()
    try:
        user, token = svc.register(
            body.username, body.password, display_name=body.display_name
        )
    except UsernameExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return AuthTokenResponse(token=token, user=_to_user_response(user))


@router.post("/login", response_model=AuthTokenResponse)
def login(body: LoginRequest) -> AuthTokenResponse:
    svc = _service()
    try:
        user, token = svc.login(body.username, body.password)
    except InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return AuthTokenResponse(token=token, user=_to_user_response(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request) -> None:
    token = extract_token(request)
    if token:
        _service().logout(token)


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser) -> UserResponse:
    return _to_user_response(user)
