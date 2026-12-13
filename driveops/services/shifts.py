"""Shift CRUD.

- A shift belongs to its departure date (work_date); one live shift per date.
- end_time <= start_time means the shift ends on the next day (cross-midnight);
  equal times are rejected at save time.
- Deleting a shift soft-deletes its orders in the same transaction.
"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import parse_date_str, parse_time_str, shift_ends_next_day, shift_span_minutes, utc_now_iso

NOTE_MAX = 200

_ORDER_AGG = """
LEFT JOIN (
    SELECT shift_id,
           COUNT(*) AS order_count,
           COALESCE(SUM(amount_minor), 0) AS _flow_minor,
           COALESCE(SUM(received_minor), 0) AS _received_minor,
           SUM(CASE WHEN received_minor IS NULL THEN 1 ELSE 0 END) AS unsettled_count
    FROM orders WHERE deleted_at IS NULL
    GROUP BY shift_id
) agg ON agg.shift_id = s.id
"""

_AGG_COLUMNS = (
    "COALESCE(agg.order_count, 0) AS order_count, "
    "COALESCE(agg._flow_minor, 0) AS _flow_minor, "
    "COALESCE(agg._received_minor, 0) AS _received_minor, "
    "COALESCE(agg.unsettled_count, 0) AS unsettled_count"
)


def _present(row: dict) -> dict:
    return {
        "id": row["id"],
        "work_date": row["work_date"],
        "start_time": row["start_time"],
        "end_time": row["end_time"],
        "crosses_midnight": shift_ends_next_day(
            parse_time_str(row["start_time"]), parse_time_str(row["end_time"])
        ),
        "duration_minutes": shift_span_minutes(
            parse_time_str(row["start_time"]), parse_time_str(row["end_time"])
        ),
        "note": row["note"],
        "order_count": row.get("order_count", 0),
        "flow": format_minor(row.get("_flow_minor", 0)),
        "received": format_minor(row.get("_received_minor", 0)),
        "unsettled_count": row.get("unsettled_count", 0) or 0,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_by_date(conn: sqlite3.Connection, work_date: str, *, allow_deleted: bool = False) -> dict | None:
    sql = "SELECT s.*, 0 AS order_count, 0 AS _flow_minor, 0 AS _received_minor, 0 AS unsettled_count FROM shifts s WHERE s.work_date = ?"
    if not allow_deleted:
        sql += " AND s.deleted_at IS NULL"
    return db.one(conn.execute(sql, (work_date,)))


def get_with_stats(conn: sqlite3.Connection, work_date: str) -> dict:
    row = db.one(
        conn.execute(
            f"SELECT s.*, { _AGG_COLUMNS } FROM shifts s { _ORDER_AGG }"
            " WHERE s.work_date = ? AND s.deleted_at IS NULL",
            (work_date,),
        )
    )
    if row is None:
        raise ApiError(404, i18n.t("err.not_found"))
    return _present(row)


def _validate_fields(data: dict, *, base: dict | None = None) -> dict:
    """Validate create/update payloads; returns the final merged column values."""
    merged = {
        "work_date": (base or {}).get("work_date"),
        "start_time": (base or {}).get("start_time"),
        "end_time": (base or {}).get("end_time"),
        "note": (base or {}).get("note", ""),
    }
    for key in ("work_date", "start_time", "end_time", "note"):
        if key in data:
            merged[key] = data[key]

    work_date = parse_date_str(merged["work_date"], field="出门日期")
    start = parse_time_str(merged["start_time"], field="出门时间")
    end = parse_time_str(merged["end_time"], field="到家时间")
    if merged["start_time"] == merged["end_time"]:
        raise ApiError(400, i18n.t("err.time_equal"))

    note = merged.get("note") or ""
    if not isinstance(note, str):
        raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
    note = note.strip()
    if len(note) > NOTE_MAX:
        raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))

    return {
        "work_date": work_date.isoformat(),
        "start_time": merged["start_time"],
        "end_time": merged["end_time"],
        "note": note,
    }


def list_shifts(
    conn: sqlite3.Connection,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    direction: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["s.deleted_at IS NULL"]
    params: list = []
    if date_from:
        parse_date_str(date_from, field="出门日期从")
        where.append("s.work_date >= ?")
        params.append(date_from)
    if date_to:
        parse_date_str(date_to, field="出门日期至")
        where.append("s.work_date <= ?")
        params.append(date_to)
    where_sql = " AND ".join(where)
    order = "ASC" if direction == "asc" else "DESC"

    total = conn.execute(f"SELECT COUNT(*) AS n FROM shifts s WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"SELECT s.*, { _AGG_COLUMNS } FROM shifts s {_ORDER_AGG} WHERE {where_sql}"
        f" ORDER BY s.work_date {order}, s.id {order} LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def create(conn: sqlite3.Connection, *, actor: dict | None, data: dict, ip: str = "") -> dict:
    values = _validate_fields(data)

    if get_by_date(conn, values["work_date"]):
        raise ApiError(409, i18n.t("err.shift_exists", date=values["work_date"]))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                "INSERT INTO shifts(work_date, start_time, end_time, note, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, ?)",
                (values["work_date"], values["start_time"], values["end_time"], values["note"], now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        raise ApiError(409, i18n.t("err.shift_exists", date=values["work_date"])) from None

    result = get_with_stats(conn, values["work_date"])
    result["id"] = new_id
    audit.record(conn, actor=actor, action="shift.create", entity_type="shift", entity_id=values["work_date"],
                 after={**result, "id": new_id}, ip=ip)
    return result


def update(conn: sqlite3.Connection, *, actor: dict | None, work_date: str, fields: dict, ip: str = "") -> dict:
    row = get_by_date(conn, work_date)
    if row is None:
        raise ApiError(404, i18n.t("err.not_found"))

    values = _validate_fields(fields, base=row)
    if values["work_date"] != row["work_date"]:
        clash = get_by_date(conn, values["work_date"])
        if clash:
            raise ApiError(409, i18n.t("err.shift_exists", date=values["work_date"]))

    with db.tx(conn):
        conn.execute(
            "UPDATE shifts SET work_date = ?, start_time = ?, end_time = ?, note = ?, updated_at = ? WHERE id = ?",
            (values["work_date"], values["start_time"], values["end_time"], values["note"], utc_now_iso(), row["id"]),
        )

    result = get_with_stats(conn, values["work_date"])
    audit.record(conn, actor=actor, action="shift.update", entity_type="shift", entity_id=row["work_date"],
                 before=_present(row), after={**result, "id": row["id"]}, ip=ip)
    return result


def delete(conn: sqlite3.Connection, *, actor: dict | None, work_date: str, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = get_by_date(conn, work_date)
    if row is None:
        raise ApiError(404, i18n.t("err.not_found"))

    now = utc_now_iso()
    with db.tx(conn):
        order_rows = db.rows(
            conn.execute("SELECT * FROM orders WHERE shift_id = ? AND deleted_at IS NULL", (row["id"],))
        )
        for order in order_rows:  # cascade soft-delete keeps trash coherent
            conn.execute("UPDATE orders SET deleted_at = ?, updated_at = ? WHERE id = ?", (now, now, order["id"]))
            audit.record(conn, actor=actor, action="order.delete", entity_type="order", entity_id=order["id"],
                         before=order, ip=ip)
        conn.execute("UPDATE shifts SET deleted_at = ?, updated_at = ? WHERE id = ?", (now, now, row["id"]))

    audit.record(conn, actor=actor, action="shift.delete", entity_type="shift", entity_id=work_date,
                 before={**_present(row), "id": row["id"]}, ip=ip)
    return {"deleted": True, "work_date": work_date, "deleted_orders": len(order_rows)}
