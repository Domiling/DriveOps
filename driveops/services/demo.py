"""Neutral demo data seeding (evaluation only; never real business data).

Platform names, rates, cards and shifts here are generic placeholders that the
user can edit or delete. All dates are relative to "today" so the workbench
always shows a meaningful current month. Refuses to run on a database that
already contains business data.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from .. import db, i18n, money
from ..config import Config
from ..errors import ApiError
from ..timeutil import utc_now_iso
from . import expense_categories as expense_categories_service
from . import expenses as expenses_service
from . import platforms as platforms_service
from . import shifts as shifts_service
from . import orders as orders_service

# Neutral demo content - user-editable data, not code-level business rules.
_DEMO_PLATFORMS = [
    {"name": "平台A", "alias": "demo-a", "commission_rate": "10", "sort_order": 1, "remark": "演示数据，可编辑"},
    {"name": "平台B", "alias": "demo-b", "commission_rate": "8", "sort_order": 2, "remark": "演示数据，可编辑"},
    {"name": "平台C", "alias": "demo-c", "commission_rate": "0", "sort_order": 3, "remark": "无抽成平台示例"},
]
_DEMO_CARD_TYPES = [
    {"name": "免佣卡", "sort_order": 1},
    {"name": "折扣卡", "sort_order": 2},
]
_DEMO_SHIFTS = [  # (days_ago, start, end, note)
    (20, "18:30", "23:40", ""),
    (18, "19:00", "01:20", "跨午夜"),
    (15, "17:30", "22:10", ""),
    (6, "18:00", "00:30", ""),
    (4, "19:10", "01:50", "雨天单多"),
    (2, "18:40", "23:30", ""),
    (1, "17:50", "00:10", ""),
]
_DEMO_ORDERS = {  # days_ago -> [(platform_index, accepted, completed, amount, received_or_None)]
    20: [(0, "18:50", "19:30", "38.50", "34.65"), (1, "20:10", "20:50", "25.00", "23.00"),
         (2, "21:30", "22:10", "42.00", "42.00")],
    18: [(0, "19:20", "19:55", "56.00", "50.40"), (0, "21:00", "21:40", "45.50", "40.95"),
         (1, "22:30", "23:10", "33.00", None)],
    15: [(2, "17:50", "18:30", "28.00", "28.00"), (1, "19:00", "19:45", "51.20", None)],
    6:  [(0, "18:20", "19:00", "47.00", "42.30"), (0, "20:00", "20:45", "62.50", "56.25"),
         (1, "22:00", "22:40", "29.90", None), (2, "23:30", "00:10", "35.00", "35.00")],
    4:  [(0, "19:30", "20:10", "58.00", "52.20"), (1, "21:20", "22:00", "36.80", "33.86"),
         (0, "23:00", "23:45", "49.00", None)],
    2:  [(2, "19:00", "19:40", "31.00", "31.00"), (1, "20:30", "21:15", "44.40", None)],
    1:  [(0, "18:10", "18:50", "52.00", "46.80"), (0, "20:00", "20:40", "39.90", "35.91"),
         (1, "22:10", "22:50", "27.60", None)],
}
_DEMO_CARDS = [  # (platform_index, card_type_index, purchased_days_ago, expires_in_days, cost, usage_limit)
    (0, 0, 20, 10, "300.00", 20),
    (1, 1, 30, 40, "99.00", None),
]
_DEMO_EXPENSE_CATEGORIES = [
    {"name": "充电/油费", "sort_order": 1},
    {"name": "餐饮其他", "sort_order": 2},
]
_DEMO_EXPENSES = [  # (days_ago, category_index, amount)
    (20, 0, "15.00"),
    (6, 0, "18.50"),
    (2, 0, "12.00"),
    (1, 1, "20.00"),
]


def seed_demo_data(conn: sqlite3.Connection, cfg: Config, ip: str = "") -> dict:
    existing = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM platforms WHERE deleted_at IS NULL) AS p,"
        " (SELECT COUNT(*) FROM shifts WHERE deleted_at IS NULL) AS s,"
        " (SELECT COUNT(*) FROM orders WHERE deleted_at IS NULL) AS o"
    ).fetchone()
    if existing["p"] or existing["s"] or existing["o"]:
        raise ApiError(409, i18n.t("err.demo_refuse"))

    actor = {"id": None, "username": "demo-seed"}
    today = cfg.today_local()

    platform_rows = [platforms_service.create(conn, actor=actor, data=spec, ip=ip) for spec in _DEMO_PLATFORMS]

    now = utc_now_iso()
    card_type_ids: list[int] = []
    for spec in _DEMO_CARD_TYPES:
        cursor = conn.execute(
            "INSERT INTO card_types(name, enabled, sort_order, remark, created_at, updated_at)"
            " VALUES(?, 1, ?, '', ?, ?)",
            (spec["name"], spec["sort_order"], now, now),
        )
        card_type_ids.append(cursor.lastrowid)

    card_ids: list[int] = []
    for platform_idx, type_idx, bought_ago, expires_in, cost, usage_limit in _DEMO_CARDS:
        purchased = (today - timedelta(days=bought_ago)).isoformat()
        expires = (today + timedelta(days=expires_in)).isoformat()
        cost_minor = money.to_minor(money.parse_amount(cost, 2, field="卡成本"), 2)
        cursor = conn.execute(
            "INSERT INTO cards(platform_id, card_type_id, purchased_date, expires_date, cost_minor,"
            " usage_limit, note, created_at, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?, '演示数据，可编辑', ?, ?)",
            (platform_rows[platform_idx]["id"], card_type_ids[type_idx], purchased, expires, cost_minor,
             usage_limit, now, now),
        )
        card_ids.append(cursor.lastrowid)

    order_count = 0
    for days_ago, start, end, note in _DEMO_SHIFTS:
        work_date = (today - timedelta(days=days_ago)).isoformat()
        shift = shifts_service.create(
            conn, actor=actor,
            data={"work_date": work_date, "start_time": start, "end_time": end, "note": note},
            ip=ip,
        )
        for platform_idx, accepted, completed, amount, received in _DEMO_ORDERS.get(days_ago, []):
            orders_service.create(
                conn, actor=actor, cfg=cfg,
                data={
                    "shift_date": work_date,
                    "platform_id": platform_rows[platform_idx]["id"],
                    "accepted_time": accepted,
                    "completed_time": completed,
                    "amount": amount,
                    "received_amount": received,
                    "card_id": card_ids[0] if platform_idx == 0 else None,
                    "note": "",
                },
                ip=ip,
            )
            order_count += 1

    category_ids = []
    for spec in _DEMO_EXPENSE_CATEGORIES:
        category = expense_categories_service.create(
            conn, actor=actor,
            data={"name": spec["name"], "sort_order": spec["sort_order"], "remark": "演示数据，可编辑"},
            ip=ip,
        )
        category_ids.append(category["id"])

    for days_ago, category_idx, amount in _DEMO_EXPENSES:
        expenses_service.create(
            conn, actor=actor, cfg=cfg,
            data={
                "category_id": category_ids[category_idx],
                "occurred_date": (today - timedelta(days=days_ago)).isoformat(),
                "amount": amount,
                "note": "演示数据，可编辑",
            },
            ip=ip,
        )

    db.set_setting(conn, "demo_data", "1")
    db.set_setting(conn, "demo_seeded_at", now)

    return {
        "platforms": len(platform_rows),
        "cards": len(card_ids),
        "expense_categories": len(_DEMO_EXPENSE_CATEGORIES),
        "expenses": len(_DEMO_EXPENSES),
        "shifts": len(_DEMO_SHIFTS),
        "orders": order_count,
    }
