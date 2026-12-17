"""免佣卡管理（M2）。

卡从某个平台购入，归属可选的卡类型与折扣档，可被订单引用
（orders.card_id）。规则：
- 所有被引用的字典/平台必须是存活行；已停用的字典与平台不能用于新建卡
  （历史数据保留其关联）。
- 强制 expires_date >= purchased_date，并给出明确的错误信息
  （schema 的 CHECK 只是兜底）。
- 删除卡是软删除；引用它的订单保留关联，其标签仍可解析（与平台同规则）。
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from .. import audit, db, i18n, money
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import parse_date_str, utc_now_iso

NOTE_MAX = 200
BENEFIT_DECIMALS = 2  # 卡页收益区块统一按两位小数展示（与卡片成本一致）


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


def _benefit(conn: sqlite3.Connection, card_id: int, cost_minor: int) -> dict | None:
    """本卡收益估算（口径见 README「统计口径」）。

    只统计存活且**已结清**的挂卡订单（received_minor 非空）：
    - 应得佣金 = Σ(流水金额 × 该单所属平台的抽成率)；
    - 实付佣金 = Σ(流水金额 − 到账金额)；
    - 省下 = 应得 − 实付；回本进度 = 省下 ÷ 卡成本（卡成本为 0 时为 None）。
    挂卡订单为空或没有已结清订单时返回 None。全程 Decimal / 整数运算，
    绝不使用 float。
    """
    rows = db.rows(
        conn.execute(
            "SELECT o.amount_minor, o.received_minor, p.commission_rate"
            " FROM orders o JOIN platforms p ON p.id = o.platform_id"
            " WHERE o.card_id = ? AND o.deleted_at IS NULL AND o.received_minor IS NOT NULL",
            (card_id,),
        )
    )
    if not rows:
        return None

    expected = Decimal(0)
    for r in rows:
        expected += Decimal(r["amount_minor"]) * Decimal(r["commission_rate"]) / Decimal(100)
    expected_minor = int(expected.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    paid_minor = sum(r["amount_minor"] - r["received_minor"] for r in rows)
    saved_minor = expected_minor - paid_minor
    payback = None
    if cost_minor > 0:
        pct = (Decimal(saved_minor) / Decimal(cost_minor) * 100).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        payback = f"{pct}%"
    return {
        "order_count": len(rows),
        "expected_commission": format_minor(expected_minor, BENEFIT_DECIMALS),
        "paid_commission": format_minor(paid_minor, BENEFIT_DECIMALS),
        "saved": format_minor(saved_minor, BENEFIT_DECIMALS),
        "payback": payback,
    }


def get(conn: sqlite3.Connection, card_id: int) -> dict:
    row = _find_live(conn, card_id)
    data = _present(row)
    data["benefit"] = _benefit(conn, card_id, row["cost_minor"])
    return data


def list_cards(
    conn: sqlite3.Connection,
    *,
    today: date,
    platform_id: int | None = None,
    card_type_id: int | None = None,
    status: str | None = None,  # active | expired（由 expires_date 与 today 推导）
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
    """今天起 `warn_days` 天内到期的卡（含今天到期，不含已过期）。

    按到期日期升序排列，最紧急的卡排在最前；已过期卡不再占用工作台提醒。
    """
    start = today.isoformat()
    until = (today + timedelta(days=warn_days)).isoformat()
    rows = db.rows(
        conn.execute(
            f"""
            SELECT c.id, c.expires_date, p.name AS platform_name, ct.name AS card_type_name
            {_BASE_FROM}
            WHERE c.deleted_at IS NULL AND c.expires_date >= ? AND c.expires_date <= ?
            ORDER BY c.expires_date ASC, c.id ASC
            LIMIT ?
            """,
            (start, until, limit),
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
    """供订单表单下拉框使用的简版卡列表。"""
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


def sum_cost_range(conn: sqlite3.Connection, date_from: str, date_to: str) -> int:
    """指定含首尾日期范围内的免佣卡成本合计（按购买日期归属，仅存活卡）。

    供工作台与报表的净入口径使用；与报表服务的口径保持一致。
    """
    row = conn.execute(
        "SELECT COALESCE(SUM(cost_minor), 0) AS n FROM cards"
        " WHERE deleted_at IS NULL AND purchased_date >= ? AND purchased_date <= ?",
        (date_from, date_to),
    ).fetchone()
    return row["n"]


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
    """把 cost / usage_limit / note 从 `data` 合并到 `base`（行值）之上。"""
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
