"""运行时设置端点：查看与修改时区、提醒窗口和备份计划。

写操作需要可写凭据并写审计；请求体 extra="forbid"。
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ..services import settings
from .deps import get_db, require_user, require_write
from .response import ok

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # None（显式 null）表示恢复默认（清除数据库覆盖值）。
    timezone: str | None = None
    card_expiry_warn_days: int | None = None
    backup_schedule_enabled: bool | None = None
    backup_interval_hours: int | None = None
    backup_schedule_mode: str | None = None
    backup_daily_time: str | None = None
    backup_cleanup_enabled: bool | None = None
    backup_cleanup_interval_days: int | None = None
    backup_retention_days: int | None = None


@router.get("")
def get_settings(
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    _user: dict = Depends(require_user),
) -> dict:
    cfg = request.app.state.config
    return ok(settings.current(conn, cfg))


@router.put("")
def put_settings(
    payload: SettingsIn,
    request: Request,
    conn: sqlite3.Connection = Depends(get_db),
    user: dict = Depends(require_write),
) -> dict:
    cfg = request.app.state.config
    # 只把调用方显式提供的键交给服务层，未提供的键保持不变。
    data = payload.model_dump()
    fields = {key: data[key] for key in payload.model_fields_set}
    return ok(settings.update(conn, cfg, fields=fields,
                              actor=user, ip=request.client.host if request.client else ""))
