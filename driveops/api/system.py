"""系统端点：health、version、更新检查与在线升级。"""

from __future__ import annotations

import platform
import sqlite3

from fastapi import APIRouter, Depends, Query, Request

from .. import i18n, migrations
from ..config import Config
from ..errors import ApiError
from ..services import upgrade as upgrade_service
from ..services import updates
from ..version import API_VERSION, APP_NAME, __version__
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/health")
def health(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """存活探针 + 数据库检查。公开访问，便于负载均衡器探测。"""
    try:
        applied = len(migrations.applied_versions(conn))
        declared = len(migrations.migration_files(migrations.DEFAULT_MIGRATIONS_DIR))
        db_status = "ok"
    except Exception:
        db_status = "error"
        applied = declared = -1
    status = "ok" if db_status == "ok" and applied == declared else "degraded"
    if status == "ok":
        # 只有新版本通过启动迁移与完整性检查、能响应健康探针后才解除升级写锁。
        upgrade_service.reconcile_after_startup(conn, request.app.state.config)
    return ok({
        "status": status,
        "database": db_status,
        "migrations": "up-to-date" if applied == declared else "pending",
        "version": __version__,
    })


@router.get("/version")
def version() -> dict:
    return ok({
        "app": APP_NAME,
        "version": __version__,
        "api": API_VERSION,
        "python": platform.python_version(),
    })


@router.get("/update-check")
def update_check(
    request: Request,
    _user: dict = Depends(require_user),
) -> dict:
    """查询更新源的最新版本（默认 GitHub Releases）。

    离线部署连不上更新源是预期场景：返回 502 并给出明确文案，
    绝不影响业务功能；不自动下载、不自动升级。
    """
    cfg: Config = request.app.state.config
    try:
        return ok(updates.check(cfg))
    except (OSError, ValueError) as exc:
        detail = str(exc) or exc.__class__.__name__
        raise ApiError(502, i18n.t("err.update_check_failed", detail=detail)) from None


@router.post("/upgrade")
def upgrade(
    request: Request,
    user: dict = Depends(require_write),
    confirm: bool = Query(default=False),
) -> dict:
    """创建在线升级任务（后台执行下载/校验/备份/替换/重启），立即返回任务状态。"""
    if not confirm:
        raise ApiError(400, i18n.t("err.upgrade_confirm_required"))
    cfg: Config = request.app.state.config
    ip = request.client.host if request.client else ""
    state = upgrade_service.start_upgrade(cfg, actor=user, ip=ip)
    return ok(state)


@router.get("/upgrade/{upgrade_id}")
def upgrade_status(
    upgrade_id: str,
    request: Request,
    _user: dict = Depends(require_user),
) -> dict:
    """查询升级任务进度；进程重启后由启动 reconcile 结算为成功/失败。"""
    cfg: Config = request.app.state.config
    state = upgrade_service.get_task(cfg, upgrade_id)
    if state is None:
        raise ApiError(404, i18n.t("err.upgrade_task_missing"))
    return ok(state)
