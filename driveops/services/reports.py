"""Report aggregates: monthly settlement, yearly breakdown, efficiency.

Everything is computed live from base data - no summary tables, no cached
numbers. Money math uses integer minor units and Decimal only (never float).
The formulas implemented here are exactly the ones documented in README
"统计口径" under 报表口径; no undocumented metric is invented.

Period conventions:
- Monthly figures scope orders to the shift's departure date (work_date) and
  expenses to their occurred date, matching the workbench definitions.
- A year is the union of its twelve calendar months, so year totals are the
  plain sum of the month rows.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .. import db, i18n
from ..errors import ApiError
from ..money import format_minor
from ..timeutil import month_range, parse_time_str, shift_span_minutes
from . import expenses as expenses_service
from . import shifts as shifts_service

MONTH_RE = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")
YEAR_RE = re.compile(r"\d{4}")
YEAR_MIN, YEAR_MAX = 2000, 2100

_ROUND_1 = Decimal("0.1")
_ROUND_2 = Decimal("0.01")


def _parse_month(month: object) -> tuple[str, str]:
    """Validate YYYY-MM and return the inclusive from/to ISO range."""
    if not isinstance(month, str) or not MONTH_RE.fullmatch(month.strip()):
        raise ApiError(400, i18n.t("err.reports_month_format"))
    text = month.strip()
    year, mon = int(text[:4]), int(text[5:7])
    if not (YEAR_MIN <= year <= YEAR_MAX):
        raise ApiError(400, i18n.t("err.reports_month_format"))
    return month_range(date(year, mon, 1))


def _parse_year(year: object) -> int:
    if isinstance(year, bool) or not isinstance(year, (str, int)):
        raise ApiError(400, i18n.t("err.reports_year_format"))
    text = str(year).strip()
    if not YEAR_RE.fullmatch(text):
        raise ApiError(400, i18n.t("err.reports_year_format"))
    value = int(text)
    if not (YEAR_MIN <= value <= YEAR_MAX):
        raise ApiError(400, i18n.t("err.reports_year_format"))
    return value


def _major(minor: int, decimals: int) -> Decimal:
    return Decimal(minor) / (Decimal(10) ** decimals)


def _hourly(received_minor: int, minutes: int, decimals: int) -> str | None:
    """时薪 = 到账合计 ÷ 在线小时数; None when there is no online time."""
    if minutes <= 0:
        return None
    hours = Decimal(minutes) / Decimal(60)
    return str((_major(received_minor, decimals) / hours).quantize(_ROUND_1, rounding=ROUND_HALF_UP))


def _order_totals(conn: sqlite3.Connection, date_from: str, date_to: str) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS order_count,"
        " COALESCE(SUM(o.amount_minor), 0) AS flow_minor,"
        " COALESCE(SUM(o.received_minor), 0) AS received_minor,"
        " COALESCE(SUM(CASE WHEN o.received_minor IS NULL THEN o.amount_minor ELSE 0 END), 0)"
        "   AS unsettled_flow_minor,"
        " SUM(CASE WHEN o.received_minor IS NULL THEN 1 ELSE 0 END) AS unsettled_count"
        " FROM orders o JOIN shifts s ON s.id = o.shift_id"
        " WHERE o.deleted_at IS NULL AND s.deleted_at IS NULL AND s.work_date >= ? AND s.work_date <= ?",
        (date_from, date_to),
    ).fetchone()
    return {
        "order_count": row["order_count"],
        "flow_minor": row["flow_minor"],
        "received_minor": row["received_minor"],
        "unsettled_flow_minor": row["unsettled_flow_minor"],
        "unsettled_count": row["unsettled_count"] or 0,
    }


def _shift_stats(conn: sqlite3.Connection, date_from: str, date_to: str) -> tuple[int, int]:
    """(live shift count, total online minutes) for an inclusive date range."""
    rows = db.rows(
        conn.execute(
            "SELECT start_time, end_time FROM shifts"
            " WHERE deleted_at IS NULL AND work_date >= ? AND work_date <= ?",
            (date_from, date_to),
        )
    )
    minutes = sum(
        shift_span_minutes(parse_time_str(r["start_time"]), parse_time_str(r["end_time"]))
        for r in rows
    )
    return len(rows), minutes


def monthly(conn: sqlite3.Connection, cfg, month: object) -> dict:
    """月度结算: month summary + per-platform + per-expense-category + shifts."""
    if month is None or month == "":
        month = cfg.today_local().strftime("%Y-%m")
    date_from, date_to = _parse_month(month)

    orders = _order_totals(conn, date_from, date_to)
    shift_count, minutes = _shift_stats(conn, date_from, date_to)
    expense_minor = expenses_service.sum_range(conn, date_from, date_to)
    decimals = cfg.currency_decimals

    summary = {
        "month": month,
        "shift_count": shift_count,
        "order_count": orders["order_count"],
        "minutes": minutes,
        "flow": format_minor(orders["flow_minor"], decimals),
        "received": format_minor(orders["received_minor"], decimals),
        "expenses": format_minor(expense_minor, decimals),
        "net": format_minor(orders["received_minor"] - expense_minor, decimals),
        "unsettled_count": orders["unsettled_count"],
        "unsettled_flow": format_minor(orders["unsettled_flow_minor"], decimals),
        "hourly": _hourly(orders["received_minor"], minutes, decimals),
    }

    platform_rows = db.rows(
        conn.execute(
            "SELECT o.platform_id, p.name AS platform_name, COUNT(*) AS order_count,"
            " COALESCE(SUM(o.amount_minor), 0) AS flow_minor,"
            " COALESCE(SUM(o.received_minor), 0) AS received_minor,"
            " SUM(CASE WHEN o.received_minor IS NULL THEN 1 ELSE 0 END) AS unsettled_count"
            " FROM orders o JOIN shifts s ON s.id = o.shift_id JOIN platforms p ON p.id = o.platform_id"
            " WHERE o.deleted_at IS NULL AND s.deleted_at IS NULL AND s.work_date >= ? AND s.work_date <= ?"
            " GROUP BY o.platform_id, p.name ORDER BY flow_minor DESC, o.platform_id",
            (date_from, date_to),
        )
    )
    by_platform = [
        {
            "platform_id": r["platform_id"],
            "platform_name": r["platform_name"],
            "order_count": r["order_count"],
            "flow": format_minor(r["flow_minor"], decimals),
            "received": format_minor(r["received_minor"], decimals),
            "unsettled_count": r["unsettled_count"] or 0,
        }
        for r in platform_rows
    ]

    category_rows = db.rows(
        conn.execute(
            "SELECT e.category_id, COALESCE(cat.name, '') AS category_name,"
            " COUNT(*) AS expense_count, COALESCE(SUM(e.amount_minor), 0) AS amount_minor"
            " FROM expenses e LEFT JOIN expense_categories cat ON cat.id = e.category_id"
            " WHERE e.deleted_at IS NULL AND e.occurred_date >= ? AND e.occurred_date <= ?"
            " GROUP BY e.category_id, category_name ORDER BY amount_minor DESC, e.category_id",
            (date_from, date_to),
        )
    )
    by_category = [
        {
            "category_id": r["category_id"],
            "category_name": r["category_name"],
            "expense_count": r["expense_count"],
            "amount": format_minor(r["amount_minor"], decimals),
        }
        for r in category_rows
    ]

    # Reuse the shift list service: same per-shift aggregates as the shifts page.
    shift_rows = shifts_service.list_shifts(
        conn, date_from=date_from, date_to=date_to, direction="asc", limit=31, offset=0
    )["items"]
    shift_detail = [
        {
            "work_date": s["work_date"],
            "start_time": s["start_time"],
            "end_time": s["end_time"],
            "duration_minutes": s["duration_minutes"],
            "order_count": s["order_count"],
            "flow": s["flow"],
            "received": s["received"],
            "unsettled_count": s["unsettled_count"],
        }
        for s in shift_rows
    ]

    return {
        "summary": summary,
        "by_platform": by_platform,
        "by_category": by_category,
        "shifts": shift_detail,
    }


def _year_month_rows(conn: sqlite3.Connection, year: int) -> list[dict]:
    """Raw per-month numbers (minor units / minutes / counts) for one year."""
    rows: list[dict] = []
    for mon in range(1, 13):
        date_from, date_to = month_range(date(year, mon, 1))
        orders = _order_totals(conn, date_from, date_to)
        shift_count, minutes = _shift_stats(conn, date_from, date_to)
        expense_minor = expenses_service.sum_range(conn, date_from, date_to)
        rows.append({
            "month": f"{year}-{mon:02d}",
            "shift_count": shift_count,
            "order_count": orders["order_count"],
            "minutes": minutes,
            "flow_minor": orders["flow_minor"],
            "received_minor": orders["received_minor"],
            "expense_minor": expense_minor,
        })
    return rows


def _sum_rows(rows: list[dict]) -> dict:
    """Year totals are the plain sum of the month rows (months partition the year)."""
    totals = {
        "shift_count": sum(r["shift_count"] for r in rows),
        "order_count": sum(r["order_count"] for r in rows),
        "minutes": sum(r["minutes"] for r in rows),
        "flow_minor": sum(r["flow_minor"] for r in rows),
        "received_minor": sum(r["received_minor"] for r in rows),
        "expense_minor": sum(r["expense_minor"] for r in rows),
    }
    totals["net_minor"] = totals["received_minor"] - totals["expense_minor"]
    return totals


def yearly(conn: sqlite3.Connection, cfg, year: object) -> dict:
    """年度汇总: money-focused month rows + year totals."""
    if year is None or year == "":
        year = cfg.today_local().year
    year = _parse_year(year)
    decimals = cfg.currency_decimals

    raw = _year_month_rows(conn, year)
    months = [
        {
            "month": r["month"],
            "shift_count": r["shift_count"],
            "order_count": r["order_count"],
            "minutes": r["minutes"],
            "flow": format_minor(r["flow_minor"], decimals),
            "received": format_minor(r["received_minor"], decimals),
            "expenses": format_minor(r["expense_minor"], decimals),
            "net": format_minor(r["received_minor"] - r["expense_minor"], decimals),
            "hourly": _hourly(r["received_minor"], r["minutes"], decimals),
        }
        for r in raw
    ]

    t = _sum_rows(raw)
    totals = {
        "shift_count": t["shift_count"],
        "order_count": t["order_count"],
        "minutes": t["minutes"],
        "flow": format_minor(t["flow_minor"], decimals),
        "received": format_minor(t["received_minor"], decimals),
        "expenses": format_minor(t["expense_minor"], decimals),
        "net": format_minor(t["net_minor"], decimals),
        "hourly": _hourly(t["received_minor"], t["minutes"], decimals),
    }
    return {"year": str(year), "months": months, "totals": totals}


def efficiency(conn: sqlite3.Connection, cfg, year: object) -> dict:
    """效率分析: per-month efficiency ratios + year totals.

    Ratios (documented in README 报表口径):
    - 班均单量 = 单量 ÷ 班次数
    - 单均在线分钟 = 在线时长 ÷ 单量
    - 单均到账 = 到账合计 ÷ 单量
    - 时薪 = 到账合计 ÷ 在线小时数
    Each is None while its denominator is zero.
    """
    if year is None or year == "":
        year = cfg.today_local().year
    year = _parse_year(year)
    decimals = cfg.currency_decimals

    def _ratios(order_count: int, shift_count: int, minutes: int, received_minor: int) -> dict:
        orders_per_shift = (
            str((Decimal(order_count) / Decimal(shift_count)).quantize(_ROUND_1, rounding=ROUND_HALF_UP))
            if shift_count > 0 else None
        )
        minutes_per_order = (
            str((Decimal(minutes) / Decimal(order_count)).quantize(_ROUND_1, rounding=ROUND_HALF_UP))
            if order_count > 0 else None
        )
        received_per_order = (
            str((_major(received_minor, decimals) / Decimal(order_count)).quantize(_ROUND_2, rounding=ROUND_HALF_UP))
            if order_count > 0 else None
        )
        return {
            "orders_per_shift": orders_per_shift,
            "minutes_per_order": minutes_per_order,
            "received_per_order": received_per_order,
            "hourly": _hourly(received_minor, minutes, decimals),
        }

    raw = _year_month_rows(conn, year)
    months = [
        {
            "month": r["month"],
            "shift_count": r["shift_count"],
            "order_count": r["order_count"],
            "minutes": r["minutes"],
            **_ratios(r["order_count"], r["shift_count"], r["minutes"], r["received_minor"]),
        }
        for r in raw
    ]

    t = _sum_rows(raw)
    totals = {
        "shift_count": t["shift_count"],
        "order_count": t["order_count"],
        "minutes": t["minutes"],
        **_ratios(t["order_count"], t["shift_count"], t["minutes"], t["received_minor"]),
    }
    return {"year": str(year), "months": months, "totals": totals}


def available_years(conn: sqlite3.Connection) -> list[str]:
    """Years that actually appear in shift or expense data, newest first."""
    rows = db.rows(
        conn.execute(
            "SELECT DISTINCT substr(work_date, 1, 4) AS y FROM shifts WHERE deleted_at IS NULL"
            " UNION"
            " SELECT DISTINCT substr(occurred_date, 1, 4) AS y FROM expenses WHERE deleted_at IS NULL"
            " ORDER BY y DESC"
        )
    )
    return [r["y"] for r in rows if r["y"]]
