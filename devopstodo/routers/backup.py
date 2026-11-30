"""Admin-only JSON backup and restore endpoints."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response

from .. import backup, s3_backup
from ..deps import require_admin
from ..errors import InvalidError

router = APIRouter(prefix="/api/admin", tags=["backup"])


@router.get("/backup")
def download_backup(request: Request, admin: dict = Depends(require_admin)):
    settings = request.app.state.settings
    payload = backup.export_backup(settings)
    stamp = payload["exported_at"].replace(":", "").replace("-", "")
    body = backup.serialize_backup(payload)
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="devopstodo-backup-{stamp}.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/restore")
async def restore(request: Request, admin: dict = Depends(require_admin)):
    settings = request.app.state.settings
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > backup.MAX_BACKUP_BYTES:
        raise InvalidError(
            f"Backup is too large (limit {backup.MAX_BACKUP_BYTES // (1024 * 1024)} MB)"
        )
    body = await request.body()
    if not body:
        raise InvalidError("Invalid backup: the request body is empty")
    if len(body) > backup.MAX_BACKUP_BYTES:
        raise InvalidError(
            f"Backup is too large (limit {backup.MAX_BACKUP_BYTES // (1024 * 1024)} MB)"
        )
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidError(f"Invalid backup: not valid JSON ({exc})") from exc
    return backup.restore_backup(settings, payload)


@router.get("/backup/s3")
def s3_status(request: Request, admin: dict = Depends(require_admin)):
    return s3_backup.status_payload(
        request.app.state.settings, request.app.state.s3_backup
    )


@router.post("/backup/s3/run")
async def s3_run(request: Request, admin: dict = Depends(require_admin)):
    runner = request.app.state.s3_backup
    if runner is None:
        raise InvalidError("S3 backups are disabled")
    return await runner.run_manual()
