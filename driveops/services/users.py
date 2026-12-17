"""用户账号、初始化设置、会话与密码管理。"""

from __future__ import annotations

import re
import sqlite3
from datetime import timedelta

from .. import audit, db, i18n, security
from ..config import Config
from ..errors import ApiError
from ..timeutil import utc_now_iso

USERNAME_RE = re.compile(r"^[\w.\-@]{2,64}$", re.UNICODE)
USERNAME_MAX_DISPLAY = 64


def admin_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM users WHERE deleted_at IS NULL").fetchone()["n"]


def public_user(row: dict) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "is_admin": bool(row["is_admin"]),
        "created_at": row["created_at"],
    }


def find_by_username(conn: sqlite3.Connection, username: str) -> dict | None:
    return db.one(
        conn.execute("SELECT * FROM users WHERE username = ? AND deleted_at IS NULL", (username,))
    )


def get_user(conn: sqlite3.Connection, user_id: int) -> dict | None:
    return db.one(
        conn.execute("SELECT * FROM users WHERE id = ? AND deleted_at IS NULL", (user_id,))
    )


def validate_username(username: object) -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username.strip()):
        raise ApiError(400, i18n.t("err.username_format"))
    return username.strip()


def create_admin(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    username: str,
    password: str,
    display_name: str = "",
    ip: str = "",
) -> dict:
    """创建初始管理员；仅在任何管理员都不存在时可用。"""
    username = validate_username(username)
    security.validate_password_strength(password)
    display_name = (display_name or "").strip()[:USERNAME_MAX_DISPLAY]

    if admin_count(conn) > 0:
        raise ApiError(409, i18n.t("err.setup_done"))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            conn.execute(
                "INSERT INTO users(username, display_name, password_hash, is_admin, created_at, updated_at)"
                " VALUES(?, ?, ?, 1, ?, ?)",
                (username, display_name, security.hash_password(password), now, now),
            )
    except sqlite3.IntegrityError:
        raise ApiError(409, i18n.t("err.username_taken")) from None

    user = find_by_username(conn, username)
    assert user is not None
    audit.record(conn, actor=None, action="auth.setup", entity_type="user", entity_id=user["id"],
                 after=public_user(user), ip=ip)
    return user


def authenticate(conn: sqlite3.Connection, username: object, password: object) -> dict | None:
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    user = find_by_username(conn, username.strip())
    if user and security.verify_password(password, user["password_hash"]):
        return user
    return None


def create_session(conn: sqlite3.Connection, cfg: Config, user_id: int, ip: str = "", user_agent: str = "") -> str:
    """创建持久会话；返回原始 Cookie 值。"""
    sid = security.new_session_id()
    now = utc_now_iso()
    expires = (datetime_from_iso(now) + timedelta(hours=cfg.session_lifetime_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.tx(conn):
        # 顺带清理已过期的会话（不依赖任何定时任务）
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO sessions(id_hash, user_id, created_at, expires_at, ip, user_agent) VALUES(?, ?, ?, ?, ?, ?)",
            (security.hash_token(sid), user_id, now, expires, ip[:64], (user_agent or "")[:255]),
        )
    return sid


def datetime_from_iso(value: str):
    from datetime import datetime, timezone
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def get_user_by_session(conn: sqlite3.Connection, sid: str) -> dict | None:
    row = db.one(
        conn.execute(
            "SELECT u.*, s.id_hash AS _session_hash, s.expires_at AS _expires"
            " FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.id_hash = ? AND u.deleted_at IS NULL",
            (security.hash_token(sid),),
        )
    )
    if row is None:
        return None
    if row["_expires"] < utc_now_iso():
        delete_session(conn, sid)
        return None
    return row


def delete_session(conn: sqlite3.Connection, sid: str) -> None:
    conn.execute("DELETE FROM sessions WHERE id_hash = ?", (security.hash_token(sid),))


def delete_other_sessions(conn: sqlite3.Connection, user_id: int, keep_sid: str | None) -> None:
    keep_hash = security.hash_token(keep_sid) if keep_sid else None
    if keep_hash:
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND id_hash != ?", (user_id, keep_hash))
    else:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def list_sessions(conn: sqlite3.Connection, user_id: int, current_sid: str | None = None) -> list[dict]:
    """用户的活跃（未过期）会话，从新到旧；调用方自己的会话会被标记，
    供界面标注为"当前"。"""
    current_hash = security.hash_token(current_sid) if current_sid else None
    now = utc_now_iso()
    rows = db.rows(
        conn.execute(
            "SELECT id_hash, created_at, expires_at, ip, user_agent FROM sessions"
            " WHERE user_id = ? AND expires_at >= ? ORDER BY created_at DESC, id_hash",
            (user_id, now),
        )
    )
    return [
        {
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "ip": r["ip"],
            "user_agent": r["user_agent"],
            "current": r["id_hash"] == current_hash,
        }
        for r in rows
    ]


def revoke_other_sessions(conn: sqlite3.Connection, *, user: dict, keep_sid: str | None, ip: str = "") -> int:
    """登出该用户的所有其他会话；返回关闭的会话数。"""
    keep_hash = security.hash_token(keep_sid) if keep_sid else None
    if keep_hash:
        closed = conn.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE user_id = ? AND id_hash != ?",
            (user["id"], keep_hash),
        ).fetchone()["n"]
    else:
        closed = conn.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE user_id = ?", (user["id"],)
        ).fetchone()["n"]
    with db.tx(conn):
        delete_other_sessions(conn, user["id"], keep_sid)

    audit.record(
        conn, actor=user, action="auth.logout_others", entity_type="user", entity_id=user["id"],
        after={"closed_sessions": closed}, ip=ip,
    )
    return closed


def change_username(
    conn: sqlite3.Connection,
    *,
    user: dict,
    new_username: object,
    ip: str = "",
) -> dict:
    """修改当前用户的登录用户名；校验格式与唯一性并写入审计。"""
    username = validate_username(new_username)
    if username == user["username"]:
        return get_user(conn, user["id"]) or user
    existing = find_by_username(conn, username)
    if existing is not None and existing["id"] != user["id"]:
        raise ApiError(409, i18n.t("err.username_taken"))
    try:
        with db.tx(conn):
            conn.execute(
                "UPDATE users SET username = ?, updated_at = ? WHERE id = ?",
                (username, utc_now_iso(), user["id"]),
            )
    except sqlite3.IntegrityError:
        raise ApiError(409, i18n.t("err.username_taken")) from None
    updated = get_user(conn, user["id"])
    assert updated is not None
    audit.record(
        conn,
        actor=updated,
        action="auth.username_change",
        entity_type="user",
        entity_id=user["id"],
        before={"username": user["username"]},
        after={"username": username},
        ip=ip,
    )
    return updated


def change_display_name(
    conn: sqlite3.Connection,
    *,
    user: dict,
    new_display_name: object,
    ip: str = "",
) -> dict:
    """修改当前用户的显示名称；允许留空并写入审计。"""
    if not isinstance(new_display_name, str):
        raise ApiError(400, i18n.t("err.display_name_too_long"))
    display_name = new_display_name.strip()
    if len(display_name) > USERNAME_MAX_DISPLAY:
        raise ApiError(400, i18n.t("err.display_name_too_long"))
    if display_name == (user.get("display_name") or ""):
        return get_user(conn, user["id"]) or user
    with db.tx(conn):
        conn.execute(
            "UPDATE users SET display_name = ?, updated_at = ? WHERE id = ?",
            (display_name, utc_now_iso(), user["id"]),
        )
    updated = get_user(conn, user["id"])
    assert updated is not None
    audit.record(
        conn,
        actor=updated,
        action="auth.display_name_change",
        entity_type="user",
        entity_id=user["id"],
        before={"display_name": user.get("display_name") or ""},
        after={"display_name": display_name},
        ip=ip,
    )
    return updated


def change_password(
    conn: sqlite3.Connection,
    *,
    user: dict,
    current_password: object,
    new_password: object,
    keep_session_sid: str | None,
    ip: str = "",
) -> None:
    if not isinstance(current_password, str) or not security.verify_password(current_password, user["password_hash"]):
        raise ApiError(400, i18n.t("err.password_wrong"))
    security.validate_password_strength(new_password)

    with db.tx(conn):
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (security.hash_password(new_password), utc_now_iso(), user["id"]),
        )
        # 除当前会话外，强制在所有位置重新登录
        delete_other_sessions(conn, user["id"], keep_session_sid)

    audit.record(
        conn,
        actor=user,
        action="auth.password_change",
        entity_type="user",
        entity_id=user["id"],
        before={"username": user["username"]},
        after={"username": user["username"]},
        ip=ip,
    )
