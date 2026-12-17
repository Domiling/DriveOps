"""审计日志查询（只读接口）。

写入只通过 audit.record() 进行；本模块仅为审计页面和 API 提供可筛选的
列表查询。以 JSON 字符串存储的快照在展示前先解析。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

from .. import db, i18n
from ..errors import ApiError
from ..timeutil import parse_date_str

# 审计动作代码 -> i18n 标签键（界面展示中文，API 与数据库仍保留稳定代码）。
ACTION_LABEL_KEYS: dict[str, str] = {
    "auth.setup": "audit.action.auth_setup",
    "auth.login": "audit.action.auth_login",
    "auth.login_failed": "audit.action.auth_login_failed",
    "auth.logout_others": "audit.action.auth_logout_others",
    "auth.password_change": "audit.action.auth_password_change",
    "auth.username_change": "audit.action.auth_username_change",
    "auth.display_name_change": "audit.action.auth_display_name_change",
    "platform.create": "audit.action.platform_create",
    "platform.update": "audit.action.platform_update",
    "platform.delete": "audit.action.platform_delete",
    "shift.create": "audit.action.shift_create",
    "shift.update": "audit.action.shift_update",
    "shift.delete": "audit.action.shift_delete",
    "order.create": "audit.action.order_create",
    "order.update": "audit.action.order_update",
    "order.settle": "audit.action.order_settle",
    "order.delete": "audit.action.order_delete",
    "expense.create": "audit.action.expense_create",
    "expense.update": "audit.action.expense_update",
    "expense.delete": "audit.action.expense_delete",
    "expense_category.create": "audit.action.expense_category_create",
    "expense_category.update": "audit.action.expense_category_update",
    "expense_category.delete": "audit.action.expense_category_delete",
    "card.create": "audit.action.card_create",
    "card.update": "audit.action.card_update",
    "card.delete": "audit.action.card_delete",
    "card_type.create": "audit.action.card_type_create",
    "card_type.update": "audit.action.card_type_update",
    "card_type.delete": "audit.action.card_type_delete",
    "discount_tier.create": "audit.action.discount_tier_create",
    "discount_tier.update": "audit.action.discount_tier_update",
    "discount_tier.delete": "audit.action.discount_tier_delete",
    "trash.restore": "audit.action.trash_restore",
    "trash.purge": "audit.action.trash_purge",
    "settings.update": "audit.action.settings_update",
    "token.create": "audit.action.token_create",
    "token.revoke": "audit.action.token_revoke",
    "token.delete": "audit.action.token_delete",
    "backup.export": "audit.action.backup_export",
    "backup.import": "audit.action.backup_import",
    "backup.download": "audit.action.backup_download",
    "backup.create": "audit.action.backup_create",
    "backup.scheduled": "audit.action.backup_scheduled",
    "backup.delete": "audit.action.backup_delete",
    "backup.cleanup": "audit.action.backup_cleanup",
    "system.upgrade": "audit.action.system_upgrade",
}

# 审计页面筛选下拉的模块前缀分组（顺序即展示顺序）。
ACTION_GROUPS: tuple[tuple[str, str], ...] = (
    ("order.", "audit.action_group.order"),
    ("shift.", "audit.action_group.shift"),
    ("platform.", "audit.action_group.platform"),
    ("expense.", "audit.action_group.expense"),
    ("expense_category.", "audit.action_group.expense_category"),
    ("card.", "audit.action_group.card"),
    ("card_type.", "audit.action_group.card_type"),
    ("discount_tier.", "audit.action_group.discount_tier"),
    ("trash.", "audit.action_group.trash"),
    ("settings.", "audit.action_group.settings"),
    ("token.", "audit.action_group.token"),
    ("backup.", "audit.action_group.backup"),
    ("system.", "audit.action_group.system"),
    ("auth.", "audit.action_group.auth"),
)


def action_label(code: str | None) -> str:
    """把审计动作代码翻译为界面展示的中文标签；未知代码原样返回。"""
    if not code:
        return ""
    key = ACTION_LABEL_KEYS.get(code)
    return i18n.t(key) if key else code


def action_filter_options() -> list[tuple[str, str]]:
    """审计页面「操作」筛选下拉的 (前缀值, 中文标签) 列表。"""
    return [("", i18n.t("audit.action_all"))] + [
        (prefix, i18n.t(key)) for prefix, key in ACTION_GROUPS
    ]


def action_group(action: str | None) -> str:
    """把具体动作或前缀归到所属筛选项值；无匹配返回空（全部）。"""
    if not action:
        return ""
    for prefix, _ in ACTION_GROUPS:
        if action.startswith(prefix):
            return prefix
    return ""


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_snapshot(raw: str | None) -> dict | list | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def list_events(
    conn: sqlite3.Connection,
    *,
    action: str | None = None,
    username: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["1=1"]
    params: list = []
    if action:
        where.append("a.action LIKE ? ESCAPE '\\'")
        params.append(escape_like(action) + "%")
    if username:
        where.append("a.username LIKE ? ESCAPE '\\'")
        params.append("%" + escape_like(username) + "%")
    if date_from:
        parse_date_str(date_from, field="日期从")
        where.append("a.created_at >= ?")
        params.append(date_from)
    if date_to:
        day = parse_date_str(date_to, field="日期至")
        exclusive_to = (day + timedelta(days=1)).isoformat()
        where.append("a.created_at < ?")
        params.append(exclusive_to)
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM audit_log a WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"""
        SELECT a.id, a.created_at, a.user_id, a.username, a.action,
               a.entity_type, a.entity_id, a.before_json, a.after_json, a.ip
        FROM audit_log a WHERE {where_sql}
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    )
    items = []
    for row in db.rows(cursor):
        row["before"] = _parse_snapshot(row.pop("before_json"))
        row["after"] = _parse_snapshot(row.pop("after_json"))
        items.append(row)
    return {"items": items, "total": total, "limit": limit, "offset": offset}
