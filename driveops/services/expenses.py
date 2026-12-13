"""Vehicle expense records.

Business rules (documented in README "统计口径"):
- An expense has a required user-configurable category, an occurred date and
  a non-negative amount; a shift link and a note are optional.
- A disabled category cannot be used for NEW expenses; historical records
  keep their category either way.
- Deleting a shift does not cascade to expenses: the (optional) association
  is preserved for the record's lifetime.
"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n, money
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import parse_date_str, utc_now_iso

NOTE_MAX = 200
SORT_KEYS = {"date": "e.occurred_date", "amount": "e.amount_minor"}


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "category_id": row["category_id"],
        "category_name": row["category_name"],
        "category_deleted": row["category_deleted_at"] is not None,
        "shift_id": row["shift_id"],
        "shift_date": row["shift_date"],
        "shift_deleted": row["shift_deleted_at"] is not None,
        "occurred_date": row["occurred_date"],
        "amount": format_minor(row["amount_minor"]),
        "note": row["note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


_BASE_FROM = """
FROM expenses e
LEFT JOIN expense_categories cat ON cat.id = e.category_id
LEFT JOIN shifts s               ON s.id = e.shift_id
"""

_BASE_SELECT = f"""
SELECT e.*,
       cat.name       AS category_name,
       cat.deleted_at AS category_deleted_at,
       s.work_date    AS shift_date,
       s.deleted_at   AS shift_deleted_at
{_BASE_FROM}
"""


def _find_live(conn: sqlite3.Connection, expense_id: int) -> dict:
    row = db.one(
        conn.execute(f"{_BASE_SELECT} WHERE e.id = ? AND e.deleted_at IS NULL", (expense_id,))
    )
    if row is None:
        raise ApiError(404, i18n.t("err.expense_missing"))
    return row


def get(conn: sqlite3.Connection, expense_id: int) -> dict:
    return _present(_find_live(conn, expense_id))


def list_expenses(
    conn: sqlite3.Connection,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    category_id: int | None = None,
    shift_date: str | None = None,
    kw: str | None = None,
    sort: str = "date",
    direction: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["e.deleted_at IS NULL"]
    params: list = []
    if date_from:
        parse_date_str(date_from, field="日期从")
        where.append("e.occurred_date >= ?")
        params.append(date_from)
    if date_to:
        parse_date_str(date_to, field="日期至")
        where.append("e.occurred_date <= ?")
        params.append(date_to)
    if shift_date:
        parse_date_str(shift_date, field="班次日期")
        where.append("s.work_date = ?")
        params.append(shift_date)
    if category_id is not None:
        where.append("e.category_id = ?")
        params.append(category_id)
    if kw:
        where.append("(e.note LIKE ? ESCAPE '\\' OR cat.name LIKE ? ESCAPE '\\')")
        escaped = "%" + escape_like(kw) + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    sort_col = SORT_KEYS.get(sort, SORT_KEYS["date"])
    order = "ASC" if direction == "asc" else "DESC"

    total = conn.execute(f"SELECT COUNT(*) AS n {_BASE_FROM} WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"{_BASE_SELECT} WHERE {where_sql} ORDER BY {sort_col} {order}, e.id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def sum_range(conn: sqlite3.Connection, date_from: str, date_to: str) -> int:
    """Total live-expense amount (minor units) for an inclusive date range."""
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_minor), 0) AS n FROM expenses"
        " WHERE deleted_at IS NULL AND occurred_date >= ? AND occurred_date <= ?",
        (date_from, date_to),
    ).fetchone()
    return row["n"]


def _validate_category(conn: sqlite3.Connection, category_id: object, *, require_enabled: bool) -> dict:
    from . import expense_categories as categories_service

    if not isinstance(category_id, int) or isinstance(category_id, bool):
        raise ApiError(400, i18n.t("err.category_required"))
    row = categories_service.find_live(conn, category_id)
    if row is None:
        raise ApiError(400, i18n.t("err.category_missing"))
    if require_enabled and not row["enabled"]:
        raise ApiError(400, i18n.t("err.category_disabled", name=row["name"]))
    return row


def _validate_shift_date(conn: sqlite3.Connection, shift_date: object) -> int | None:
    from . import shifts as shifts_service

    if shift_date is None or shift_date == "":
        return None
    parse_date_str(shift_date, field="班次日期")
    shift = shifts_service.get_by_date(conn, shift_date)
    if shift is None:
        raise ApiError(400, i18n.t("err.shift_missing", date=shift_date))
    return shift["id"]


def _parse_amount_minor(data: dict, *, decimals: int, require: bool) -> int:
    if require or "amount" in data:
        if data.get("amount") is None or data.get("amount") == "":
            raise ApiError(400, i18n.t("err.amount_required", field="支出金额"))
        return money.to_minor(money.parse_amount(data["amount"], decimals, field="支出金额"), decimals)
    return -1  # caller merges with existing


def create(conn: sqlite3.Connection, *, actor: dict | None, cfg, data: dict, ip: str = "") -> dict:
    category = _validate_category(conn, data.get("category_id"), require_enabled=True)
    occurred_date = parse_date_str(data.get("occurred_date"), field="发生日期")
    shift_id = _validate_shift_date(conn, data.get("shift_date"))
    amount_minor = _parse_amount_minor(data, decimals=cfg.currency_decimals, require=True)

    note = data.get("note") or ""
    if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
        raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
    note = note.strip()

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO expenses(category_id, shift_id, occurred_date, amount_minor, note,"
                " created_at, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
                (category["id"], shift_id, occurred_date.isoformat(), amount_minor, note, now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise ApiError(400, i18n.t("err.conflict")) from exc

    after = get(conn, new_id)
    audit.record(conn, actor=actor, action="expense.create", entity_type="expense", entity_id=new_id,
                 after=after, ip=ip)
    return after


def update(conn: sqlite3.Connection, *, actor: dict | None, cfg, expense_id: int, fields: dict, ip: str = "") -> dict:
    row = _find_live(conn, expense_id)

    category_id = fields.get("category_id", row["category_id"])
    category_changed = "category_id" in fields
    category = _validate_category(conn, category_id, require_enabled=category_changed)

    occurred_raw = fields.get("occurred_date", row["occurred_date"])
    occurred_date = parse_date_str(occurred_raw, field="发生日期")

    shift_id = row["shift_id"]
    if "shift_date" in fields:
        shift_id = _validate_shift_date(conn, fields.get("shift_date"))

    amount_minor = _parse_amount_minor(fields, decimals=cfg.currency_decimals, require=False)
    if amount_minor == -1:
        amount_minor = row["amount_minor"]

    note = row["note"]
    if "note" in fields:
        note = fields.get("note") or ""
        if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
            raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
        note = note.strip()

    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE expenses SET category_id = ?, shift_id = ?, occurred_date = ?, amount_minor = ?,"
            " note = ?, updated_at = ? WHERE id = ?",
            (category["id"], shift_id, occurred_date.isoformat(), amount_minor, note, utc_now_iso(), expense_id),
        )

    after = get(conn, expense_id)
    audit.record(conn, actor=actor, action="expense.update", entity_type="expense", entity_id=expense_id,
                 before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, expense_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _find_live(conn, expense_id)
    before = _present(row)
    with db.tx(conn):
        conn.execute("UPDATE expenses SET deleted_at = ?, updated_at = ? WHERE id = ?",
                     (utc_now_iso(), utc_now_iso(), expense_id))
    audit.record(conn, actor=actor, action="expense.delete", entity_type="expense", entity_id=expense_id,
                 before=before, ip=ip)
    return {"deleted": True, "id": expense_id}
