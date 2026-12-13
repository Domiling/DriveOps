"""Audit log queries (read-only surface).

Writes happen exclusively through audit.record(); this module only exposes
filterable listings for the audit page and the API. Snapshots stored as JSON
strings are parsed before presentation.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta

from .. import db, i18n
from ..errors import ApiError
from ..timeutil import parse_date_str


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
