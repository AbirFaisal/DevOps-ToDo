"""Per-user API token endpoints used by agents/MCP clients."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response

from .. import services
from ..deps import get_current_user
from ..schemas import TokenCreate

router = APIRouter(prefix="/api/tokens", tags=["tokens"])


@router.get("")
def list_tokens(
    request: Request,
    user_id: Optional[int] = Query(default=None),
    user: dict = Depends(get_current_user),
):
    return services.list_api_tokens(request.app.state.settings, user, user_id)


@router.post("", status_code=201)
def create_token(
    payload: TokenCreate,
    request: Request,
    user: dict = Depends(get_current_user),
):
    return services.create_api_token(
        request.app.state.settings, user, payload.name, payload.user_id
    )


@router.delete("/{token_id}", status_code=204)
def revoke_token(
    token_id: int,
    request: Request,
    user: dict = Depends(get_current_user),
):
    services.revoke_api_token(request.app.state.settings, user, token_id)
    return Response(status_code=204)
