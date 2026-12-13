"""API token issuance and management.

Tokens authenticate scripts via the X-API-Token header. Rules (README 安全设计):
- The plaintext token is returned exactly once at creation; only its SHA-256
  hash is stored, alongside a short display prefix.
- Revocation and deletion are soft (revoked_at / deleted_at) so the audit
  trail and history stay resolvable.
- Token requests are not cookie-based: CSRF does not apply to them.
"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n, security
from ..errors import ApiError
from ..timeutil import utc_now_iso

NAME_MAX = 64


def _validate_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, i18n.t("err.token_name_required"))
    name = name.strip()
    if len(name) > NAME_MAX:
        raise ApiError(400, i18n.t("err.name_too_long"))
    return name


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "prefix": row["prefix"],
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
        "revoked_at": row["revoked_at"],
        "status": "revoked" if row["revoked_at"] else "active",
    }


def _get_live(conn: sqlite3.Connection, token_id: int) -> dict:
    row = db.one(
        conn.execute("SELECT * FROM api_tokens WHERE id = ? AND deleted_at IS NULL", (token_id,))
    )
    if row is None:
        raise ApiError(404, i18n.t("err.token_missing"))
    return row


def list_tokens(conn: sqlite3.Connection, *, limit: int = 100, offset: int = 0) -> dict:
    total = conn.execute(
        "SELECT COUNT(*) AS n FROM api_tokens WHERE deleted_at IS NULL"
    ).fetchone()["n"]
    cursor = conn.execute(
        "SELECT * FROM api_tokens WHERE deleted_at IS NULL"
        " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    name = _validate_name(data.get("name"))
    plaintext, token_hash, prefix = security.new_api_token()
    now = utc_now_iso()
    with db.tx(conn):
        cursor = conn.execute(
            "INSERT INTO api_tokens(name, token_hash, prefix, created_at) VALUES(?, ?, ?, ?)",
            (name, token_hash, prefix, now),
        )
        token_id = cursor.lastrowid

    row = _get_live(conn, token_id)
    # The plaintext never enters the audit trail or any stored snapshot.
    audit.record(conn, actor=actor, action="token.create", entity_type="token", entity_id=token_id,
                 after={"name": name, "prefix": prefix}, ip=ip)
    return {**_present(row), "token": plaintext}


def revoke(conn: sqlite3.Connection, *, actor: dict | None, token_id: int, ip: str = "") -> dict:
    row = _get_live(conn, token_id)
    before = _present(row)
    if row["revoked_at"]:
        raise ApiError(400, i18n.t("err.token_revoked"))
    with db.tx(conn):
        conn.execute("UPDATE api_tokens SET revoked_at = ? WHERE id = ?", (utc_now_iso(), token_id))
    after = _present(_get_live(conn, token_id))
    audit.record(conn, actor=actor, action="token.revoke", entity_type="token", entity_id=token_id,
                 before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, token_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _get_live(conn, token_id)
    before = _present(row)
    # api_tokens has no updated_at column (frozen M1 schema): soft delete only
    # stamps deleted_at.
    with db.tx(conn):
        conn.execute("UPDATE api_tokens SET deleted_at = ? WHERE id = ?", (utc_now_iso(), token_id))
    audit.record(conn, actor=actor, action="token.delete", entity_type="token", entity_id=token_id,
                 before=before, ip=ip)
    return {"deleted": True, "id": token_id}


def authenticate(conn: sqlite3.Connection, raw_token: object) -> dict | None:
    """Resolve an X-API-Token value to a pseudo-user, or None.

    Session-cookie users keep their user id; token callers act as a synthetic
    actor named token:<name> so audit entries stay attributable.
    """
    if not isinstance(raw_token, str) or not raw_token.strip():
        return None
    row = db.one(
        conn.execute(
            "SELECT * FROM api_tokens WHERE token_hash = ? AND revoked_at IS NULL AND deleted_at IS NULL",
            (security.hash_token(raw_token.strip()),),
        )
    )
    if row is None:
        return None
    conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (utc_now_iso(), row["id"]))
    return {
        "id": None,
        "username": f"token:{row['name']}"[:64],
        "display_name": row["name"],
        "is_admin": True,
        "created_at": row["created_at"],
    }
