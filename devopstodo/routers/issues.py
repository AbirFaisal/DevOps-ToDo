"""Issue endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response

from .. import services
from ..deps import get_current_user
from ..schemas import IssueCreate, IssueUpdate

router = APIRouter(prefix="/api", tags=["issues"])


@router.get("/projects/{project_id}/issues")
def list_issues(
    project_id: int,
    request: Request,
    status: Optional[str] = Query(default=None, max_length=40),
    severity: Optional[str] = Query(default=None, max_length=40),
    q: Optional[str] = Query(default=None, max_length=200),
    limit: Optional[int] = Query(default=None, ge=1, le=2000),
    user: dict = Depends(get_current_user),
):
    return services.list_issues(
        request.app.state.settings,
        project_id,
        status=status,
        severity=severity,
        query=q,
        limit=limit,
    )


@router.post("/projects/{project_id}/issues", status_code=201)
def create_issue(
    project_id: int,
    payload: IssueCreate,
    request: Request,
    user: dict = Depends(get_current_user),
):
    return services.create_issue(
        request.app.state.settings,
        user["id"],
        project_id,
        finding=payload.finding,
        severity=payload.severity,
        status=payload.status,
        repro=payload.repro,
        details=payload.details,
    )


@router.get("/issues/{issue_ref}")
def get_issue(
    issue_ref: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    return services.get_issue(request.app.state.settings, issue_ref)


@router.patch("/issues/{issue_ref}")
def update_issue(
    issue_ref: str,
    payload: IssueUpdate,
    request: Request,
    user: dict = Depends(get_current_user),
):
    data = payload.model_dump(exclude_unset=True)
    return services.update_issue(
        request.app.state.settings, user["id"], issue_ref, **data
    )


@router.delete("/issues/{issue_ref}", status_code=204)
def delete_issue(
    issue_ref: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    services.delete_issue(request.app.state.settings, issue_ref)
    return Response(status_code=204)
