"""Backup endpoints: export a snapshot file, import a validated snapshot.

Import takes the raw file bytes as the request body (application/octet-stream)
instead of multipart - that keeps the runtime dependency set at fastapi,
uvicorn and jinja2 (AGENTS.md), and the browser JS posts the File directly.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .. import audit, i18n
from ..errors import ApiError
from ..services import backup as backup_service
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@router.get("/export")
def export_backup(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> FileResponse:
    fd, path = tempfile.mkstemp(prefix="driveops-export-", suffix=".db")
    os.close(fd)
    try:
        backup_service.export_snapshot(conn, path)
    except BaseException:
        _unlink(path)
        raise
    audit.record(conn, actor=user, action="backup.export", entity_type="database", entity_id="export",
                 ip=request.client.host if request.client else "")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"driveops-backup-{stamp}.db"
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=filename,
        background=BackgroundTask(_unlink, path),
    )


@router.post("/import")
async def import_backup(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
    confirm: bool = Query(default=False),
) -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    payload = await request.body()
    result = backup_service.import_database(
        conn, payload, actor=user,
        ip=request.client.host if request.client else "",
    )
    return ok(result)
