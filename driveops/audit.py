"""审计日志写入。

每个写操作都会记录执行者、动作与操作前/后的快照。
敏感信息（密码、哈希、令牌）在入库前先脱敏。
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .timeutil import utc_now_iso

REDACT_KEYS = {
    "password",
    "new_password",
    "current_password",
    "password_hash",
    "token_hash",
    "secret_key",
    "csrf_token",
    "session_id",
}


def _redact(snapshot: dict[str, Any] | None) -> str | None:
    if snapshot is None:
        return None
    cleaned = {k: ("***" if k in REDACT_KEYS else v) for k, v in snapshot.items()}
    return json.dumps(cleaned, ensure_ascii=False, sort_keys=True, default=str)


def record(
    conn: sqlite3.Connection,
    *,
    actor: dict | None,
    action: str,
    entity_type: str = "",
    entity_id: object = "",
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip: str = "",
) -> None:
    conn.execute(
        "INSERT INTO audit_log(created_at, user_id, username, action, entity_type, entity_id, before_json, after_json, ip)"
        " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            utc_now_iso(),
            actor.get("id") if actor else None,
            (actor.get("username") if actor else "") or "system",
            action,
            entity_type,
            str(entity_id),
            _redact(before),
            _redact(after),
            ip,
        ),
    )
