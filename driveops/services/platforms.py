"""平台字典 CRUD（全部用户可配置，代码中无硬编码常量）。"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n, money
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
        "alias": row["alias"],
        "commission_rate": row["commission_rate"],
        "commission_display": f"{row['commission_rate']}%",
        "enabled": bool(row["enabled"]),
        "sort_order": row["sort_order"],
        "remark": row["remark"],
        "order_count": row.get("order_count", 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _alias_clash(conn: sqlite3.Connection, alias: str, exclude_id: int | None = None) -> bool:
    """检查别名是否已被其他存活平台占用；空别名不参与唯一性。"""
    if not alias:
        return False
    sql = "SELECT id FROM platforms WHERE alias = ? AND deleted_at IS NULL"
    params: list = [alias]
    if exclude_id is not None:
        sql += " AND id != ?"
        params.append(exclude_id)
    return db.one(conn.execute(sql, params)) is not None


def _get_live(conn: sqlite3.Connection, platform_id: int) -> dict:
    row = db.one(conn.execute("SELECT * FROM platforms WHERE id = ? AND deleted_at IS NULL", (platform_id,)))
    if row is None:
        raise ApiError(404, i18n.t("err.platform_missing"))
    return row


def get(conn: sqlite3.Connection, platform_id: int) -> dict:
    return _present(_get_live(conn, platform_id))


def find_live(conn: sqlite3.Connection, platform_id: int) -> dict | None:
    return db.one(conn.execute("SELECT * FROM platforms WHERE id = ? AND deleted_at IS NULL", (platform_id,)))


def list_platforms(
    conn: sqlite3.Connection,
    *,
    kw: str | None = None,
    include_disabled: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["p.deleted_at IS NULL"]
    params: list = []
    if not include_disabled:
        where.append("p.enabled = 1")
    if kw:
        where.append("(p.name LIKE ? ESCAPE '\\' OR p.alias LIKE ? ESCAPE '\\')")
        escaped = "%" + kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM platforms p WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"""
        SELECT p.*, (
            SELECT COUNT(*) FROM orders o
            WHERE o.platform_id = p.id AND o.deleted_at IS NULL
        ) AS order_count
        FROM platforms p WHERE {where_sql}
        ORDER BY p.sort_order ASC, p.id ASC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    name = _validate_name(data.get("name"))
    alias = _validate_text(data.get("alias"), "别名", 64)
    rate = money.parse_commission_percent(data.get("commission_rate"))
    sort_order = data.get("sort_order", 0)
    if not isinstance(sort_order, int) or isinstance(sort_order, bool) or sort_order < 0:
        raise ApiError(400, i18n.t("err.validation", detail="sort_order"))
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ApiError(400, i18n.t("err.validation", detail="enabled"))
    remark = _validate_text(data.get("remark"), "备注")

    if db.one(conn.execute("SELECT id FROM platforms WHERE name = ? AND deleted_at IS NULL", (name,))):
        raise ApiError(409, i18n.t("err.platform_name_dup"))
    if _alias_clash(conn, alias):
        raise ApiError(409, i18n.t("err.platform_alias_dup"))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO platforms(name, alias, commission_rate, enabled, sort_order, remark, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                (name, alias, rate, 1 if enabled else 0, sort_order, remark, now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        # 名称/别名冲突已在上文预检；此处兜底并发写入下的唯一索引冲突。
        raise ApiError(409, i18n.t("err.conflict")) from None

    row = _get_live(conn, new_id)
    audit.record(conn, actor=actor, action="platform.create", entity_type="platform", entity_id=new_id,
                 after=_present(row), ip=ip)
    return _present(row)


def update(conn: sqlite3.Connection, *, actor: dict | None, platform_id: int, fields: dict, ip: str = "") -> dict:
    row = _get_live(conn, platform_id)
    before = _present(row)
    merged = dict(row)

    if "name" in fields:
        merged["name"] = _validate_name(fields["name"])
    if "alias" in fields:
        merged["alias"] = _validate_text(fields["alias"], "别名", 64)
    if "commission_rate" in fields and fields["commission_rate"] is not None:
        merged["commission_rate"] = money.parse_commission_percent(fields["commission_rate"])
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
                "SELECT id FROM platforms WHERE name = ? AND deleted_at IS NULL AND id != ?",
                (merged["name"], platform_id),
            )
        )
        if clash:
            raise ApiError(409, i18n.t("err.platform_name_dup"))
    if _alias_clash(conn, merged["alias"], exclude_id=platform_id):
        raise ApiError(409, i18n.t("err.platform_alias_dup"))

    with db.tx(conn):
        conn.execute(
            "UPDATE platforms SET name = ?, alias = ?, commission_rate = ?, enabled = ?, sort_order = ?,"
            " remark = ?, updated_at = ? WHERE id = ?",
            (merged["name"], merged["alias"], merged["commission_rate"], merged["enabled"],
             merged["sort_order"], merged["remark"], utc_now_iso(), platform_id),
        )

    after = _present(_get_live(conn, platform_id))
    audit.record(conn, actor=actor, action="platform.update", entity_type="platform", entity_id=platform_id,
                 before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, platform_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _get_live(conn, platform_id)
    before = _present(row)

    with db.tx(conn):
        conn.execute("UPDATE platforms SET deleted_at = ?, updated_at = ? WHERE id = ?",
                     (utc_now_iso(), utc_now_iso(), platform_id))

    audit.record(conn, actor=actor, action="platform.delete", entity_type="platform", entity_id=platform_id,
                 before=before, ip=ip)
    return {"deleted": True, "id": platform_id}
