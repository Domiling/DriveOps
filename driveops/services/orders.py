"""Order CRUD with duplicate detection, whole-shift batch entry and settle.

Business rules (documented in README):
- Orders must reference a live shift and a live platform.
- A disabled platform cannot be used for NEW orders or platform re-assignment;
  historical orders keep their association either way.
- Order status is derived from data: received_amount IS NULL => "unsettled".
- Duplicate check: same shift + platform + accepted time. A 409 with details is
  returned unless the caller explicitly confirms (human confirmation).
- Batch entry (whole shift): all rows validate first; any invalid row aborts
  the whole batch, so a shift's orders are written all-or-nothing in one
  transaction. In-batch conflicts (same platform + accepted time) are always
  rejected because both rows are visible to the user.
"""

from __future__ import annotations

import sqlite3

from .. import audit, db, i18n, money
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import check_order_times, parse_date_str, parse_time_str, utc_now_iso

NOTE_MAX = 200
BATCH_MAX_ITEMS = 100
SORT_KEYS = {"shift_date": "s.work_date", "accepted": "o.accepted_time", "amount": "o.amount_minor"}


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _present(row: dict) -> dict:
    received = row["received_minor"]
    return {
        "id": row["id"],
        "shift_id": row["shift_id"],
        "shift_date": row["shift_date"],
        "platform_id": row["platform_id"],
        "platform_name": row["platform_name"],
        "platform_enabled": bool(row["platform_enabled"]),
        "platform_deleted": row["platform_deleted_at"] is not None,
        "card_id": row["card_id"],
        "card_label": row["card_label"],
        "accepted_time": row["accepted_time"],
        "completed_time": row["completed_time"],
        "amount": format_minor(row["amount_minor"]),
        "received_amount": None if received is None else format_minor(received),
        "status": "settled" if received is not None else "unsettled",
        "note": row["note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


_BASE_FROM = """
FROM orders o
JOIN shifts s      ON s.id = o.shift_id
JOIN platforms p   ON p.id = o.platform_id
LEFT JOIN cards c  ON c.id = o.card_id
LEFT JOIN card_types ct ON ct.id = c.card_type_id
LEFT JOIN platforms cp  ON cp.id = c.platform_id
"""

_BASE_SELECT = f"""
SELECT o.*,
       s.work_date AS shift_date,
       p.name AS platform_name,
       p.enabled AS platform_enabled,
       p.deleted_at AS platform_deleted_at,
       CASE WHEN c.id IS NULL THEN NULL ELSE
           COALESCE(cp.name, '?')
           || COALESCE(' ' || ct.name, '')
           || ' （至 ' || c.expires_date || '）'
       END AS card_label
{_BASE_FROM}
"""


def _find_live(conn: sqlite3.Connection, order_id: int) -> dict:
    row = db.one(
        conn.execute(f"{_BASE_SELECT} WHERE o.id = ? AND o.deleted_at IS NULL", (order_id,))
    )
    if row is None:
        raise ApiError(404, i18n.t("err.order_missing"))
    return row


def get(conn: sqlite3.Connection, order_id: int) -> dict:
    return _present(_find_live(conn, order_id))


def list_orders(
    conn: sqlite3.Connection,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    platform_id: int | None = None,
    kw: str | None = None,
    status: str | None = None,
    shift_id: int | None = None,
    shift_date: str | None = None,
    sort: str = "shift_date",
    direction: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> dict:
    where = ["o.deleted_at IS NULL"]
    params: list = []
    if date_from:
        parse_date_str(date_from, field="班次日期从")
        where.append("s.work_date >= ?")
        params.append(date_from)
    if date_to:
        parse_date_str(date_to, field="班次日期至")
        where.append("s.work_date <= ?")
        params.append(date_to)
    if shift_date:
        parse_date_str(shift_date, field="班次日期")
        where.append("s.work_date = ?")
        params.append(shift_date)
    if shift_id is not None:
        where.append("o.shift_id = ?")
        params.append(shift_id)
    if platform_id is not None:
        where.append("o.platform_id = ?")
        params.append(platform_id)
    if status:
        if status not in ("settled", "unsettled"):
            raise ApiError(400, i18n.t("err.validation", detail="status"))
        where.append("o.received_minor IS NULL" if status == "unsettled" else "o.received_minor IS NOT NULL")
    if kw:
        where.append("(o.note LIKE ? ESCAPE '\\' OR p.name LIKE ? ESCAPE '\\')")
        escaped = "%" + escape_like(kw) + "%"
        params += [escaped, escaped]
    where_sql = " AND ".join(where)

    sort_col = SORT_KEYS.get(sort, SORT_KEYS["shift_date"])
    order = "ASC" if direction == "asc" else "DESC"

    total = conn.execute(f"SELECT COUNT(*) AS n {_BASE_FROM} WHERE {where_sql}", params).fetchone()["n"]
    cursor = conn.execute(
        f"{_BASE_SELECT} WHERE {where_sql} ORDER BY {sort_col} {order}, o.accepted_time {order}, o.id DESC"
        " LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return {"items": [_present(r) for r in db.rows(cursor)], "total": total, "limit": limit, "offset": offset}


def _shift_by_id(conn: sqlite3.Connection, shift_id: int) -> dict:
    found = db.one(
        conn.execute(
            "SELECT s.* FROM shifts s WHERE s.id = ? AND s.deleted_at IS NULL",
            (shift_id,),
        )
    )
    if found is None:
        raise ApiError(400, i18n.t("err.shift_missing", date=f"#{shift_id}"))
    return found


def _resolve_shift(conn: sqlite3.Connection, data: dict) -> dict:
    from . import shifts as shifts_service

    shift_id = data.get("shift_id")
    shift_date = data.get("shift_date")
    if shift_id is not None:
        if not isinstance(shift_id, int) or isinstance(shift_id, bool):
            raise ApiError(400, i18n.t("err.validation", detail="shift_id"))
        return _shift_by_id(conn, shift_id)
    if not shift_date:
        raise ApiError(400, i18n.t("err.shift_date_required"))
    parse_date_str(shift_date, field="班次日期")
    found = shifts_service.get_by_date(conn, shift_date)
    if found is None:
        raise ApiError(400, i18n.t("err.shift_missing", date=shift_date))
    return found


def _validate_platform(conn: sqlite3.Connection, platform_id: object, *, require_enabled: bool) -> dict:
    from . import platforms as platforms_service

    if not isinstance(platform_id, int) or isinstance(platform_id, bool):
        raise ApiError(400, i18n.t("err.platform_required"))
    row = platforms_service.find_live(conn, platform_id)
    if row is None:
        raise ApiError(400, i18n.t("err.platform_missing"))
    if require_enabled and not row["enabled"]:
        raise ApiError(400, i18n.t("err.platform_disabled", name=row["name"]))
    return row


def _validate_card(conn: sqlite3.Connection, card_id: object) -> int | None:
    if card_id is None:
        return None
    if not isinstance(card_id, int) or isinstance(card_id, bool):
        raise ApiError(400, i18n.t("err.card_missing"))
    row = db.one(conn.execute("SELECT id FROM cards WHERE id = ? AND deleted_at IS NULL", (card_id,)))
    if row is None:
        raise ApiError(400, i18n.t("err.card_missing"))
    return card_id


def _parse_money_fields(data: dict, *, decimals: int, require_amount: bool) -> tuple[int, int | None]:
    if require_amount or "amount" in data:
        if data.get("amount") is None:
            raise ApiError(400, i18n.t("err.amount_required", field="流水金额"))
        amount_minor = money.to_minor(money.parse_amount(data["amount"], decimals, field="流水金额"), decimals)
    else:
        amount_minor = -1  # caller merges with existing
    received = data.get("received_amount")
    received_minor = None
    if received is not None and received != "":
        received_minor = money.to_minor(money.parse_amount(received, decimals, field="到账金额"), decimals)
    return amount_minor, received_minor


def find_duplicates(
    conn: sqlite3.Connection, *, shift_id: int, platform_id: int, accepted_time: str, exclude_id: int | None
) -> list[dict]:
    sql = f"""
    SELECT o.id, o.accepted_time, o.amount_minor, s.work_date AS shift_date, p.name AS platform_name
    {_BASE_FROM} WHERE o.deleted_at IS NULL AND o.shift_id = ? AND o.platform_id = ? AND o.accepted_time = ?
    """
    params: list = [shift_id, platform_id, accepted_time]
    if exclude_id is not None:
        sql += " AND o.id != ?"
        params.append(exclude_id)
    rows = db.rows(conn.execute(sql, params))
    return [
        {
            "id": r["id"],
            "shift_date": r["shift_date"],
            "platform_name": r["platform_name"],
            "accepted_time": r["accepted_time"],
            "amount": format_minor(r["amount_minor"]),
        }
        for r in rows
    ]


def _conflict_detail(conflicts: list[dict]) -> str:
    first = conflicts[0]
    return f"#{first['id']} {first['shift_date']} {first['platform_name']} {first['accepted_time']} ¥{first['amount']}"


def _validate_new_order(conn: sqlite3.Connection, cfg, shift: dict, data: dict) -> dict:
    """Validate one to-be-created order against an already-resolved live shift.

    Shared by single create and whole-shift batch entry. Returns normalized
    column values without touching the database.
    """
    platform = _validate_platform(conn, data.get("platform_id"), require_enabled=True)
    card_id = _validate_card(conn, data.get("card_id"))

    if not data.get("accepted_time"):
        raise ApiError(400, i18n.t("err.accepted_required"))
    accepted = parse_time_str(data.get("accepted_time"), field="接单时间")
    completed_raw = data.get("completed_time")
    completed = parse_time_str(completed_raw, field="完成时间") if completed_raw not in (None, "") else None
    check_order_times(
        parse_time_str(shift["start_time"]), parse_time_str(shift["end_time"]), accepted, completed
    )

    amount_minor, received_minor = _parse_money_fields(data, decimals=cfg.currency_decimals, require_amount=True)

    note = data.get("note") or ""
    if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
        raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
    note = note.strip()

    return {
        "platform_id": platform["id"],
        "card_id": card_id,
        "accepted_time": data["accepted_time"],
        "completed_time": completed_raw or None,
        "amount_minor": amount_minor,
        "received_minor": received_minor,
        "note": note,
    }


_INSERT_SQL = (
    "INSERT INTO orders(shift_id, platform_id, card_id, accepted_time, completed_time,"
    " amount_minor, received_minor, note, created_at, updated_at)"
    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def create(
    conn: sqlite3.Connection, *, actor: dict | None, cfg, data: dict, ip: str = ""
) -> dict:
    shift = _resolve_shift(conn, data)
    values = _validate_new_order(conn, cfg, shift, data)

    conflicts = find_duplicates(
        conn,
        shift_id=shift["id"],
        platform_id=values["platform_id"],
        accepted_time=values["accepted_time"],
        exclude_id=None,
    )
    confirm = data.get("confirm_duplicate") is True
    if conflicts and not confirm:
        raise ApiError(409, i18n.t("err.order_duplicate", detail=_conflict_detail(conflicts)))

    now = utc_now_iso()
    try:
        with db.tx(conn):
            cursor = conn.execute(
                _INSERT_SQL,
                (shift["id"], values["platform_id"], values["card_id"], values["accepted_time"],
                 values["completed_time"], values["amount_minor"], values["received_minor"],
                 values["note"], now, now),
            )
            new_id = cursor.lastrowid
    except sqlite3.IntegrityError as exc:
        raise ApiError(400, i18n.t("err.conflict")) from exc

    after = get(conn, new_id)
    audit.record(conn, actor=actor, action="order.create", entity_type="order", entity_id=new_id,
                 after={**after, "confirm_duplicate": confirm}, ip=ip)
    return after


def create_batch(
    conn: sqlite3.Connection, *, actor: dict | None, cfg, shift_date: object,
    items: object, ip: str = "",
) -> dict:
    """Whole-shift batch entry: create many orders for one shift in a single
    transaction. All rows are validated first - any invalid row aborts the
    whole batch, so partial writes are impossible."""
    if not shift_date:
        raise ApiError(400, i18n.t("err.shift_date_required"))
    parse_date_str(shift_date, field="班次日期")

    from . import shifts as shifts_service

    shift = shifts_service.get_by_date(conn, shift_date)
    if shift is None:
        raise ApiError(400, i18n.t("err.shift_missing", date=shift_date))

    if not isinstance(items, list) or not items:
        raise ApiError(400, i18n.t("err.batch_empty"))
    if len(items) > BATCH_MAX_ITEMS:
        raise ApiError(400, i18n.t("err.batch_too_many", n=BATCH_MAX_ITEMS))

    validated: list[dict] = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ApiError(400, i18n.t("err.batch_row", n=idx,
                                       message=i18n.t("err.validation", detail="item")))
        try:
            values = _validate_new_order(conn, cfg, shift, item)
        except ApiError as exc:
            raise ApiError(400, i18n.t("err.batch_row", n=idx, message=exc.message)) from None
        values["_confirm"] = item.get("confirm_duplicate") is True
        validated.append(values)

    # In-batch conflicts (same platform + accepted time) are always rejected:
    # both rows are visible to the user, so there is nothing to confirm.
    seen: dict[tuple[int, str], int] = {}
    for idx, values in enumerate(validated, start=1):
        key = (values["platform_id"], values["accepted_time"])
        if key in seen:
            raise ApiError(400, i18n.t("err.batch_dup_rows", a=seen[key], b=idx))
        seen[key] = idx

    # Database duplicates keep the human-confirmation rule of single creates.
    for idx, values in enumerate(validated, start=1):
        conflicts = find_duplicates(
            conn,
            shift_id=shift["id"],
            platform_id=values["platform_id"],
            accepted_time=values["accepted_time"],
            exclude_id=None,
        )
        if conflicts and not values["_confirm"]:
            raise ApiError(409, i18n.t("err.batch_row_duplicate", n=idx,
                                       detail=_conflict_detail(conflicts)))

    now = utc_now_iso()
    new_ids: list[int] = []
    try:
        with db.tx(conn):
            for values in validated:
                cursor = conn.execute(
                    _INSERT_SQL,
                    (shift["id"], values["platform_id"], values["card_id"], values["accepted_time"],
                     values["completed_time"], values["amount_minor"], values["received_minor"],
                     values["note"], now, now),
                )
                new_ids.append(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ApiError(400, i18n.t("err.conflict")) from exc

    created = [get(conn, new_id) for new_id in new_ids]
    for order in created:
        audit.record(conn, actor=actor, action="order.create", entity_type="order",
                     entity_id=order["id"], after=order, ip=ip)
    return {"shift_date": shift_date, "created": len(created), "items": created}


def update(conn: sqlite3.Connection, *, actor: dict | None, cfg, order_id: int, fields: dict, ip: str = "") -> dict:
    row = _find_live(conn, order_id)

    shift_changed = "shift_id" in fields or "shift_date" in fields
    platform_changed = "platform_id" in fields
    accepted_changed = "accepted_time" in fields

    shift = _resolve_shift(conn, fields) if shift_changed else _shift_by_id(conn, row["shift_id"])
    platform_id = fields.get("platform_id", row["platform_id"])
    platform = _validate_platform(conn, platform_id, require_enabled=platform_changed)
    card_id = _validate_card(conn, fields.get("card_id", row["card_id"])) if "card_id" in fields else row["card_id"]

    accepted_raw = fields.get("accepted_time", row["accepted_time"])
    if not accepted_raw:
        raise ApiError(400, i18n.t("err.accepted_required"))
    completed_raw = fields.get("completed_time", row["completed_time"])
    if completed_raw == "":
        completed_raw = None
    completed = parse_time_str(completed_raw, field="完成时间") if completed_raw else None
    check_order_times(
        parse_time_str(shift["start_time"]), parse_time_str(shift["end_time"]),
        parse_time_str(accepted_raw, field="接单时间"), completed,
    )

    amount_minor, received_minor = _parse_money_fields(fields, decimals=cfg.currency_decimals, require_amount=False)
    if amount_minor == -1:
        amount_minor = row["amount_minor"]
    if "received_amount" not in fields:
        received_minor = row["received_minor"]

    note = row["note"]
    if "note" in fields:
        note = fields.get("note") or ""
        if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
            raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
        note = note.strip()

    if shift_changed or platform_changed or accepted_changed:
        conflicts = find_duplicates(
            conn,
            shift_id=shift["id"],
            platform_id=platform["id"],
            accepted_time=accepted_raw,
            exclude_id=order_id,
        )
        if conflicts and fields.get("confirm_duplicate") is not True:
            raise ApiError(409, i18n.t("err.order_duplicate", detail=_conflict_detail(conflicts)))

    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE orders SET shift_id = ?, platform_id = ?, card_id = ?, accepted_time = ?, completed_time = ?,"
            " amount_minor = ?, received_minor = ?, note = ?, updated_at = ? WHERE id = ?",
            (shift["id"], platform["id"], card_id, accepted_raw, completed_raw,
             amount_minor, received_minor, note, utc_now_iso(), order_id),
        )

    after = get(conn, order_id)
    audit.record(conn, actor=actor, action="order.update", entity_type="order", entity_id=order_id,
                 before=before, after=after, ip=ip)
    return after


def settle(conn: sqlite3.Connection, *, actor: dict | None, cfg, order_id: int, received_amount: object, ip: str = "") -> dict:
    """Backfill the received amount (marks the order as settled)."""
    if received_amount is None or received_amount == "":
        raise ApiError(400, i18n.t("err.amount_required", field="到账金额"))
    received_minor = money.to_minor(
        money.parse_amount(received_amount, cfg.currency_decimals, field="到账金额"), cfg.currency_decimals
    )
    row = _find_live(conn, order_id)
    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE orders SET received_minor = ?, updated_at = ? WHERE id = ?",
            (received_minor, utc_now_iso(), order_id),
        )
    after = get(conn, order_id)
    audit.record(conn, actor=actor, action="order.settle", entity_type="order", entity_id=order_id,
                 before=before, after=after, ip=ip)
    return after


def delete(conn: sqlite3.Connection, *, actor: dict | None, order_id: int, confirm: bool, ip: str = "") -> dict:
    if not confirm:
        raise ApiError(400, i18n.t("err.confirm_required"))
    row = _find_live(conn, order_id)
    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE orders SET deleted_at = ?, updated_at = ? WHERE id = ?", (utc_now_iso(), utc_now_iso(), order_id)
        )
    audit.record(conn, actor=actor, action="order.delete", entity_type="order", entity_id=order_id,
                 before=before, ip=ip)
    return {"deleted": True, "id": order_id}
