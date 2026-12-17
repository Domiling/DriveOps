"""工作台统计测试（指标口径基于基础数据核验）。"""

from __future__ import annotations

from datetime import date, timedelta

from driveops import db
from driveops.services import reports as reports_service
from driveops.services.dashboard import workbench
from driveops.services.demo import seed_demo_data
from tests.conftest import (make_expense, make_expense_category, make_card, make_order,
                            make_platform, make_shift)


def test_workbench_metric_math(client, cfg, authed):
    """1 个班次 18:00->02:00（480 分钟）；到账 100.00+100.00；未结算 50.00。"""
    platform = make_platform(client, authed, name="统计平台")
    shift = make_shift(client, authed, cfg.today_local().isoformat(), start="18:00", end="02:00")
    assert shift["duration_minutes"] == 480

    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="19:00",
               completed_time="19:30", amount="100.00", received_amount="100.00")
    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="20:00",
               completed_time="20:30", amount="100.00", received_amount="100.00")
    make_order(client, authed, shift["work_date"], platform["id"], accepted_time="21:00",
               completed_time="21:30", amount="50.00")  # 未结算

    data = workbench(db.connect(cfg), cfg)
    assert data["month_orders"] == 3
    assert data["month_shifts"] >= 1
    assert data["month_flow"] == "250.00"
    assert data["month_received"] == "200.00"
    # 时薪 = 到账 200.00 / 8.0h = 25.0
    assert data["month_hourly"] == "25.0"
    assert data["unsettled_all"] == 1
    # 尚无支出 -> 净收入等于到账
    assert data["month_expenses"] == "0.00"
    assert data["month_net"] == "200.00"


def test_workbench_expenses_and_net(client, cfg, authed):
    platform = make_platform(client, authed)
    shift = make_shift(client, authed, cfg.today_local().isoformat())
    make_order(client, authed, shift["work_date"], platform["id"], received_amount="80.00")

    category = make_expense_category(client, authed)
    make_expense(client, authed, category["id"], cfg.today_local().isoformat(), amount="18.50")
    # 在本月窗口之外 -> 不应计入 month_expenses
    first_of_month = cfg.today_local().replace(day=1)
    make_expense(client, authed, category["id"], (first_of_month - timedelta(days=1)).isoformat(),
                 amount="99.00")

    data = workbench(db.connect(cfg), cfg)
    assert data["month_expenses"] == "18.50"
    assert data["month_net"] == "61.50"  # 80.00 - 18.50


def test_workbench_card_cost_and_net(client, cfg, authed):
    """净入 = 到账 − 支出 − 卡成本；卡成本按购买日期归属本月窗口。"""
    from datetime import timedelta

    platform = make_platform(client, authed)
    shift = make_shift(client, authed, cfg.today_local().isoformat())
    make_order(client, authed, shift["work_date"], platform["id"], received_amount="100.00")

    today = cfg.today_local().isoformat()
    make_card(client, authed, platform["id"], today, today, cost="298.00")
    # 下个月才购买的卡不计入本月
    first_of_next = (cfg.today_local().replace(day=28) + timedelta(days=7)).replace(day=1).isoformat()
    make_card(client, authed, platform["id"], first_of_next, first_of_next, cost="9.00")

    data = workbench(db.connect(cfg), cfg)
    assert data["month_card_cost"] == "298.00"
    assert data["month_net"] == "-198.00"  # 100.00 - 0 - 298.00


def test_workbench_expiring_cards(client, cfg, authed):
    conn = db.connect(cfg)
    try:
        data = workbench(conn, cfg)
        assert data["card_warn_days"] == 30  # 文档中的默认值
    finally:
        conn.close()

    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=10)).isoformat())  # 在 30 天窗口内
    make_card(client, authed, platform["id"], (today - timedelta(days=10)).isoformat(),
              (today + timedelta(days=40)).isoformat())  # 在窗口外
    make_card(client, authed, platform["id"], (today - timedelta(days=40)).isoformat(),
              (today - timedelta(days=1)).isoformat())   # 已过期
    make_card(client, authed, platform["id"], today.isoformat(),
              today.isoformat())                          # 今天到期（仍应提醒）

    data = workbench(db.connect(cfg), cfg)
    assert len(data["expiring_cards"]) == 2
    # 今天到期排最先，已过期卡不再进入工作台提醒
    assert [card["days_left"] for card in data["expiring_cards"]] == [0, 10]
    assert all(card["days_left"] >= 0 for card in data["expiring_cards"])

    # 预警窗口由 app_settings 数据推导
    conn = db.connect(cfg)
    try:
        db.set_setting(conn, "card_expiry_warn_days", "7")
        data = workbench(conn, cfg)
        assert data["card_warn_days"] == 7
        # 10 天后到期的卡已超出窗口；已过期卡始终不提醒；今天到期的仍在窗口内
        assert len(data["expiring_cards"]) == 1
        assert data["expiring_cards"][0]["days_left"] == 0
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

    # 向已有业务数据的数据库导入演示数据必须被拒绝
    from driveops.errors import ApiError
    try:
        seed_demo_data(conn, cfg)
        raise AssertionError("expected ApiError")
    except ApiError:
        pass
    finally:
        conn.close()


def test_workbench_trend_series_and_cross_year(client, cfg, authed):
    """近 N 个月净入趋势：含本月向前 N 个自然月，跨年自动回退。"""
    assert reports_service._recent_month_points(date(2026, 2, 15), 6) == [
        (2025, 9), (2025, 10), (2025, 11), (2025, 12), (2026, 1), (2026, 2),
    ]
    assert reports_service._recent_month_points(date(2026, 2, 15), 0) == []

    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_shift(client, authed, today.isoformat())
    make_order(client, authed, today.isoformat(), platform["id"], received_amount="80.00")
    category = make_expense_category(client, authed)
    make_expense(client, authed, category["id"], today.isoformat(), amount="18.50")
    # 上一个月的一笔支出进入趋势的倒数第二个点
    prev_month_day = (today.replace(day=1) - timedelta(days=1)).isoformat()
    make_expense(client, authed, category["id"], prev_month_day, amount="10.00")

    data = workbench(db.connect(cfg), cfg)
    assert data["trend_months"] == 6
    months = [row["month"] for row in data["trend"]]
    assert len(months) == 6
    assert months == sorted(months)
    assert months[-1] == today.strftime("%Y-%m")
    assert data["trend"][-1]["net"] == data["month_net"] == "61.50"
    assert data["trend"][-2]["net"] == "-10.00"
    assert all(row["net"] == "0.00" for row in data["trend"][:-2])


def test_workbench_trend_large_amount_keeps_minor_and_display(client, cfg, authed):
    platform = make_platform(client, authed)
    today = cfg.today_local()
    make_shift(client, authed, today.isoformat())
    make_order(client, authed, today.isoformat(), platform["id"],
               received_amount="2750.43")

    data = workbench(db.connect(cfg), cfg)
    last = data["trend"][-1]
    assert last["net"] == "2,750.43"
    assert last["net_minor"] == 275043


def test_workbench_on_empty_database(client, cfg, authed):
    data = workbench(db.connect(cfg), cfg)
    assert data["month_orders"] == 0
    assert data["month_flow"] == "0.00"
    assert data["month_hourly"] is None
    assert data["month_expenses"] == "0.00"
    assert data["month_net"] == "0.00"
    assert data["expiring_cards"] == []
    assert data["recent_shifts"] == []
    assert len(data["trend"]) == 6
    assert all(row["net"] == "0.00" for row in data["trend"])
