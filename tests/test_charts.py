"""图表视图模型与报表页内联 SVG 渲染测试（全部离线）。"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from tests.conftest import (make_card, make_expense, make_expense_category, make_order,
                            make_platform, make_shift)
from driveops.web import charts


def _item(label: str, value: str, display: str, title: str | None = None) -> dict:
    return {
        "label": label,
        "value": value,
        "display": display,
        "title": title if title is not None else f"{label}：{display}",
    }


def test_horizontal_bars_geometry_uses_decimal():
    chart = charts.horizontal_bars(
        [_item("平台A", "75.00", "¥75.00"), _item("平台B", "30.00", "¥30.00")],
        caption="按平台到账金额",
        aria_label="按平台到账金额",
    )
    assert chart is not None
    assert chart["width"] == "600"
    assert chart["height"] == "84"  # 上下留白 6*2 + 行高 36*2
    assert chart["bar_x"] == "176"
    assert chart["track_width"] == "300"
    rows = chart["rows"]
    assert rows[0]["bar_w"] == "300"  # 最大值占满轨道
    assert rows[1]["bar_w"] == "120"  # 30 / 75 * 300
    assert rows[0]["bar_y"] == "17"
    assert rows[0]["text_y"] == "28.5"
    assert rows[1]["text_y"] == "64.5"
    assert rows[0]["display"] == "¥75.00"
    assert rows[0]["title"] == "平台A：¥75.00"
    for row in rows:
        for key in ("bar_w", "bar_y", "text_y"):
            assert isinstance(row[key], str)


def test_horizontal_bars_handles_zero_and_empty():
    assert charts.horizontal_bars([], caption="空", aria_label="空") is None

    zero = charts.horizontal_bars(
        [_item("平台A", "0.00", "¥0.00"), _item("平台B", "0.00", "¥0.00")],
        caption="零值",
        aria_label="零值",
    )
    assert zero is not None
    assert [r["bar_w"] for r in zero["rows"]] == ["0", "0"]


def test_horizontal_bars_accepts_decimal_and_clamps_negative():
    chart = charts.horizontal_bars(
        [_item("正", Decimal("10.00"), "¥10.00"), _item("负", Decimal("-5.00"), "-¥5.00")],
        caption="测试",
        aria_label="测试",
    )
    assert chart is not None
    assert chart["rows"][0]["bar_w"] == "300"
    assert chart["rows"][1]["bar_w"] == "0"


def test_truncate_label_by_display_width():
    assert charts.truncate_label("短名称") == "短名称"
    assert charts.truncate_label("") == "—"
    long_cn = "这是一段非常非常非常非常长的平台名称"
    cut = charts.truncate_label(long_cn)
    assert cut.endswith("…")
    assert len(cut) < len(long_cn)
    width = sum(2 if ord(ch) > 127 else 1 for ch in cut)
    assert width <= charts._MAX_LABEL_UNITS
    long_ascii = "a" * 40
    cut_ascii = charts.truncate_label(long_ascii)
    assert cut_ascii == "a" * 19 + "…"


def test_monthly_charts_adapter():
    data = {
        "by_platform": [
            {"platform_name": "平台A", "received": "45.00"},
            {"platform_name": "平台B", "received": "30.00"},
        ],
        "by_category": [
            {"category_name": "油费", "amount": "100.00"},
            {"category_name": "", "amount": "25.50"},
        ],
    }
    result = charts.monthly_charts(data, "¥")
    platform = result["platform"]
    category = result["category"]
    assert platform["caption"] == "按平台到账金额"
    assert platform["aria_label"] == "按平台到账金额"
    assert [r["display"] for r in platform["rows"]] == ["¥45.00", "¥30.00"]
    assert [r["bar_w"] for r in platform["rows"]] == ["300", "200"]
    assert category["caption"] == "支出按分类金额"
    assert category["rows"][1]["label"] == "—"
    assert category["rows"][1]["display"] == "¥25.50"
    assert category["rows"][0]["title"] == "油费：¥100.00"

    empty = charts.monthly_charts({"by_platform": [], "by_category": []}, "¥")
    assert empty == {"platform": None, "category": None}


def test_monthly_page_renders_inline_svg_charts(client, cfg, authed):
    platform_a = make_platform(client, authed, name="图表平台A")
    platform_b = make_platform(client, authed, name="图表平台B")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", platform_a["id"],
               accepted_time="21:00", amount="100.00", received_amount="90.00")
    make_order(client, authed, "2026-03-05", platform_b["id"],
               accepted_time="22:00", amount="40.00", received_amount="30.00")
    cat_fuel = make_expense_category(client, authed, name="图表油费")
    make_expense(client, authed, cat_fuel["id"], "2026-03-06", amount="100.00")

    page = client.get("/reports?tab=monthly&month=2026-03")
    assert page.status_code == 200
    text = page.text
    assert 'class="chart-svg"' in text
    assert 'role="img"' in text
    assert 'aria-label="按平台到账金额"' in text
    assert 'aria-label="支出按分类金额"' in text
    assert "按平台到账金额" in text
    assert "支出按分类金额" in text
    sym = cfg.currency_symbol
    assert f"{sym}90.00" in text
    assert f"{sym}30.00" in text
    assert f"{sym}100.00" in text
    assert 'class="chart-bar"' in text
    # 最大值（90.00）占满 300 宽度，第二项 30/90 = 100
    assert 'class="chart-bar" x="176" y="17" width="300"' in text
    assert 'class="chart-bar" x="176" y="53" width="100"' in text
    # 表格仍然保留（精确数字来源）
    assert "<table" in text
    assert "图表平台A" in text
    assert "图表油费" in text


def test_monthly_empty_month_has_no_chart_and_other_tabs_unchanged(client, authed):
    empty = client.get("/reports?tab=monthly&month=2030-01")
    assert empty.status_code == 200
    assert 'class="chart-svg"' not in empty.text
    assert "该期间暂无数据" in empty.text

    yearly = client.get("/reports?tab=yearly&year=2026")
    assert yearly.status_code == 200
    assert 'class="chart-svg"' not in yearly.text
    assert "该期间暂无数据" in yearly.text
    efficiency = client.get("/reports?tab=efficiency&year=2026")
    assert efficiency.status_code == 200
    assert 'class="chart-svg"' not in efficiency.text
    assert "该期间暂无数据" in efficiency.text


def test_vertical_bars_positive_negative_and_zero():
    chart = charts.vertical_bars(
        [
            {"label": "01", "value": "100.00", "title": "2026-01：¥100.00"},
            {"label": "02", "value": "-50.00", "title": "2026-02：¥-50.00"},
            {"label": "03", "value": "0.00", "title": "2026-03：¥0.00"},
        ],
        caption="年度汇总 · 净入",
        aria_label="年度汇总 · 净入",
    )
    assert chart is not None
    assert chart["width"] == "600"
    assert chart["height"] == "220"
    # 值域 [-50, 100]，零线位于 20 + 100/150 * 156 = 124
    assert chart["zero_y"] == "124"
    rows = chart["rows"]
    assert len(rows) == 3
    assert rows[0]["negative"] is False
    assert rows[0]["y"] == "20"
    assert rows[0]["height"] == "104"
    assert Decimal(rows[0]["y"]) + Decimal(rows[0]["height"]) == Decimal(chart["zero_y"])
    assert rows[1]["negative"] is True
    assert rows[1]["y"] == chart["zero_y"]
    assert rows[1]["height"] == "52"
    assert rows[2]["negative"] is False
    assert rows[2]["height"] == "0"
    assert [mark["label"] for mark in chart["x_labels"]] == ["01", "02", "03"]
    for row in rows:
        for key in ("x", "y", "width", "height"):
            assert isinstance(row[key], str)


def test_vertical_bars_empty_or_all_zero_returns_none():
    assert charts.vertical_bars([], caption="空", aria_label="空") is None
    zero = charts.vertical_bars(
        [{"label": "01", "value": "0.00", "title": "2026-01：¥0.00"}],
        caption="零",
        aria_label="零",
    )
    assert zero is None


def test_line_chart_breaks_on_missing_months():
    def item(label: str, value: str | None) -> dict:
        return {
            "label": label,
            "value": value,
            "title": f"2026-{label}：{value}" if value is not None else None,
        }

    chart = charts.line_chart(
        [item("01", None), item("02", "1.00"), item("03", "3.00"),
         item("04", None), item("05", "2.00")],
        caption="效率分析 · 时薪",
        aria_label="效率分析 · 时薪",
    )
    assert chart is not None
    assert chart["zero_y"] == "176"
    assert len(chart["points"]) == 3
    # 02-03 连成一段，05 为孤立点，01/04 为 null 不绘制
    assert len(chart["paths"]) == 1
    assert chart["points"][0]["y"] == "124"  # 1 / 3
    assert chart["points"][1]["y"] == "20"   # 最大值
    assert chart["points"][2]["y"] == "72"   # 2 / 3
    assert [mark["label"] for mark in chart["x_labels"]] == ["01", "02", "03", "04", "05"]

    assert charts.line_chart([item("01", None)], caption="空", aria_label="空") is None
    flat = charts.line_chart(
        [item("01", "0.0"), item("02", "0.0")],
        caption="全零",
        aria_label="全零",
    )
    assert flat is not None
    assert [p["y"] for p in flat["points"]] == ["176", "176"]


def test_line_chart_supports_negative_values():
    chart = charts.line_chart(
        [
            {"label": "01", "value": "-40.00", "title": "2026-01：¥-40.00"},
            {"label": "02", "value": "20.00", "title": "2026-02：¥20.00"},
            {"label": "03", "value": "-10.00", "title": "2026-03：¥-10.00"},
        ],
        caption="",
        aria_label="趋势",
    )
    assert chart is not None
    assert chart["zero_y"] == "72"  # 值域 [-40, 20]，零线位于 20 + 20/60 * 156
    assert [p["y"] for p in chart["points"]] == ["176", "20", "98"]


def test_trend_chart_adapter_is_compact_and_handles_negative():
    series = [
        {"month": "2025-09", "net": "-40.00"},
        {"month": "2025-10", "net": "10.00"},
        {"month": "2025-11", "net": "0.00"},
        {"month": "2025-12", "net": "20.00"},
        {"month": "2026-01", "net": "-10.00"},
        {"month": "2026-02", "net": "5.00"},
    ]
    chart = charts.trend_chart(series, "¥")
    assert chart is not None
    assert chart["caption"] == ""
    assert chart["aria_label"] == "近 6 个月净入趋势"
    assert chart["width"] == "600"
    assert chart["height"] == "130"
    assert len(chart["points"]) == 6
    assert [mark["label"] for mark in chart["x_labels"]] == ["09", "10", "11", "12", "01", "02"]
    assert chart["points"][0]["title"] == "2025-09：¥-40.00"
    assert charts.trend_chart([], "¥") is None


def test_yearly_and_efficiency_adapter_and_metric_resolution():
    months = [{"month": f"2026-{i:02d}", "net": "0.00"} for i in range(1, 13)]
    months[2]["net"] = "-50.50"
    months[3]["net"] = "80.00"
    yearly = charts.yearly_chart({"months": months}, "net", "¥")
    assert yearly is not None
    assert yearly["caption"] == "年度汇总 · 净入"
    assert len(yearly["rows"]) == 12
    assert yearly["rows"][2]["negative"] is True
    assert yearly["rows"][3]["negative"] is False
    assert yearly["rows"][2]["title"] == "2026-03：¥-50.50"
    assert [mark["label"] for mark in yearly["x_labels"]] == [f"{i:02d}" for i in range(1, 13)]
    zero_months = [{"month": f"2026-{i:02d}", "net": "0.00"} for i in range(1, 13)]
    assert charts.yearly_chart({"months": zero_months}, "net", "¥") is None

    eff_months = [{"month": f"2026-{i:02d}", "hourly": None} for i in range(1, 13)]
    eff_months[0]["hourly"] = "12.5"
    eff_months[1]["hourly"] = "15.0"
    eff_months[3]["hourly"] = "20.0"
    efficiency = charts.efficiency_chart({"months": eff_months}, "hourly")
    assert efficiency is not None
    assert efficiency["caption"] == "效率分析 · 时薪"
    assert len(efficiency["points"]) == 3
    assert len(efficiency["paths"]) == 1
    all_null = [{"month": f"2026-{i:02d}", "hourly": None} for i in range(1, 13)]
    assert charts.efficiency_chart({"months": all_null}, "hourly") is None

    assert charts.resolve_metric("yearly", None) == "net"
    assert charts.resolve_metric("yearly", "bogus") == "net"
    assert charts.resolve_metric("yearly", "flow") == "flow"
    assert charts.resolve_metric("efficiency", None) == "hourly"
    assert charts.resolve_metric("efficiency", "orders_per_shift") == "orders_per_shift"
    assert charts.resolve_metric("monthly", "net") == ""
    yearly_labels = [label for _, label in charts.metric_options("yearly")]
    assert "净入" in yearly_labels and "卡成本" in yearly_labels
    eff_labels = [label for _, label in charts.metric_options("efficiency")]
    assert "时薪" in eff_labels and "班均单量" in eff_labels


def test_yearly_and_efficiency_pages_render_charts_with_metric_switch(client, cfg, authed):
    platform = make_platform(client, authed, name="周期图表平台")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", platform["id"],
               accepted_time="21:00", amount="60.00", received_amount="60.00")
    cat = make_expense_category(client, authed, name="周期图表油费")
    make_expense(client, authed, cat["id"], "2026-03-06", amount="100.00")
    make_shift(client, authed, "2026-04-10", start="20:00", end="02:00")
    make_order(client, authed, "2026-04-10", platform["id"],
               accepted_time="21:00", amount="80.00", received_amount="80.00")
    sym = cfg.currency_symbol

    yearly = client.get("/reports?tab=yearly&year=2026")
    assert yearly.status_code == 200
    ytext = yearly.text
    assert 'class="chart-svg"' in ytext
    assert 'aria-label="年度汇总 · 净入"' in ytext
    assert 'class="chart-bar neg"' in ytext  # 三月净入为负
    assert f"{sym}-40.00" in ytext
    assert 'metric=flow' in ytext
    assert 'class="link active" href="/reports?tab=yearly&amp;year=2026&amp;metric=net"' in ytext
    assert "<table" in ytext

    yearly_flow = client.get("/reports?tab=yearly&year=2026&metric=flow")
    assert yearly_flow.status_code == 200
    assert 'aria-label="年度汇总 · 流水"' in yearly_flow.text
    assert 'class="chart-bar neg"' not in yearly_flow.text
    assert f"{sym}80.00" in yearly_flow.text

    yearly_bad = client.get("/reports?tab=yearly&year=2026&metric=bogus")
    assert yearly_bad.status_code == 200
    assert 'aria-label="年度汇总 · 净入"' in yearly_bad.text

    efficiency = client.get("/reports?tab=efficiency&year=2026")
    assert efficiency.status_code == 200
    etext = efficiency.text
    assert 'class="chart-svg"' in etext
    assert 'aria-label="效率分析 · 时薪"' in etext
    assert 'class="chart-line"' in etext
    assert 'class="chart-dot"' in etext
    assert 'metric=orders_per_shift' in etext
    assert "<table" in etext

    efficiency_ops = client.get("/reports?tab=efficiency&year=2026&metric=orders_per_shift")
    assert efficiency_ops.status_code == 200
    assert 'aria-label="效率分析 · 班均单量"' in efficiency_ops.text


def test_dashboard_renders_compact_trend_chart(client, cfg, authed):
    platform = make_platform(client, authed, name="趋势平台")
    today = cfg.today_local()
    make_shift(client, authed, today.isoformat(), start="20:00", end="02:00")
    make_order(client, authed, today.isoformat(), platform["id"],
               accepted_time="21:00", amount="100.00", received_amount="100.00")
    # 当日购买免佣卡 298.00 -> 本月净入 -198.00，验证工作台趋势图支持负值
    make_card(client, authed, platform["id"], today.isoformat(), today.isoformat(), cost="298.00")

    page = client.get("/")
    assert page.status_code == 200
    text = page.text
    assert "近 6 个月净入趋势" in text
    assert 'aria-label="近 6 个月净入趋势"' in text
    assert 'class="chart-svg"' in text
    assert 'class="chart-line"' in text
    assert 'class="chart-dot"' in text
    assert f"{today.strftime('%Y-%m')}：{cfg.currency_symbol}-198.00" in text
    # 紧凑高度 130（非报表页的 220）
    assert 'viewBox="0 0 600 130"' in text


def test_charts_accept_thousands_separators_and_negative_values():
    assert charts._decimal("2,400.00") == Decimal("2400.00")
    assert charts._decimal("-1,234.50") == Decimal("-1234.50")

    chart = charts.horizontal_bars(
        [_item("平台A", "2,400.00", "¥2,400.00"), _item("平台B", "1,200.00", "¥1,200.00")],
        caption="大额",
        aria_label="大额",
    )
    assert chart is not None
    assert [r["bar_w"] for r in chart["rows"]] == ["300", "150"]

    vertical = charts.vertical_bars(
        [
            {"label": "01", "value": "2,400.00", "title": "2026-01：¥2,400.00"},
            {"label": "02", "value": "-1,234.50", "title": "2026-02：¥-1,234.50"},
        ],
        caption="大额",
        aria_label="大额",
    )
    assert vertical is not None
    assert vertical["rows"][0]["negative"] is False
    assert vertical["rows"][1]["negative"] is True


def test_adapters_separate_numeric_values_from_comma_display():
    monthly = charts.monthly_charts(
        {
            "by_platform": [
                {"platform_name": "平台A", "received": "2,400.00", "received_minor": 240000},
                {"platform_name": "平台B", "received": "1,200.00", "received_minor": 120000},
            ],
            "by_category": [
                {"category_name": "油费", "amount": "1,200.00", "amount_minor": 120000},
            ],
        },
        "¥",
    )
    assert [r["display"] for r in monthly["platform"]["rows"]] == ["¥2,400.00", "¥1,200.00"]
    assert [r["bar_w"] for r in monthly["platform"]["rows"]] == ["300", "150"]
    assert monthly["category"]["rows"][0]["bar_w"] == "300"
    assert monthly["category"]["rows"][0]["display"] == "¥1,200.00"
    assert monthly["category"]["rows"][0]["title"] == "油费：¥1,200.00"

    # 仅有带千分位字符串（旧数据形状）时也必须可用
    legacy = charts.monthly_charts(
        {
            "by_platform": [{"platform_name": "平台A", "received": "2,400.00"}],
            "by_category": [{"category_name": "油费", "amount": "1,200.00"}],
        },
        "¥",
    )
    assert legacy["platform"]["rows"][0]["bar_w"] == "300"
    assert legacy["category"]["rows"][0]["bar_w"] == "300"

    series = [
        {"month": "2025-11", "net": "2,400.00", "net_minor": 240000},
        {"month": "2025-12", "net": "-1,234.50", "net_minor": -123450},
        {"month": "2026-01", "net": "1,200.00", "net_minor": 120000},
    ]
    trend = charts.trend_chart(series, "¥")
    assert trend is not None
    assert trend["points"][1]["title"] == "2025-12：¥-1,234.50"
    assert trend["points"][0]["title"] == "2025-11：¥2,400.00"
    legacy_trend = charts.trend_chart(
        [{"month": "2025-12", "net": "-1,234.50"}, {"month": "2026-01", "net": "2,400.00"}], "¥"
    )
    assert legacy_trend is not None
    assert legacy_trend["points"][0]["title"] == "2025-12：¥-1,234.50"

    months = [
        {"month": f"2026-{i:02d}", "net": "0.00", "net_minor": 0, "flow": "0.00"}
        for i in range(1, 13)
    ]
    months[0]["net"] = "1,200.00"
    months[0]["net_minor"] = 120000
    months[1]["net"] = "-1,234.50"
    months[1]["net_minor"] = -123450
    yearly = charts.yearly_chart({"months": months}, "net", "¥")
    assert yearly is not None
    assert yearly["rows"][0]["negative"] is False
    assert yearly["rows"][1]["negative"] is True
    assert yearly["rows"][1]["title"] == "2026-02：¥-1,234.50"
    legacy_yearly = charts.yearly_chart(
        {"months": [
            {"month": "2026-01", "net": "1,200.00"},
            {"month": "2026-02", "net": "-1,234.50"},
        ]},
        "net",
        "¥",
    )
    assert legacy_yearly is not None
    assert legacy_yearly["rows"][1]["negative"] is True
    assert legacy_yearly["rows"][1]["title"] == "2026-02：¥-1,234.50"


def test_dashboard_and_reports_render_with_large_and_negative_amounts(client, cfg, authed):
    platform_a = make_platform(client, authed, name="大额平台A")
    platform_b = make_platform(client, authed, name="大额平台B")
    today = cfg.today_local()
    sym = cfg.currency_symbol

    # 本月：到账 4,750.43 + 2,400.00，支出 2,100.00，卡成本 1,500.00 -> 净入 3,550.43
    make_shift(client, authed, today.isoformat(), start="20:00", end="02:00")
    make_order(client, authed, today.isoformat(), platform_a["id"],
               accepted_time="21:00", amount="4750.43", received_amount="4750.43")
    make_order(client, authed, today.isoformat(), platform_b["id"],
               accepted_time="22:00", amount="2400.00", received_amount="2400.00")
    cat = make_expense_category(client, authed, name="大额油费")
    make_expense(client, authed, cat["id"], today.isoformat(), amount="2100.00")
    make_card(client, authed, platform_a["id"], today.isoformat(), today.isoformat(),
              cost="1500.00")

    # 上个月：净入 -1,234.50（工作台趋势第二点）
    prev_last = today.replace(day=1) - timedelta(days=1)
    make_shift(client, authed, prev_last.isoformat(), start="20:00", end="02:00")
    make_order(client, authed, prev_last.isoformat(), platform_a["id"],
               accepted_time="21:00", amount="765.50", received_amount="765.50")
    make_expense(client, authed, cat["id"], prev_last.isoformat(), amount="2000.00")

    # 同年另一月：净入 -1,234.50（年度图表负值）
    other_month = 1 if today.month != 1 else 2
    other_date = date(today.year, other_month, 10)
    make_shift(client, authed, other_date.isoformat(), start="20:00", end="02:00")
    make_order(client, authed, other_date.isoformat(), platform_a["id"],
               accepted_time="21:00", amount="765.50", received_amount="765.50")
    make_expense(client, authed, cat["id"], other_date.isoformat(), amount="2000.00")

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    dtext = dashboard.text
    assert 'class="chart-svg"' in dtext
    assert f"{sym}3,550.43" in dtext
    assert f"{prev_last.strftime('%Y-%m')}：{sym}-1,234.50" in dtext

    monthly = client.get(f"/reports?tab=monthly&month={today.strftime('%Y-%m')}")
    assert monthly.status_code == 200
    mtext = monthly.text
    assert 'class="chart-svg"' in mtext
    assert f"{sym}4,750.43" in mtext
    assert f"{sym}2,100.00" in mtext

    yearly = client.get(f"/reports?tab=yearly&year={today.year}")
    assert yearly.status_code == 200
    ytext = yearly.text
    assert 'class="chart-svg"' in ytext
    assert 'class="chart-bar neg"' in ytext
    assert f"{today.year:04d}-{other_month:02d}：{sym}-1,234.50" in ytext
    assert f"{today.year:04d}-{today.month:02d}：{sym}3,550.43" in ytext
    for metric in ("net", "received", "flow", "expenses", "card_cost"):
        page = client.get(f"/reports?tab=yearly&year={today.year}&metric={metric}")
        assert page.status_code == 200, metric
        assert 'class="chart-svg"' in page.text, metric

    efficiency = client.get(f"/reports?tab=efficiency&year={today.year}")
    assert efficiency.status_code == 200
    assert 'class="chart-svg"' in efficiency.text
    assert 'class="chart-line"' in efficiency.text
