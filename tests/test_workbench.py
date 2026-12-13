"""Workbench statistics tests (metric definitions verified against base data)."""

from __future__ import annotations

from datetime import timedelta

from driveops import db
from driveops.services.dashboard import workbench
from driveops.services.demo import seed_demo_data
from tests.conftest import (make_expense, make_expense_category, make_card, make_order,
                            make_platform, make_shift)


def test_workbench_metric_math(client, cfg, authed):
    """1 shift 18:00->02:00 (480min); received 100.00+100.00; unsettled 50.00."""
    platform = make_platform(client, authed, name="统计平台")
    shift = make_shift(client, authed, cfg.today_local().isoformat(), start="18:00", end="02:00")
    assert shift["duration_minutes"] == 480

    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="19:00",
               completed_time="19:30", amount="100.00", received_amount="100.00")
    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="20:00",
               completed_time="20:30", amount="100.00", received_amount="100.00")
    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="21:00",
               completed_time="21:30", amount="50.00")  # unsettled

    data = workbench(db.connect(cfg), cfg)
    assert data["month_orders"] == 3
    assert data["month_shifts"] >= 1
    assert data["month_flow"] == "250.00"
    assert data["month_received"] == "200.00"
    # hourly = received 200.00 / 8.0h = 25.0
    assert data["month_hourly"] == "25.0"
    assert data["unsettled_all"] == 1
    # no expenses yet -> net equals received
    assert data["month_expenses"] == "0.00"
    assert data["month_net"] == "200.00"


def test_workbench_expenses_and_net(client, cfg, authed):
    platform = make_platform(client, authed)
    shift = make_shift(client, authed, cfg.today_local().isoformat())
    make_order(client, authed, shift["work_date"], platform["id"], received_amount="80.00")

    category = make_expense_category(client, authed)
    make_expense(client, authed, category["id"], cfg.today_local().isoformat(), amount="18.50")
    # outside the month window -> must not count into month_expenses
    first_of_month = cfg.today_local().replace(day=1)
    make_expense(client, authed, category["id"], (first_of_month - timedelta(days=1)).isoformat(),
                 amount="99.00")

    data = workbench(db.connect(cfg), cfg)
    assert data["month_expenses"] == "18.50"
    assert data["month_net"] == "61.50"  # 80.00 - 18.50


def test_workbench_expiring_cards(client, cfg, authed):
    conn = db.connect(cfg)
    try:
        data = workbench(conn, cfg)
        assert data["card_warn_days"] == 30  # documented default
    finally:
        conn.close()

    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=10)).isoformat())  # inside the 30-day window
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=40)).isoformat())  # outside
    make_card(client, authed, platform["id"], (today - timedelta(days=40)).isoformat(),
              (today - timedelta(days=1)).isoformat())   # already expired but live

    data = workbench(db.connect(cfg), cfg)
    labels = [card["id"] for card in data["expiring_cards"]]
    assert len(labels) == 2
    # most urgent (already expired) first
    assert data["expiring_cards"][0]["days_left"] == -1

    # the warn window is data-derived via app_settings
    conn = db.connect(cfg)
    try:
        db.set_setting(conn, "card_expiry_warn_days", "7")
        data = workbench(conn, cfg)
        assert data["card_warn_days"] == 7
        # the 10-day card falls outside the window; the already-expired one stays
        assert len(data["expiring_cards"]) == 1
        assert data["expiring_cards"][0]["days_left"] == -1
    finally:
        conn.close()


def test_demo_seed_and_refusal(client, cfg, authed):
    conn = db.connect(cfg)
    summary = seed_demo_data(conn, cfg)
    assert summary["platforms"] == 3
    assert summary["shifts"] == 7
    assert summary["orders"] > 10
    assert summary["expenses"] > 0

    data = workbench(conn, cfg)
    assert data["month_orders"] > 0
    assert data["month_flow"] != "0.00"
    assert data["month_expenses"] != "0.00"
    assert data["demo_active"] is True

    # seeding into a database with business data must be refused
    from driveops.errors import ApiError
    try:
        seed_demo_data(conn, cfg)
        raise AssertionError("expected ApiError")
    except ApiError:
        pass
    finally:
        conn.close()


def test_workbench_on_empty_database(client, cfg, authed):
    data = workbench(db.connect(cfg), cfg)
    assert data["month_orders"] == 0
    assert data["month_flow"] == "0.00"
    assert data["month_hourly"] is None
    assert data["month_expenses"] == "0.00"
    assert data["month_net"] == "0.00"
    assert data["expiring_cards"] == []
    assert data["recent_shifts"] == []
