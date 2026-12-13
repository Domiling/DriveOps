"""Workbench statistics tests (metric definitions verified against base data)."""

from __future__ import annotations

from datetime import timedelta

from driveops import db
from driveops.services.dashboard import workbench
from driveops.services.demo import seed_demo_data
from tests.conftest import make_order, make_platform, make_shift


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


def test_demo_seed_and_refusal(client, cfg, authed):
    conn = db.connect(cfg)
    summary = seed_demo_data(conn, cfg)
    assert summary["platforms"] == 3
    assert summary["shifts"] == 7
    assert summary["orders"] > 10

    data = workbench(conn, cfg)
    assert data["month_orders"] > 0
    assert data["month_flow"] != "0.00"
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
    assert data["recent_shifts"] == []
