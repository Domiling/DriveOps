"""Card type dictionary CRUD (user-configurable; nothing hard-coded)."""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n
from ..errors import ApiError
from ..timeutil import utc_now_iso

NAME_MAX = 64
FIELD_MAX = 200


def _validate_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, i18n.t("err.name_required"))
    name = name.strip()
    if len(name) > NAME_MAX:
        raise ApiError(400, i18n.t("err.name_too_long"))
    return name


def _validate_text(value: object, field: str, limit: int = FIELD_MAX) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, i18n.t("err.field_too_long", field=field, n=limit))
    value = value.strip()
    if len(value) > limit:
        raise ApiError(400, i18n.t("err.field_too_long", field=field, n=limit))
    return value


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "enabled": bool(row["enabled"]),
        "sort_order": row["sort_order"],
        "remark": row["remark"],
        "card_count": row.get("card_count", 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_live(conn: sqlite3.Connection, card_type_id: int) -> dict:
    row = db.one(conn.execute("SELECT * FROM card_types WHERE id = ? AND deleted_at IS NULL", (card_type_id,)))
    if row is None:
        raise ApiError(404, i18n.t("err.card_type_missing"))
    return row


def get(conn: sqlite3.Connection, card_type_id: int) -> dict:
    return _present(_get_live(conn, card_type_id))


def find_live(conn: sqlite3.Connection, card_type_id: int) -> dict | None:
    return db.one(conn.execute("SELECT * FROM card_types WHERE id = ? AND deleted_at IS NULL", (card_type_id,)))


def list_card_types(
    conn: sqlite3.Connection,
    *,
    kw: str | None = None,
    include_disabled: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["ct.deleted_at IS NULL"]
    params: list = []
    if not include_disabled:
        where.append("ct.enabled = 1")
    if kw:
        where.append("(ct.name LIKE ? ESCAPE '\\' OR ct.remark LIKE ? ESCAPE '\\')")
        escaped = "%" + kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM card_types ct WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"""
        SELECT ct.*, (
            SELECT COUNT(*) FROM cards c
            WHERE c.card_type_id = ct.id AND c.deleted_at IS NULL
        ) AS card_count
        FROM card_types ct WHERE {where_sql}
        ORDER BY ct.sort_order ASC, ct.id ASC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    name = _validate_name(data.get("name"))
    sort_order = data.get("sort_order", 0)
    if not isinstance(sort_order, int) or isinstance(sort_order, bool) or sort_order < 0:
        raise ApiError(400, i18n.t("err.validation", detail="sort_order"))
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ApiError(400, i18n.t("err.validation", detail="enabled"))
    remark = _validate_text(data.get("remark"), "备注")

    if db.one(conn.execute("SELECT id FROM card_types WHERE name = ? AND deleted_at IS NULL", (name,))):
        raise ApiError(409, i18n.t("err.card_type_name_dup"))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO card_types(name, enabled, sort_order, remark, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?)",
                (name, 1 if enabled else 0, sort_order, remark, now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(409, i18n.t("err.card_type_name_dup")) from None

    row = _get_live(conn, new_id)
    audit.record(conn, actor=actor, action="card_type.create", entity_type="card_type", entity_id=new_id,
                 after=_present(row), ip=ip)
    return _present(row)


def update(conn: sqlite3.Connection, *, actor: dict | None, card_type_id: int, fields: dict, ip: str = "") -> dict:
    row = _get_live(conn, card_type_id)
    before = _present(row)
    merged = dict(row)

    if "name" in fields:
        merged["name"] = _validate_name(fields["name"])
    if "sort_order" in fields:
        value = fields["sort_order"]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ApiError(400, i18n.t("err.validation", detail="sort_order"))
        merged["sort_order"] = value
    if "enabled" in fields:
        if not isinstance(fields["enabled"], bool):
            raise ApiError(400, i18n.t("err.validation", detail="enabled"))
        merged["enabled"] = 1 if fields["enabled"] else 0
    if "remark" in fields:
        merged["remark"] = _validate_text(fields["remark"], "备注")

    if merged["name"] != row["name"]:
        clash = db.one(
            conn.execute(
                "SELECT id FROM card_types WHERE name = ? AND deleted_at IS NULL AND id != ?",
                (merged["name"], card_type_id),
            )
        )
        if clash:
            raise ApiError(409, i18n.t("err.card_type_name_dup"))

    with db.tx(conn):
        conn.execute(
            "UPDATE card_types SET name = ?, enabled = ?, sort_order = ?, remark = ?, updated_at = ? WHERE id = ?",
            (merged["name"], merged["enabled"], merged["sort_order"], merged["remark"], utc_now_iso(), card_type_id),
        )

    after = _present(_get_live(conn, card_type_id))
    audit.record(conn, actor=actor, action="card_type.update", entity_type="card_type",
                 entity_id=card_type_id, before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, card_type_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _get_live(conn, card_type_id)
    before = _present(row)

    with db.tx(conn):
        conn.execute("UPDATE card_types SET deleted_at = ?, updated_at = ? WHERE id = ?",
                     (utc_now_iso(), utc_now_iso(), card_type_id))

    audit.record(conn, actor=actor, action="card_type.delete", entity_type="card_type",
                 entity_id=card_type_id, before=before, ip=ip)
    return {"deleted": True, "id": card_type_id}
