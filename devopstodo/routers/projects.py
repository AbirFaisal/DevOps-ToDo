"""Project endpoints. Reads are open to users; writes are admin-only."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from .. import services
from ..deps import get_current_user, require_admin
from ..schemas import ProjectCreate, ProjectUpdate

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("")
def list_projects(request: Request, user: dict = Depends(get_current_user)):
    return services.list_projects(request.app.state.settings)


@router.get("/{project_id}")
def get_project(project_id: int, request: Request, user: dict = Depends(get_current_user)):
    return services.get_project(request.app.state.settings, project_id)


@router.post("", status_code=201)
def create_project(
    payload: ProjectCreate,
    request: Request,
    admin: dict = Depends(require_admin),
):
    return services.create_project(
        request.app.state.settings,
        name=payload.name,
        key=payload.key,
        description=payload.description,
    )


@router.patch("/{project_id}")
def update_project(
    project_id: int,
    payload: ProjectUpdate,
    request: Request,
    admin: dict = Depends(require_admin),
):
    data = payload.model_dump(exclude_unset=True)
    return services.update_project(request.app.state.settings, project_id, **data)


@router.delete("/{project_id}", status_code=204)
def delete_project(
    project_id: int,
    request: Request,
    admin: dict = Depends(require_admin),
):
    services.delete_project(request.app.state.settings, project_id)
    return Response(status_code=204)
