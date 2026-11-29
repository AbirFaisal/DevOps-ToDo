"""Login and session endpoints."""

from __future__ import annotations

import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import services
from ..deps import get_current_user
from ..schemas import LoginIn
from ..security import create_access_token

router = APIRouter(prefix="/api/auth", tags=["auth"])

_FAILED_WINDOW_SECONDS = 300
_FAILED_MAX = 10
_failed_attempts: dict = {}
_failed_lock = threading.Lock()


def _attempt_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.strip().lower()}"


def _check_rate_limit(key: str) -> None:
    cutoff = time.monotonic() - _FAILED_WINDOW_SECONDS
    with _failed_lock:
        recent = [stamp for stamp in _failed_attempts.get(key, []) if stamp > cutoff]
        _failed_attempts[key] = recent
        if len(recent) >= _FAILED_MAX:
            raise HTTPException(
                status_code=429,
                detail="Too many failed sign-in attempts. Try again in a few minutes.",
            )


def _record_failure(key: str) -> None:
    with _failed_lock:
        _failed_attempts.setdefault(key, []).append(time.monotonic())


def _clear_failures(key: str) -> None:
    with _failed_lock:
        _failed_attempts.pop(key, None)


@router.post("/login")
def login(payload: LoginIn, request: Request):
    settings = request.app.state.settings
    key = _attempt_key(request, payload.username)
    _check_rate_limit(key)

    user = services.authenticate_user(settings, payload.username, payload.password)
    if user is None:
        _record_failure(key)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    _clear_failures(key)
    token = create_access_token(settings, user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.token_expire_minutes * 60,
        "user": user,
    }


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return user
