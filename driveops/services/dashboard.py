"""Workbench (dashboard) aggregates.

Everything is computed live from base data - no summary tables, no cached
numbers. Money math uses integer minor units only (never float). M1 metric
definitions (documented in README "统计口径"):
- 在线时长: sum of shift durations (departure -> arrival, midnight-aware).
- 时薪: current-month received total / current-month online hours.
- Expenses are a M2 module; once available they join the net-income formula.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal, ROUND_HALF_UP

from .. import db
from ..money import format_minor
from ..timeutil import month_range, parse_time_str, shift_span_minutes
from . import orders as orders_service
from . import shifts as shifts_service


def _sum_durations(conn: sqlite3.Connection, date_from: str, date_to: str) -> int:
    rows = db.rows(
        conn.execute(
            "SELECT start_time, end_time FROM shifts WHERE deleted_at IS NULL AND work_date >= ? AND work_date <= ?",
            (date_from, date_to),
        )
    )
    total = 0
    for row in rows:
        total += shift_span_minutes(parse_time_str(row["start_time"]), parse_time_str(row["end_time"]))
    return total


def _month_order_totals(conn: sqlite3.Connection, date_from: str, date_to: str) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS order_count,"
        " COALESCE(SUM(o.amount_minor), 0) AS flow_minor,"
        " COALESCE(SUM(o.received_minor), 0) AS received_minor"
        " FROM orders o JOIN shifts s ON s.id = o.shift_id"
        " WHERE o.deleted_at IS NULL AND s.deleted_at IS NULL AND s.work_date >= ? AND s.work_date <= ?",
        (date_from, date_to),
    ).fetchone()
    return {
        "order_count": row["order_count"],
        "flow_minor": row["flow_minor"],
        "received_minor": row["received_minor"],
    }


def workbench(conn: sqlite3.Connection, cfg) -> dict:
    today = cfg.today_local()
    month_from, month_to = month_range(today)

    month_shift_count = conn.execute(
        "SELECT COUNT(*) AS n FROM shifts WHERE deleted_at IS NULL AND work_date >= ? AND work_date <= ?",
        (month_from, month_to),
    ).fetchone()["n"]

    totals = _month_order_totals(conn, month_from, month_to)
    total_minutes = _sum_durations(conn, month_from, month_to)

    # hourly rate = received total / online hours, computed in Decimal
    hourly: str | None = None
    if total_minutes > 0:
        received_major = Decimal(totals["received_minor"]) / (Decimal(10) ** cfg.currency_decimals)
        hours = Decimal(total_minutes) / Decimal(60)
        hourly = str((received_major / hours).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    unsettled_all = conn.execute(
        "SELECT COUNT(*) AS n FROM orders WHERE deleted_at IS NULL AND received_minor IS NULL"
    ).fetchone()["n"]

    recent = shifts_service.list_shifts(conn, limit=5, offset=0)

    demo_active = db.get_setting(conn, "demo_data") == "1"

    return {
        "month_label": month_from[:7],
        "month_shifts": month_shift_count,
        "month_orders": totals["order_count"],
        "month_minutes": total_minutes,
        "month_flow": format_minor(totals["flow_minor"], cfg.currency_decimals),
        "month_received": format_minor(totals["received_minor"], cfg.currency_decimals),
        "month_hourly": hourly,
        "unsettled_all": unsettled_all,
        "recent_shifts": recent["items"],
        "demo_active": demo_active,
        "currency_symbol": cfg.currency_symbol,
    }
