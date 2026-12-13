"""运行时设置（存于 app_settings 键值表）。

设置页修改的值保存在数据库中，优先级高于 config.toml；重启后由启动
流程重新应用（apply_persisted）。约定：

- 非法或缺省的持久化值一律回落默认——设置项不是业务数据，
  绝不让坏值挡住业务。
- 每次修改都写审计（before/after 快照）。
"""

from __future__ import annotations

import logging
import sqlite3
from zoneinfo import ZoneInfoNotFoundError

from .. import audit, db, i18n
from ..config import Config, resolve_timezone
from ..errors import ApiError
from . import dashboard

logger = logging.getLogger("driveops")

TIMEZONE_KEY = "app_timezone"
# 临期卡提醒窗口沿用既有键名（工作台已在读取，README 已文档化）。
WARN_DAYS_KEY = "card_expiry_warn_days"
WARN_DAYS_MAX = 3650


def get_timezone(conn: sqlite3.Connection) -> str | None:
    """持久化的时区覆盖值；未设置或为空白时返回 None。"""
    raw = db.get_setting(conn, TIMEZONE_KEY)
    if raw is None or not raw.strip():
        return None
    return raw.strip()


def apply_persisted(conn: sqlite3.Connection, cfg: Config) -> None:
    """启动时把持久化的时区覆盖应用到配置对象；非法值忽略并告警。"""
    name = get_timezone(conn)
    if name is None:
        return
    try:
        cfg.apply_runtime_timezone(name)
        logger.info("runtime timezone override applied: %s", name)
    except (ValueError, ZoneInfoNotFoundError):
        logger.warning("ignoring invalid persisted timezone: %r", name)


def _validate_timezone(name: str) -> None:
    try:
        resolve_timezone(name)
    except ZoneInfoNotFoundError:
        raise ApiError(400, i18n.t("err.invalid_timezone", value=name)) from None


def current(conn: sqlite3.Connection, cfg: Config) -> dict:
    """当前设置全貌：配置文件值、数据库覆盖值与实际生效值。"""
    override = get_timezone(conn)
    effective = override if override is not None else cfg.timezone
    return {
        "configured": cfg.timezone,
        "override": override,
        "effective": effective,
        "zone": cfg.zone_name,
        "now": cfg.now_local().strftime("%Y-%m-%d %H:%M:%S"),
        "card_expiry_warn_days": dashboard.card_warn_days(conn),
    }


def update(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    fields: dict,
    actor: dict | None,
    ip: str = "",
) -> dict:
    """应用设置修改。fields 只包含调用方显式提供的键（None = 恢复默认）。"""
    before = current(conn, cfg)

    if "timezone" in fields:
        value = fields["timezone"]
        if value is None or not value.strip():
            db.delete_setting(conn, TIMEZONE_KEY)
            cfg.apply_runtime_timezone(None)
        else:
            name = value.strip()
            _validate_timezone(name)
            db.set_setting(conn, TIMEZONE_KEY, name)
            cfg.apply_runtime_timezone(name)

    if "card_expiry_warn_days" in fields:
        value = fields["card_expiry_warn_days"]
        if value is None:
            db.delete_setting(conn, WARN_DAYS_KEY)
        elif isinstance(value, int) and 0 <= value <= WARN_DAYS_MAX:
            db.set_setting(conn, WARN_DAYS_KEY, str(value))
        else:
            raise ApiError(400, i18n.t("err.warn_days_range"))

    with db.tx(conn):
        after = current(conn, cfg)
        audit.record(
            conn, actor=actor, action="settings.update",
            entity_type="settings", entity_id="app",
            before=before, after=after, ip=ip,
        )
    return after
