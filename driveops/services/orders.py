"""订单 CRUD：重复检测、整班批量录入与到账结算。

业务规则（见 README）：
- 订单必须引用存活的班次与平台。
- 已停用平台不能用于新建订单或重新指派平台；历史订单无论哪种情况都保留其关联。
- 订单状态由数据推导：received_amount IS NULL 即为"未结算"。
- 重复检测：同一班次 + 平台 + 接单时间 + 流水金额。除非调用方明确确认
  （人工确认），否则返回带明细的 409。
- 整班批量录入：先校验全部行，任何一行无效即中止整批，因此一个班次的订单
  在一个事务里全有或全无地写入。批内冲突（同平台 + 同接单时间）一律拒绝，
  因为两行对用户均可见。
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
        "rebate_amount": None if row["rebate_minor"] is None else format_minor(row["rebate_minor"]),
        "platform_fee_amount": (
            None if row["platform_fee_minor"] is None else format_minor(row["platform_fee_minor"])
        ),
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
    hour: int | None = None,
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
    if hour is not None:
        # 接单小时筛选：与月报「按时段分布」同口径（按 accepted_time 前两位小时归档）
        if isinstance(hour, bool) or not isinstance(hour, int) or not (0 <= hour <= 23):
            raise ApiError(400, i18n.t("err.validation", detail="hour"))
        where.append("substr(o.accepted_time, 1, 2) = ?")
        params.append(f"{hour:02d}")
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
        amount_minor = -1  # 由调用方与既有值合并
    received = data.get("received_amount")
    received_minor = None
    if received is not None and received != "":
        received_minor = money.to_minor(money.parse_amount(received, decimals, field="到账金额"), decimals)
    return amount_minor, received_minor


def _parse_optional_money(data: dict, key: str, *, decimals: int, field: str) -> int | None:
    """解析可空金额字段；缺省 / 空串 / null 统一为 None（不设置或清空）。"""
    value = data.get(key)
    if value is None or value == "":
        return None
    return money.to_minor(money.parse_amount(value, decimals, field=field), decimals)


def find_duplicates(
    conn: sqlite3.Connection, *, shift_id: int, platform_id: int, accepted_time: str,
    amount_minor: int, exclude_id: int | None
) -> list[dict]:
    """重复判定键：班次 + 平台 + 接单时间 + 流水金额。

    同一分钟内同平台的两笔不同金额订单是真实场景（快车/拼车等），不应误判；
    四要素全部相同才视为疑似重复。
    """
    sql = f"""
    SELECT o.id, o.accepted_time, o.amount_minor, s.work_date AS shift_date, p.name AS platform_name
    {_BASE_FROM} WHERE o.deleted_at IS NULL AND o.shift_id = ? AND o.platform_id = ? AND o.accepted_time = ?
    AND o.amount_minor = ?
    """
    params: list = [shift_id, platform_id, accepted_time, amount_minor]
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
    """对照一个已解析的存活班次校验一条待创建订单。

    供单笔创建与整班批量录入共用。返回归一化后的列值，不触碰数据库。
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
    rebate_minor = _parse_optional_money(data, "rebate_amount", decimals=cfg.currency_decimals, field="返利金额")
    platform_fee_minor = _parse_optional_money(
        data, "platform_fee_amount", decimals=cfg.currency_decimals, field="单笔抽成"
    )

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
        "rebate_minor": rebate_minor,
        "platform_fee_minor": platform_fee_minor,
        "note": note,
    }


_INSERT_SQL = (
    "INSERT INTO orders(shift_id, platform_id, card_id, accepted_time, completed_time,"
    " amount_minor, received_minor, rebate_minor, platform_fee_minor, note, created_at, updated_at)"
    " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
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
        amount_minor=values["amount_minor"],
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
                 values["rebate_minor"], values["platform_fee_minor"],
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
    """整班批量录入：在一个事务里为一个班次创建多条订单。先校验全部行，
    任何一行无效即中止整批，因此不可能出现部分写入。"""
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

    # 批内冲突（同平台 + 同接单时间 + 同金额）一律拒绝：
    # 两行对用户均可见且无法区分，不存在需要确认的情形。
    seen: dict[tuple[int, str, int], int] = {}
    for idx, values in enumerate(validated, start=1):
        key = (values["platform_id"], values["accepted_time"], values["amount_minor"])
        if key in seen:
            raise ApiError(400, i18n.t("err.batch_dup_rows", a=seen[key], b=idx))
        seen[key] = idx

    # 数据库中已存在的重复项沿用单笔创建的人工确认规则。
    for idx, values in enumerate(validated, start=1):
        conflicts = find_duplicates(
            conn,
            shift_id=shift["id"],
            platform_id=values["platform_id"],
            accepted_time=values["accepted_time"],
            amount_minor=values["amount_minor"],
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
                     values["rebate_minor"], values["platform_fee_minor"],
                     values["note"], now, now),
                )
                new_ids.append(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ApiError(400, i18n.t("err.conflict")) from exc

    created = [get(conn, new_id) for new_id in new_ids]
    for order, values in zip(created, validated):
        # 审计里保留「是否人工确认重复」，便于事后区分真确认与误写。
        audit.record(conn, actor=actor, action="order.create", entity_type="order",
                     entity_id=order["id"], after={**order, "confirm_duplicate": values["_confirm"]}, ip=ip)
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

    # 返利 / 单笔抽成：出现在 fields 中即生效（null / 空串表示清空）。
    if "rebate_amount" in fields:
        rebate_minor = _parse_optional_money(fields, "rebate_amount", decimals=cfg.currency_decimals, field="返利金额")
    else:
        rebate_minor = row["rebate_minor"]
    if "platform_fee_amount" in fields:
        platform_fee_minor = _parse_optional_money(
            fields, "platform_fee_amount", decimals=cfg.currency_decimals, field="单笔抽成"
        )
    else:
        platform_fee_minor = row["platform_fee_minor"]

    note = row["note"]
    if "note" in fields:
        note = fields.get("note") or ""
        if not isinstance(note, str) or len(note.strip()) > NOTE_MAX:
            raise ApiError(400, i18n.t("err.field_too_long", field="备注", n=NOTE_MAX))
        note = note.strip()

    if shift_changed or platform_changed or accepted_changed or "amount" in fields:
        conflicts = find_duplicates(
            conn,
            shift_id=shift["id"],
            platform_id=platform["id"],
            accepted_time=accepted_raw,
            amount_minor=amount_minor,
            exclude_id=order_id,
        )
        if conflicts and fields.get("confirm_duplicate") is not True:
            raise ApiError(409, i18n.t("err.order_duplicate", detail=_conflict_detail(conflicts)))

    before = _present(row)
    with db.tx(conn):
        conn.execute(
            "UPDATE orders SET shift_id = ?, platform_id = ?, card_id = ?, accepted_time = ?, completed_time = ?,"
            " amount_minor = ?, received_minor = ?, rebate_minor = ?, platform_fee_minor = ?, note = ?,"
            " updated_at = ? WHERE id = ?",
            (shift["id"], platform["id"], card_id, accepted_raw, completed_raw,
             amount_minor, received_minor, rebate_minor, platform_fee_minor, note,
             utc_now_iso(), order_id),
        )

    after = get(conn, order_id)
    audit.record(conn, actor=actor, action="order.update", entity_type="order", entity_id=order_id,
                 before=before, after=after, ip=ip)
    return after


def settle(conn: sqlite3.Connection, *, actor: dict | None, cfg, order_id: int, received_amount: object, ip: str = "") -> dict:
    """回填到账金额（订单随即标记为已结算）。"""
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
