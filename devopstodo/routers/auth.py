"""Login and session endpoints."""

from __future__ import annotations

import threading
import time
from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import services
from ..deps import get_current_user
from ..schemas import LoginIn
from ..security import create_access_token

router = APIRouter(prefix="/api/auth", tags=["auth"])

_FAILED_WINDOW_SECONDS = 300
_FAILED_MAX = 10
_MAX_TRACKED_KEYS = 10_000


class LoginRateLimiter:
    """In-memory per-app login rate limiter with bounded memory."""

    def __init__(
        self,
        window_seconds: int = _FAILED_WINDOW_SECONDS,
        max_attempts: int = _FAILED_MAX,
        max_keys: int = _MAX_TRACKED_KEYS,
    ):
        self.window_seconds = window_seconds
        self.max_attempts = max_attempts
        self.max_keys = max_keys
        self._attempts: Dict[str, List[float]] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, cutoff: float) -> None:
        stale = [
            key
            for key, stamps in self._attempts.items()
            if not stamps or stamps[-1] <= cutoff
        ]
        for key in stale:
            del self._attempts[key]
        if len(self._attempts) > self.max_keys:
            # Drop the oldest buckets first when under a key-rotation flood.
            overflow = len(self._attempts) - self.max_keys
            oldest = sorted(
                self._attempts.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for key, _ in oldest:
                self._attempts.pop(key, None)

    def check(self, key: str) -> None:
        cutoff = time.monotonic() - self.window_seconds
        with self._lock:
            stamps = self._attempts.get(key)
            if not stamps:
                return
            recent = [stamp for stamp in stamps if stamp > cutoff]
            if not recent:
                self._attempts.pop(key, None)
                return
            self._attempts[key] = recent
            if len(recent) >= self.max_attempts:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed sign-in attempts. Try again in a few minutes.",
                )

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            recent = [stamp for stamp in self._attempts.get(key, []) if stamp > cutoff]
            recent.append(now)
            self._attempts[key] = recent
            if len(self._attempts) > self.max_keys:
                self._prune_locked(cutoff)

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


def _client_ip(request: Request, settings) -> str:
    if getattr(settings, "trust_proxy_headers", False):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
    return request.client.host if request.client else "unknown"


def _attempt_key(request: Request, settings, username: str) -> str:
    host = _client_ip(request, settings)
    return f"{host}:{username.strip().lower()}"


@router.post("/login")
def login(payload: LoginIn, request: Request):
    settings = request.app.state.settings
    limiter: LoginRateLimiter = request.app.state.login_limiter
    key = _attempt_key(request, settings, payload.username)
    limiter.check(key)

    authenticated = services.authenticate_login(
        settings, payload.username, payload.password
    )
    if authenticated is None:
        limiter.record_failure(key)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    user, token_version = authenticated
    limiter.clear(key)
    token = create_access_token(settings, user, token_version=token_version)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.token_expire_minutes * 60,
        "user": user,
    }


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return user
