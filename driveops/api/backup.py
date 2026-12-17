"""备份端点：导出、创建、下载、删除和导入数据库快照。

导入把原始文件字节作为请求体（application/octet-stream）传入，
而不是 multipart——这样运行时依赖保持为 fastapi、uvicorn 和
jinja2（见 AGENTS.md），浏览器端 JS 直接上传 File 对象即可。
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
from ..services import backup_manager
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])


@router.get("/managed")
def list_managed_backups(
    request: Request,
    _user: dict = Depends(require_user),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    cfg = request.app.state.config
    backups = backup_manager.list_backups(cfg)
    return ok({
        "items": backups[offset:offset + limit],
        "total": len(backups),
        "limit": limit,
        "offset": offset,
    })


@router.get("/managed/{backup_id}/download")
def download_managed_backup(
    backup_id: str,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_user),
) -> FileResponse:
    cfg = request.app.state.config
    path = backup_manager.get_backup_path(cfg, backup_id)
    audit.record(
        conn, actor=user, action="backup.download", entity_type="database",
        entity_id=backup_id, ip=request.client.host if request.client else "",
    )
    return FileResponse(
        path, media_type="application/octet-stream", filename=path.name
    )


@router.post("/managed")
def create_managed_backup(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    cfg = request.app.state.config
    try:
        item = backup_manager.create_backup(conn, cfg, kind="manual")
    except Exception as exc:  # noqa: BLE001
        raise ApiError(
            500, i18n.t("err.backup_create_failed", detail=str(exc) or exc.__class__.__name__)
        ) from None
    audit.record(
        conn, actor=user, action="backup.create", entity_type="database",
        entity_id=item["id"], after={"kind": item["kind"], "size_bytes": item["size_bytes"]},
        ip=request.client.host if request.client else "",
    )
    return ok(item)


@router.delete("/managed/{backup_id}")
def delete_managed_backup(
    backup_id: str,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.backup_delete_confirm_required"))
    cfg = request.app.state.config
    item = backup_manager.delete_backup(cfg, backup_id)
    audit.record(
        conn, actor=user, action="backup.delete", entity_type="database",
        entity_id=item["id"], before={"kind": item["kind"], "size_bytes": item["size_bytes"]},
        ip=request.client.host if request.client else "",
    )
    return ok(item)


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
    user: dict = Depends(require_write),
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
