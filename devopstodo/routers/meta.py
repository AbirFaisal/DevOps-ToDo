"""Public metadata for the browser client."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..deps import get_current_user

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/meta/public")
def public_meta(request: Request):
    settings = request.app.state.settings
    return {
        "app_name": settings.app_name,
        "company_name": settings.company_name,
    }


@router.get("/meta")
def meta(request: Request, user: dict = Depends(get_current_user)):
    settings = request.app.state.settings
    return settings.public_config()
