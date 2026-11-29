"""User administration endpoints (admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from .. import services
from ..deps import require_admin
from ..schemas import UserCreate, UserUpdate

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("")
def list_users(request: Request, admin: dict = Depends(require_admin)):
    return services.list_users(request.app.state.settings)


@router.post("", status_code=201)
def create_user(
    payload: UserCreate,
    request: Request,
    admin: dict = Depends(require_admin),
):
    return services.create_user(
        request.app.state.settings,
        username=payload.username,
        password=payload.password,
        display_name=payload.display_name,
        role=payload.role,
    )


@router.patch("/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    admin: dict = Depends(require_admin),
):
    data = payload.model_dump(exclude_unset=True)
    return services.update_user(
        request.app.state.settings, admin, user_id, **data
    )


@router.delete("/{user_id}", status_code=204)
def delete_user(
    user_id: int,
    request: Request,
    admin: dict = Depends(require_admin),
):
    services.delete_user(request.app.state.settings, admin, user_id)
    return Response(status_code=204)
