"""Free-commission card management (M2).

A card is purchased from a platform, belongs to an optional card type and
discount tier, and can be referenced by orders (orders.card_id). Rules:
- All referenced dictionaries/platforms must be live rows; dictionaries and
  platforms that are disabled cannot be used for NEW cards (historical data
  keeps its associations).
- expires_date >= purchased_date is enforced with a clear error message
  (the schema CHECK is only a safety net).
- Deleting a card is a soft delete; orders referencing it keep the
  association and their labels still resolve (same rule as platforms).
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from .. import audit, db, i18n, money
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import parse_date_str, utc_now_iso

NOTE_MAX = 200


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "platform_id": row["platform_id"],
        "platform_name": row["platform_name"],
        "platform_deleted": row["platform_deleted_at"] is not None,
        "card_type_id": row["card_type_id"],
        "card_type_name": row["card_type_name"],
        "discount_tier_id": row["discount_tier_id"],
        "discount_tier_name": row["discount_tier_name"],
        "purchased_date": row["purchased_date"],
        "expires_date": row["expires_date"],
        "cost": format_minor(row["cost_minor"]),
        "usage_limit": row["usage_limit"],
        "usage_count": row.get("usage_count", 0),
        "note": row["note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


_BASE_FROM = """
FROM cards c
LEFT JOIN platforms p      ON p.id  = c.platform_id
LEFT JOIN card_types ct    ON ct.id = c.card_type_id
LEFT JOIN discount_tiers dt ON dt.id = c.discount_tier_id
"""

_BASE_SELECT = f"""
SELECT c.*,
       p.name       AS platform_name,
       p.deleted_at AS platform_deleted_at,
       ct.name      AS card_type_name,
       dt.name      AS discount_tier_name,
       (
           SELECT COUNT(*) FROM orders o
           WHERE o.card_id = c.id AND o.deleted_at IS NULL
       ) AS usage_count
{_BASE_FROM}
"""


def _find_live(conn: sqlite3.Connection, card_id: int) -> dict:
    row = db.one(conn.execute(f"{_BASE_SELECT} WHERE c.id = ? AND c.deleted_at IS NULL", (card_id,)))
    if row is None:
        raise ApiError(404, i18n.t("err.card_missing"))
    return row


def get(conn: sqlite3.Connection, card_id: int) -> dict:
    return _present(_find_live(conn, card_id))


def list_cards(
    conn: sqlite3.Connection,
    *,
    today: date,
    platform_id: int | None = None,
    card_type_id: int | None = None,
    status: str | None = None,  # active | expired (derived from expires_date vs today)
    kw: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["c.deleted_at IS NULL"]
    params: list = []
    if platform_id is not None:
        where.append("c.platform_id = ?")
        params.append(platform_id)
    if card_type_id is not None:
        where.append("c.card_type_id = ?")
        params.append(card_type_id)
    if status:
        if status not in ("active", "expired"):
            raise ApiError(400, i18n.t("err.validation", detail="status"))
        today_iso = today.isoformat()
        where.append("c.expires_date >= ?" if status == "active" else "c.expires_date < ?")
        params.append(today_iso)
    if kw:
        where.append("(c.note LIKE ? ESCAPE '\\' OR p.name LIKE ? ESCAPE '\\' OR ct.name LIKE ? ESCAPE '\\')")
        escaped = "%" + escape_like(kw) + "%"
        params += [escaped, escaped, escaped]
    where_sql = " AND ".join(where)

    total = conn.execute(f"SELECT COUNT(*) AS n {_BASE_FROM} WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"{_BASE_SELECT} WHERE {where_sql} ORDER BY c.purchased_date DESC, c.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def list_expiring(conn: sqlite3.Connection, *, today: date, warn_days: int, limit: int = 10) -> list[dict]:
    """Cards that expire within `warn_days` (already-expired live cards included).

    Ordered by expiry date ascending so the most urgent card comes first.
    """
    until = (today + timedelta(days=warn_days)).isoformat()
    rows = db.rows(
        conn.execute(
            f"""
            SELECT c.id, c.expires_date, p.name AS platform_name, ct.name AS card_type_name
            {_BASE_FROM}
            WHERE c.deleted_at IS NULL AND c.expires_date <= ?
            ORDER BY c.expires_date ASC, c.id ASC
            LIMIT ?
            """,
            (until, limit),
        )
    )
    result = []
    for r in rows:
        label = " ".join(x for x in (r["platform_name"], r["card_type_name"]) if x) or f"#{r['id']}"
        expires = date.fromisoformat(r["expires_date"])
        result.append({"id": r["id"], "label": label, "expires_date": r["expires_date"],
                       "days_left": (expires - today).days})
    return result


def list_options(conn: sqlite3.Connection, limit: int = 200) -> list[dict]:
    """Brief card list for order-form dropdowns."""
    rows = db.rows(
        conn.execute(
            f"""
            SELECT c.id, c.expires_date, p.name AS platform_name, ct.name AS card_type_name
            {_BASE_FROM}
            WHERE c.deleted_at IS NULL
            ORDER BY c.expires_date ASC, c.id ASC
            LIMIT ?
            """,
            (limit,),
        )
    )
    return [
        {
            "id": r["id"],
            "label": "{}{}（至 {}）".format(
                r["platform_name"] or "?",
                (" " + r["card_type_name"]) if r["card_type_name"] else "",
                r["expires_date"],
            ),
        }
        for r in rows
    ]


def _validate_platform(conn: sqlite3.Connection, platform_id: object, *, require_enabled: bool) -> dict:
    from . import platforms as platforms_service

    if not isinstance(platform_id, int) or isinstance(platform_id, bool):
        raise ApiError(400, i18n.t("err.validation", detail="platform_id"))
    row = platforms_service.find_live(conn, platform_id)
    if row is None:
        raise ApiError(400, i18n.t("err.platform_missing"))
    if require_enabled and not row["enabled"]:
        raise ApiError(400, i18n.t("err.platform_disabled", name=row["name"]))
    return row


def _validate_dictionary(conn: sqlite3.Connection, value: object, *, table: str, missing_key: str,
                         require_enabled: bool) -> int | None:
    if value is None or value == "":
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ApiError(400, i18n.t(missing_key))
    row = db.one(conn.execute(f"SELECT * FROM {table} WHERE id = ? AND deleted_at IS NULL", (value,)))
    if row is None:
        raise ApiError(400, i18n.t(missing_key))
    if require_enabled and not row["enabled"]:
        name_key = "err.card_type_disabled" if table == "card_types" else "err.tier_disabled"
        raise ApiError(400, i18n.t(name_key, name=row["name"]))
    return value


def _validate_dates(data: dict, *, base: dict | None) -> tuple[date, date]:
    purchased_raw = data.get("purchased_date", (base or {}).get("purchased_date"))
    expires_raw = data.get("expires_date", (base or {}).get("expires_date"))
    purchased = parse_date_str(purchased_raw, field="购买日期")
    expires = parse_date_str(expires_raw, field="到期日期")
    if expires < purchased:
        raise ApiError(400, i18n.t("err.card_dates"))
    return purchased, expires


def _validate_optional_fields(data: dict, *, base: dict | None) -> tuple[int, int | None, str]:
    """Merge cost / usage_limit / note from `data` over `base` (row values)."""
    if "cost" in data:
        if data.get("cost") is None or data.get("cost") == "":
            cost_minor = 0
        else:
            cost_minor = money.to_minor(money.parse_amount(data["cost"], 2, field="卡片成本"), 2)
    else:
        cost_minor = (base or {}).get("cost_minor", 0)

    if "usage_limit" in data:
        value = data.get("usage_limit")
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            raise ApiError(400, i18n.t("err.validation", detail="usage_limit"))
        usage_limit = value
    else:
        usage_limit = (base or {}).get("usage_limit")

    if "note" in data:
        note = data.get("note") or ""
    else:
        note = (base or {}).get("note", "")
    if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
        raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
    note = note.strip()
    return cost_minor, usage_limit, note


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    platform = _validate_platform(conn, data.get("platform_id"), require_enabled=True)
    card_type_id = _validate_dictionary(conn, data.get("card_type_id"), table="card_types",
                                        missing_key="err.card_type_missing", require_enabled=True)
    discount_tier_id = _validate_dictionary(conn, data.get("discount_tier_id"), table="discount_tiers",
                                            missing_key="err.tier_missing", require_enabled=True)
    purchased, expires = _validate_dates(data, base=None)
    cost_minor, usage_limit, note = _validate_optional_fields(data, base=None)

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO cards(platform_id, card_type_id, discount_tier_id, purchased_date, expires_date,"
                " cost_minor, usage_limit, note, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (platform["id"], card_type_id, discount_tier_id, purchased.isoformat(), expires.isoformat(),
                 cost_minor, usage_limit, note, now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise ApiError(400, i18n.t("err.conflict")) from exc

    after = get(conn, new_id)
    audit.record(conn, actor=actor, action="card.create", entity_type="card", entity_id=new_id,
                 after=after, ip=ip)
    return after


def update(conn: sqlite3.Connection, *, actor: dict | None, card_id: int, fields: dict, ip: str = "") -> dict:
    row = _find_live(conn, card_id)

    platform_changed = "platform_id" in fields
    platform = _validate_platform(conn, fields.get("platform_id", row["platform_id"]),
                                  require_enabled=platform_changed)
    if "card_type_id" in fields:
        card_type_id = _validate_dictionary(conn, fields.get("card_type_id"), table="card_types",
                                            missing_key="err.card_type_missing", require_enabled=True)
    else:
        card_type_id = row["card_type_id"]
    if "discount_tier_id" in fields:
        discount_tier_id = _validate_dictionary(conn, fields.get("discount_tier_id"), table="discount_tiers",
                                                missing_key="err.tier_missing", require_enabled=True)
    else:
        discount_tier_id = row["discount_tier_id"]

    purchased, expires = _validate_dates(fields, base=row)
    cost_minor, usage_limit, note = _validate_optional_fields(fields, base=row)

    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE cards SET platform_id = ?, card_type_id = ?, discount_tier_id = ?, purchased_date = ?,"
            " expires_date = ?, cost_minor = ?, usage_limit = ?, note = ?, updated_at = ? WHERE id = ?",
            (platform["id"], card_type_id, discount_tier_id, purchased.isoformat(), expires.isoformat(),
             cost_minor, usage_limit, note, utc_now_iso(), card_id),
        )

    after = get(conn, card_id)
    audit.record(conn, actor=actor, action="card.update", entity_type="card", entity_id=card_id,
                 before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, card_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _find_live(conn, card_id)
    before = _present(row)
    with db.tx(conn):
        conn.execute("UPDATE cards SET deleted_at = ?, updated_at = ? WHERE id = ?",
                     (utc_now_iso(), utc_now_iso(), card_id))
    audit.record(conn, actor=actor, action="card.delete", entity_type="card", entity_id=card_id,
                 before=before, ip=ip)
    return {"deleted": True, "id": card_id}
