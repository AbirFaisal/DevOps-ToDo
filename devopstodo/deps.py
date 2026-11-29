"""FastAPI authentication dependencies."""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, Request

from . import services
from .security import decode_access_token


def bearer_token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization")
    if header:
        scheme, _, value = header.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    api_key = request.headers.get("x-api-key")
    if api_key and api_key.strip():
        return api_key.strip()
    return None


def get_current_user(request: Request) -> dict:
    settings = request.app.state.settings
    token = bearer_token(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = services.resolve_request_token(settings, token)
    if user is None:
        payload = decode_access_token(settings, token)
        if payload is not None:
            try:
                user_id = int(payload.get("sub", ""))
            except (TypeError, ValueError):
                user_id = 0
            row = services.get_user_by_id(settings, user_id) if user_id else None
            if (
                row is not None
                and row["is_active"]
                and payload.get("tv") == row["token_version"]
            ):
                user = services.public_user(settings, row)

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
