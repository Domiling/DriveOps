"""System endpoints: health, version; upgrade endpoints designed but stubbed (M1)."""

from __future__ import annotations

import platform
import sqlite3

from fastapi import APIRouter, Depends

from .. import i18n, migrations
from ..errors import ApiError
from ..version import API_VERSION, APP_NAME, __version__
from .deps import get_db, require_user
from .response import ok

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Liveness + database check. Public so load balancers can probe it."""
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
def update_check() -> dict:
    """Designed but not implemented in M1 - see README "升级" architecture section."""
    raise ApiError(501, i18n.t("err.upgrade_unavailable"))


@router.post("/upgrade")
def upgrade(_user: dict = Depends(require_user)) -> dict:
    raise ApiError(501, i18n.t("err.upgrade_unavailable"))


@router.get("/upgrade/{upgrade_id}")
def upgrade_status(upgrade_id: str, _user: dict = Depends(require_user)) -> dict:
    raise ApiError(501, i18n.t("err.upgrade_unavailable"))
