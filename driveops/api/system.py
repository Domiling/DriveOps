"""系统端点：health、version、更新检查；升级执行端点仍为占位（M3）。"""

from __future__ import annotations

import platform
import sqlite3

from fastapi import APIRouter, Depends, Request

from .. import i18n, migrations
from ..config import Config
from ..errors import ApiError
from ..services import updates
from ..version import API_VERSION, APP_NAME, __version__
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """存活探针 + 数据库检查。公开访问，便于负载均衡器探测。"""
    try:
        applied = len(migrations.applied_versions(conn))
        declared = len(migrations.migration_files(migrations.DEFAULT_MIGRATIONS_DIR))
        db_status = "ok"
    except Exception:
        db_status = "error"
        applied = declared = -1
    return ok({
        "status": "ok" if db_status == "ok" and applied == declared else "degraded",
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
def upgrade(_user: dict = Depends(require_user)) -> dict:
    raise ApiError(501, i18n.t("err.upgrade_unavailable"))


@router.get("/upgrade/{upgrade_id}")
def upgrade_status(upgrade_id: str, _user: dict = Depends(require_user)) -> dict:
    raise ApiError(501, i18n.t("err.upgrade_unavailable"))
