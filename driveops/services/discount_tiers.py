"""Discount tier dictionary CRUD (user-configurable; nothing hard-coded).

A tier's `rate` is a fraction stored as canonical text (e.g. "0.90"). The
column already exists in the frozen 0001 schema; this service only validates
that user input stays inside (0, 1] with at most two decimals.
"""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal

from .. import audit, db, i18n, money
from ..errors import ApiError
from ..timeutil import utc_now_iso

NAME_MAX = 64
FIELD_MAX = 200

_RATE_RE = re.compile(r"\d+(?:\.\d{1,2})?")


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


def parse_discount_rate(value: object) -> str:
    """Parse a discount rate into canonical text; empty input means 1 (no discount)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "1"
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ApiError(400, i18n.t("err.tier_rate"))
    text = str(value).strip()
    if not _RATE_RE.fullmatch(text):
        raise ApiError(400, i18n.t("err.tier_rate"))
    dec = Decimal(text)
    if dec <= 0 or dec > 1:
        raise ApiError(400, i18n.t("err.tier_rate"))
    return money.canonical_decimal(dec)


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "rate": row["rate"],
        "enabled": bool(row["enabled"]),
        "sort_order": row["sort_order"],
        "remark": row["remark"],
        "card_count": row.get("card_count", 0),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_live(conn: sqlite3.Connection, tier_id: int) -> dict:
    row = db.one(conn.execute("SELECT * FROM discount_tiers WHERE id = ? AND deleted_at IS NULL", (tier_id,)))
    if row is None:
        raise ApiError(404, i18n.t("err.tier_missing"))
    return row


def get(conn: sqlite3.Connection, tier_id: int) -> dict:
    return _present(_get_live(conn, tier_id))


def find_live(conn: sqlite3.Connection, tier_id: int) -> dict | None:
    return db.one(conn.execute("SELECT * FROM discount_tiers WHERE id = ? AND deleted_at IS NULL", (tier_id,)))


def list_tiers(
    conn: sqlite3.Connection,
    *,
    kw: str | None = None,
    include_disabled: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["dt.deleted_at IS NULL"]
    params: list = []
    if not include_disabled:
        where.append("dt.enabled = 1")
    if kw:
        where.append("(dt.name LIKE ? ESCAPE '\\' OR dt.remark LIKE ? ESCAPE '\\')")
        escaped = "%" + kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n FROM discount_tiers dt WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"""
        SELECT dt.*, (
            SELECT COUNT(*) FROM cards c
            WHERE c.discount_tier_id = dt.id AND c.deleted_at IS NULL
        ) AS card_count
        FROM discount_tiers dt WHERE {where_sql}
        ORDER BY dt.sort_order ASC, dt.id ASC
        LIMIT ? OFFSET ?
        """,
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    name = _validate_name(data.get("name"))
    rate = parse_discount_rate(data.get("rate"))
    sort_order = data.get("sort_order", 0)
    if not isinstance(sort_order, int) or isinstance(sort_order, bool) or sort_order < 0:
        raise ApiError(400, i18n.t("err.validation", detail="sort_order"))
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ApiError(400, i18n.t("err.validation", detail="enabled"))
    remark = _validate_text(data.get("remark"), "备注")

    if db.one(conn.execute("SELECT id FROM discount_tiers WHERE name = ? AND deleted_at IS NULL", (name,))):
        raise ApiError(409, i18n.t("err.tier_name_dup"))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO discount_tiers(name, rate, enabled, sort_order, remark, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?)",
                (name, rate, 1 if enabled else 0, sort_order, remark, now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(409, i18n.t("err.tier_name_dup")) from None

    row = _get_live(conn, new_id)
    audit.record(conn, actor=actor, action="discount_tier.create", entity_type="discount_tier",
                 entity_id=new_id, after=_present(row), ip=ip)
    return _present(row)


def update(conn: sqlite3.Connection, *, actor: dict | None, tier_id: int, fields: dict, ip: str = "") -> dict:
    row = _get_live(conn, tier_id)
    before = _present(row)
    merged = dict(row)

    if "name" in fields:
        merged["name"] = _validate_name(fields["name"])
    if "rate" in fields and fields["rate"] is not None:
        merged["rate"] = parse_discount_rate(fields["rate"])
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
                "SELECT id FROM discount_tiers WHERE name = ? AND deleted_at IS NULL AND id != ?",
                (merged["name"], tier_id),
            )
        )
        if clash:
            raise ApiError(409, i18n.t("err.tier_name_dup"))

    with db.tx(conn):
        conn.execute(
            "UPDATE discount_tiers SET name = ?, rate = ?, enabled = ?, sort_order = ?, remark = ?, updated_at = ?"
            " WHERE id = ?",
            (merged["name"], merged["rate"], merged["enabled"], merged["sort_order"], merged["remark"],
             utc_now_iso(), tier_id),
        )

    after = _present(_get_live(conn, tier_id))
    audit.record(conn, actor=actor, action="discount_tier.update", entity_type="discount_tier",
                 entity_id=tier_id, before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, tier_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _get_live(conn, tier_id)
    before = _present(row)

    with db.tx(conn):
        conn.execute("UPDATE discount_tiers SET deleted_at = ?, updated_at = ? WHERE id = ?",
                     (utc_now_iso(), utc_now_iso(), tier_id))

    audit.record(conn, actor=actor, action="discount_tier.delete", entity_type="discount_tier",
                 entity_id=tier_id, before=before, ip=ip)
    return {"deleted": True, "id": tier_id}
