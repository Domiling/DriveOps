"""报表聚合测试：月度结算、年度汇总、效率分析。

指标口径即 README 统计口径 中文档化的定义；测试固定了具体计算
（包括跨午夜班次、未结算订单，以及排除软删除行）。
"""

from __future__ import annotations

from decimal import Decimal

from tests.conftest import (make_card, make_expense, make_expense_category, make_order,
                            make_platform, make_shift)


def _seed_month(client, authed) -> dict:
    """一个跨午夜班次含 3 笔订单（2 笔已结算）+ 2 笔支出。"""
    platform_a = make_platform(client, authed, name="报表平台A")
    platform_b = make_platform(client, authed, name="报表平台B")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")  # 6h
    make_order(client, authed, "2026-03-05", platform_a["id"],
               accepted_time="20:30", amount="50.00", received_amount="45.00")
    make_order(client, authed, "2026-03-05", platform_b["id"],
               accepted_time="22:00", amount="30.00", received_amount="30.00")
    make_order(client, authed, "2026-03-05", platform_a["id"],
               accepted_time="23:30", amount="20.00")  # 未结算

    cat_fuel = make_expense_category(client, authed, name="油费")
    cat_food = make_expense_category(client, authed, name="餐费")
    make_expense(client, authed, cat_fuel["id"], "2026-03-06", amount="100.00")
    make_expense(client, authed, cat_food["id"], "2026-03-07", amount="25.50")
    return {"a": platform_a, "b": platform_b, "fuel": cat_fuel, "food": cat_food}


def test_monthly_report_math(client, authed):
    ctx = _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]

    summary = data["summary"]
    assert summary["month"] == "2026-03"
    assert summary["shift_count"] == 1
    assert summary["order_count"] == 3
    assert summary["minutes"] == 360  # 20:00 -> 02:00 跨午夜
    assert summary["flow"] == "100.00"
    assert summary["received"] == "75.00"
    assert summary["expenses"] == "125.50"
    assert summary["net"] == "-50.50"  # 可以为负
    assert summary["unsettled_count"] == 1
    assert summary["unsettled_flow"] == "20.00"
    # 时薪 = 75 / 6h = 12.5
    assert summary["hourly"] == "12.5"

    platforms = {row["platform_name"]: row for row in data["by_platform"]}
    assert platforms["报表平台A"]["order_count"] == 2
    assert platforms["报表平台A"]["flow"] == "70.00"
    assert platforms["报表平台A"]["received"] == "45.00"
    assert platforms["报表平台A"]["unsettled_count"] == 1
    assert platforms["报表平台B"]["received"] == "30.00"

    categories = {row["category_name"]: row for row in data["by_category"]}
    assert categories["油费"]["amount"] == "100.00"
    assert categories["餐费"]["amount"] == "25.50"

    assert len(data["shifts"]) == 1
    assert data["shifts"][0]["work_date"] == "2026-03-05"
    assert data["shifts"][0]["order_count"] == 3
    assert data["shifts"][0]["unsettled_count"] == 1


def test_monthly_group_totals_match_summary(client, authed):
    """分组维度自洽断言：分平台/分类别各分项之和必须等于 summary。

    汇总校验抓不到"漏项"（某平台整组漏掉时总量仍可能自洽），只有
    "分项之和 == 合计"能暴露静默裂组。
    """
    _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    summary, by_platform, by_category = data["summary"], data["by_platform"], data["by_category"]

    # 分平台：单数与未结算数（整数）直接相加
    assert sum(r["order_count"] for r in by_platform) == summary["order_count"]
    assert sum(r["unsettled_count"] for r in by_platform) == summary["unsettled_count"]
    # 金额为两位小数字符串，按 Decimal 相加比较
    for field in ("flow", "received"):
        assert sum(Decimal(r[field]) for r in by_platform) == Decimal(summary[field])

    # 分类别：金额之和 == summary 支出合计；笔数之和 == 实际支出行数
    assert sum(r["expense_count"] for r in by_category) == 2
    assert sum(Decimal(r["amount"]) for r in by_category) == Decimal(summary["expenses"])

    # 空月同样自洽：空分组之和为 0，与 summary 的 0 一致
    empty = client.get("/api/v1/reports/monthly?month=2030-01").json()["data"]
    assert sum(r["order_count"] for r in empty["by_platform"]) == empty["summary"]["order_count"] == 0
    assert sum(Decimal(r["amount"]) for r in empty["by_category"]) == Decimal(empty["summary"]["expenses"]) == Decimal("0")


def test_monthly_scopes_by_shift_date_and_excludes_deleted(client, authed):
    ctx = _seed_month(client, authed)
    # 四月的订单不应泄漏到三月报表
    make_shift(client, authed, "2026-04-02", start="20:00", end="22:00")
    make_order(client, authed, "2026-04-02", ctx["a"]["id"],
               accepted_time="21:00", amount="999.00")

    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    assert data["summary"]["order_count"] == 3
    assert data["summary"]["flow"] == "100.00"

    # 软删除的行从报表中消失
    orders = client.get("/api/v1/orders?shift_date=2026-03-05").json()["data"]["items"]
    unsettled_id = next(o["id"] for o in orders if o["status"] == "unsettled")
    client.delete(f"/api/v1/orders/{unsettled_id}?confirm=true",
                  headers={"X-CSRF-Token": authed})
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    assert data["summary"]["order_count"] == 2
    assert data["summary"]["unsettled_count"] == 0
    assert data["summary"]["flow"] == "80.00"


def test_monthly_empty_month(client, authed):
    data = client.get("/api/v1/reports/monthly?month=2030-01").json()["data"]
    assert data["summary"]["order_count"] == 0
    assert data["summary"]["flow"] == "0.00"
    assert data["summary"]["hourly"] is None
    assert data["by_platform"] == []
    assert data["shifts"] == []


def test_monthly_defaults_to_current_month(client, authed):
    response = client.get("/api/v1/reports/monthly")
    assert response.status_code == 200
    assert "month" in response.json()["data"]["summary"]


def test_monthly_invalid_month_rejected(client, authed):
    for bad in ("2026-13", "202603", "abc", "2026-00"):
        response = client.get(f"/api/v1/reports/monthly?month={bad}")
        assert response.status_code == 400, bad
        assert "YYYY-MM" in response.json()["error"]


def test_yearly_report_math(client, authed):
    ctx = _seed_month(client, authed)
    # 同一年的另一个月份
    make_shift(client, authed, "2026-04-10", start="19:00", end="23:00")  # 4h
    make_order(client, authed, "2026-04-10", ctx["a"]["id"],
               accepted_time="20:00", amount="120.00", received_amount="110.00")
    make_expense(client, authed, ctx["fuel"]["id"], "2026-04-11", amount="30.00")

    data = client.get("/api/v1/reports/yearly?year=2026").json()["data"]
    assert data["year"] == "2026"
    assert len(data["months"]) == 12

    march = next(m for m in data["months"] if m["month"] == "2026-03")
    assert march["flow"] == "100.00"
    assert march["received"] == "75.00"
    assert march["expenses"] == "125.50"
    assert march["net"] == "-50.50"
    assert march["hourly"] == "12.5"

    april = next(m for m in data["months"] if m["month"] == "2026-04")
    assert april["flow"] == "120.00"
    assert april["expenses"] == "30.00"
    assert april["net"] == "80.00"
    assert april["hourly"] == "27.5"  # 110 / 4h

    empty = next(m for m in data["months"] if m["month"] == "2026-05")
    assert empty["order_count"] == 0
    assert empty["flow"] == "0.00"
    assert empty["hourly"] is None

    totals = data["totals"]
    assert totals["shift_count"] == 2
    assert totals["order_count"] == 4
    assert totals["minutes"] == 600  # 360 + 240
    assert totals["flow"] == "220.00"
    assert totals["received"] == "185.00"
    assert totals["expenses"] == "155.50"
    assert totals["net"] == "29.50"
    assert totals["hourly"] == "18.5"  # 185 / 10h


def test_yearly_invalid_year_rejected(client, authed):
    for bad in ("20", "abcd", "1999", "2101"):
        response = client.get(f"/api/v1/reports/yearly?year={bad}")
        assert response.status_code == 400, bad
    assert client.get("/api/v1/reports/yearly?year=2100").status_code == 200


def test_efficiency_report_math(client, authed):
    ctx = _seed_month(client, authed)
    data = client.get("/api/v1/reports/efficiency?year=2026").json()["data"]

    march = next(m for m in data["months"] if m["month"] == "2026-03")
    assert march["shift_count"] == 1
    assert march["order_count"] == 3
    assert march["minutes"] == 360
    assert march["orders_per_shift"] == "3.0"
    assert march["minutes_per_order"] == "120.0"  # 360 / 3
    assert march["received_per_order"] == "25.00"  # 75 / 3
    assert march["hourly"] == "12.5"

    empty = next(m for m in data["months"] if m["month"] == "2026-01")
    assert empty["orders_per_shift"] is None
    assert empty["minutes_per_order"] is None
    assert empty["received_per_order"] is None
    assert empty["hourly"] is None

    totals = data["totals"]
    assert totals["order_count"] == 3
    assert totals["orders_per_shift"] == "3.0"
    assert totals["minutes_per_order"] == "120.0"
    assert totals["received_per_order"] == "25.00"


def test_card_cost_enters_monthly_and_yearly_net(client, authed):
    """卡成本按购买日期归月，净入 = 到账 − 支出 − 卡成本。"""
    ctx = _seed_month(client, authed)
    make_card(client, authed, ctx["a"]["id"], "2026-03-01", "2026-03-31", cost="298.00")
    # 二月购买的卡不计入三月
    make_card(client, authed, ctx["a"]["id"], "2026-02-20", "2026-04-20", cost="10.00")
    # 软删除的卡不计入
    deleted = make_card(client, authed, ctx["a"]["id"], "2026-03-15", "2026-03-20", cost="5.00")
    client.delete(f"/api/v1/cards/{deleted['id']}?confirm=true", headers={"X-CSRF-Token": authed})

    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    assert data["summary"]["card_cost"] == "298.00"
    assert data["summary"]["net"] == "-348.50"  # 75.00 - 125.50 - 298.00

    yearly = client.get("/api/v1/reports/yearly?year=2026").json()["data"]
    march = next(m for m in yearly["months"] if m["month"] == "2026-03")
    assert march["card_cost"] == "298.00"
    assert march["net"] == "-348.50"
    feb = next(m for m in yearly["months"] if m["month"] == "2026-02")
    assert feb["card_cost"] == "10.00"
    assert feb["net"] == "-10.00"
    totals = yearly["totals"]
    assert totals["card_cost"] == "308.00"
    assert totals["net"] == "-358.50"  # 75.00 - 125.50 - 308.00（本测试只有三月数据）


def test_reports_require_auth(client):
    for path in ("/api/v1/reports/monthly", "/api/v1/reports/yearly", "/api/v1/reports/efficiency"):
        assert client.get(path).status_code == 401


# ---------- 0.6.0 月报增强：扣费/单均、班次时薪、时段分布、较上月 ----------


def test_monthly_platform_deduction_and_per_order(client, authed):
    """扣费 = 已结清流水 − 到账（未结清订单不计入）；单均到账 = 到账 ÷ 单量。"""
    _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    platforms = {row["platform_name"]: row for row in data["by_platform"]}

    a = platforms["报表平台A"]
    # 流水 70（其中 20 未结清）→ 已结清流水 50，扣费 = 50 − 45 = 5.00
    assert a["deduction"] == "5.00"
    assert a["received_per_order"] == "22.50"  # 45 / 2 单
    b = platforms["报表平台B"]
    assert b["deduction"] == "0.00"
    assert b["received_per_order"] == "30.00"

    # 各平台扣费之和 = summary（流水 − 未结清流水 − 到账）
    total = sum(Decimal(r["deduction"]) for r in data["by_platform"])
    assert total == Decimal(data["summary"]["flow"]) - Decimal(data["summary"]["unsettled_flow"]) - Decimal(data["summary"]["received"])


def test_monthly_shift_hourly_column(client, authed):
    _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    assert data["shifts"][0]["hourly"] == "12.5"  # 75 / 6h，与 summary.hourly 同口径


def test_monthly_hourly_bands(client, authed):
    """各桶班数之和 = 可计算时薪的班次数；两端记录与明细一致。"""
    _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    bands = data["hourly_bands"]
    counts = [b["shift_count"] for b in bands["bands"]]
    assert sum(counts) == 1
    assert counts[1] == 1  # 时薪 12.5 → 10–20 档
    assert bands["best"]["work_date"] == "2026-03-05"
    assert bands["worst"] == bands["best"]  # 只有一班时两端相同
    assert bands["skipped"] == 0


def test_monthly_hour_distribution(client, authed):
    """固定 24 档：空档为 0，跨午夜接单按钟点归档，分项之和等于 summary。"""
    ctx = _seed_month(client, authed)
    # 跨午夜班次内 01:30 接单 → 归 01 档
    make_order(client, authed, "2026-03-05", ctx["b"]["id"],
               accepted_time="01:30", amount="10.00", received_amount="10.00")

    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    hours = data["hours"]
    assert len(hours) == 24
    assert sum(h["order_count"] for h in hours) == data["summary"]["order_count"] == 4
    assert sum(Decimal(h["received"]) for h in hours) == Decimal(data["summary"]["received"]) == Decimal("85.00")

    by_hour = {h["hour"]: h for h in hours}
    assert by_hour["01"]["order_count"] == 1
    assert by_hour["01"]["received"] == "10.00"
    assert by_hour["20"]["received_per_order"] == "45.00"  # 45 / 1 单
    # 未结算订单只计单量、不计到账（单均有意义：0.00）
    assert by_hour["23"]["order_count"] == 1
    assert by_hour["23"]["received"] == "0.00"
    assert by_hour["23"]["received_per_order"] == "0.00"
    # 空档显示 0
    empty = by_hour["05"]
    assert empty["order_count"] == 0
    assert empty["received"] == "0.00"
    assert empty["received_per_order"] is None


def test_monthly_compare_with_prev_month(client, authed):
    """环比与上一个月独立查询同一口径，差值一致。"""
    ctx = _seed_month(client, authed)
    make_shift(client, authed, "2026-02-10", start="19:00", end="23:00")  # 4h
    make_order(client, authed, "2026-02-10", ctx["a"]["id"],
               accepted_time="20:00", amount="60.00", received_amount="55.00")
    make_expense(client, authed, ctx["fuel"]["id"], "2026-02-11", amount="10.00")

    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    compare = data["compare"]
    assert compare["month"] == "2026-02"
    assert compare["available"] is True

    prev = client.get("/api/v1/reports/monthly?month=2026-02").json()["data"]
    assert Decimal(compare["received_diff"]) == Decimal(data["summary"]["received"]) - Decimal(prev["summary"]["received"])
    assert Decimal(compare["net_diff"]) == Decimal(data["summary"]["net"]) - Decimal(prev["summary"]["net"])
    assert compare["minutes_diff"] == data["summary"]["minutes"] - prev["summary"]["minutes"]
    # 具体数值锚定：到账 75 − 55，净入 (75−125.50) − (55−10)
    assert compare["received_diff"] == "+20.00"
    assert compare["net_diff"] == "-95.50"
    assert compare["minutes_diff"] == 120


def test_monthly_compare_hidden_without_prev(client, authed):
    """上月无班次与订单时 available=False，页面隐藏对比但不报错。"""
    _seed_month(client, authed)
    data = client.get("/api/v1/reports/monthly?month=2026-03").json()["data"]
    assert data["compare"]["available"] is False
    assert data["compare"]["month"] == "2026-02"

    # 空月同样安全
    empty = client.get("/api/v1/reports/monthly?month=2030-01").json()["data"]
    assert empty["compare"]["available"] is False
    assert len(empty["hours"]) == 24
    assert all(h["order_count"] == 0 for h in empty["hours"])
    assert all(b["shift_count"] == 0 for b in empty["hourly_bands"]["bands"])
    assert empty["hourly_bands"]["best"] is None
