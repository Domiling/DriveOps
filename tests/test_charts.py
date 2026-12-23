"""图表视图模型与报表页内联 SVG 渲染测试（全部离线）。"""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from tests.conftest import (make_card, make_expense, make_expense_category, make_order,
                            make_platform, make_shift)
from driveops.version import __version__
from driveops.web import charts
from driveops.web.templates import ASSET_VERSION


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
            {"platform_name": "平台A", "received": "45.00", "received_minor": 4500,
             "order_count": 2, "deduction": "5.00", "deduction_minor": 500,
             "received_per_order": "22.50"},
            {"platform_name": "平台B", "received": "30.00", "received_minor": 3000,
             "order_count": 1, "deduction": "0.00", "deduction_minor": 0,
             "received_per_order": "30.00"},
        ],
        "by_category": [
            {"category_name": "油费", "amount": "100.00", "amount_minor": 10000, "expense_count": 2},
            {"category_name": "", "amount": "25.50", "amount_minor": 2550, "expense_count": 1},
        ],
        "hours": [
            {"hour": "00", "order_count": 0, "received": "0.00", "received_minor": 0, "received_per_order": None},
            {"hour": "01", "order_count": 1, "received": "10.00", "received_minor": 1000, "received_per_order": "10.00"},
        ],
    }
    result = charts.monthly_charts(data, "¥")
    platform_donut = result["platform_donut"]
    assert platform_donut["aria_label"] == "按平台到账构成"
    assert platform_donut["center_value"] == "¥75.00"
    assert platform_donut["center_label"] == "月度到账"
    # 两个扇区：到账 45/75 = 60.0%、30/75 = 40.0%；配色按序号循环
    slices = platform_donut["slices"]
    assert [s["percent"] for s in slices] == ["60%", "40%"]
    assert [s["class"] for s in slices] == ["chart-slice-0", "chart-slice-1"]
    # 扇区弧长与占比自洽：各扇区 dash 占整圈比例等于其占比
    # 图例与扇区同序同色，含扣费与单均到账
    legend = platform_donut["legend"]
    assert [r["name"] for r in legend] == ["平台A", "平台B"]
    assert [r["color_class"] for r in legend] == ["chart-slice-0", "chart-slice-1"]
    assert [r["percent"] for r in legend] == ["60%", "40%"]
    assert legend[0]["main"] == "45.00"
    assert legend[0]["main_prefix"] == "¥"
    assert legend[0]["meta"] == "2 单 · 扣费 5.00 · 单均 22.50"
    assert legend[1]["meta"] == "1 单 · 扣费 0.00 · 单均 30.00"

    category_donut = result["category_donut"]
    assert category_donut["center_value"] == "¥125.50"
    assert category_donut["center_label"] == "月度支出"
    cat_slices = category_donut["slices"]
    assert len(cat_slices) == 2
    # 无名/无归属分类显示「未分类」标签
    assert category_donut["legend"][1]["name"] == "未分类"
    assert category_donut["legend"][1]["meta"] == "1 笔"

    # 时段分布：24 档纵向柱状图，横轴每 3 小时一个刻度
    hours_chart = result["hours"]
    assert hours_chart is not None
    assert [mark["label"] for mark in hours_chart["x_labels"]] == ["00", ""]
    assert hours_chart["rows"][0]["height"] == "0"   # 00 时无订单不出柱
    assert Decimal(hours_chart["rows"][1]["height"]) > 0
    assert "无订单" in hours_chart["rows"][0]["title"]

    empty = charts.monthly_charts({"by_platform": [], "by_category": [], "hours": []}, "¥")
    assert empty == {
        "platform_donut": None, "platform_legend": [],
        "category_donut": None, "category_legend": [],
        "hours": None, "hourly_bands": None,
    }


def test_monthly_charts_hourly_bands_adapter():
    """班次时薪分布图：无班数据不出图；有数据时各桶为「{n} 班」标签。"""
    empty = charts.monthly_charts({"hourly_bands": {"bands": []}}, "¥")
    assert empty["hourly_bands"] is None
    zero = charts.monthly_charts({"hourly_bands": {"bands": [
        {"label": "＜10", "shift_count": 0},
        {"label": "10–20", "shift_count": 0},
    ]}}, "¥")
    assert zero["hourly_bands"] is None

    data = {"hourly_bands": {"bands": [
        {"label": "＜10", "shift_count": 0},
        {"label": "10–20", "shift_count": 2},
        {"label": "20–30", "shift_count": 0},
        {"label": "30–50", "shift_count": 1},
        {"label": "≥50", "shift_count": 0},
    ]}}
    chart = charts.monthly_charts(data, "¥")["hourly_bands"]
    assert chart["caption"] == "班次时薪分布（班数）"
    displays = [row["display"] for row in chart["rows"]]
    assert displays[0] == "0 班"
    assert displays[1] == "2 班"
    assert displays[3] == "1 班"
    # 桶值全部按班数等比：2 班的条宽是 1 班的两倍
    assert Decimal(chart["rows"][1]["bar_w"]) == Decimal(chart["rows"][3]["bar_w"]) * 2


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
    assert 'role="group"' in text  # SVG 改为可交互分组，内部链接可 Tab 聚焦
    # 平台到账 / 支出分类均为环形图 + 图例
    assert 'aria-label="按平台到账构成"' in text
    assert 'aria-label="支出构成"' in text
    assert "按平台到账构成" in text
    assert "支出构成" in text
    assert "月度到账" in text
    assert "月度支出" in text
    assert 'class="donut-svg"' in text
    assert 'class="chart-slice-0"' in text  # 环形图扇区配色类
    assert "75%" in text  # 90/120 的占比
    assert "扣费" in text and "单均" in text  # 图例含扣费与单均口径
    sym = cfg.currency_symbol
    assert f"{sym}90.00" in text
    assert f"{sym}30.00" in text
    assert f"{sym}100.00" in text
    assert 'class="chart-bar"' in text
    # 时段分布为纵向柱状图（24 档）
    assert "按时段分布" in text
    # 班次明细表格仍然保留（精确数字来源）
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
    # 指标面板在服务端预渲染：当前激活的流水面板内无负值柱（隐藏净入面板含负值柱属预期）。
    flow_panel = yearly_flow.text.split('data-metric-panel="flow"')[1].split('data-metric-panel=')[0]
    assert 'class="chart-bar neg"' not in flow_panel
    assert '<div class="metric-panel" data-metric-panel="flow">' in yearly_flow.text
    assert '<div class="metric-panel" data-metric-panel="net" hidden>' in yearly_flow.text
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
                {"platform_name": "平台A", "received": "2,400.00", "received_minor": 240000,
                 "order_count": 2, "deduction": "0.00", "received_per_order": "1,200.00"},
                {"platform_name": "平台B", "received": "1,200.00", "received_minor": 120000,
                 "order_count": 1, "deduction": "0.00", "received_per_order": "1,200.00"},
            ],
            "by_category": [
                {"category_name": "油费", "amount": "1,200.00", "amount_minor": 120000,
                 "expense_count": 1},
            ],
        },
        "¥",
    )
    donut = monthly["platform_donut"]
    assert donut["center_value"] == "¥3,600.00"
    slices = donut["slices"]
    # 到账 2400/3600 = 66.7%、1200/3600 = 33.3%，图例同序同色
    assert [s["percent"] for s in slices] == ["66.7%", "33.3%"]
    assert [r["percent"] for r in donut["legend"]] == ["66.7%", "33.3%"]
    assert donut["legend"][0]["main"] == "2,400.00"
    assert monthly["category_donut"]["legend"][0]["main"] == "1,200.00"
    assert monthly["category_donut"]["legend"][0]["percent"] == "100%"

    # 仅有带千分位字符串（旧数据形状）时也必须可用
    legacy = charts.monthly_charts(
        {
            "by_platform": [{"platform_name": "平台A", "received": "2,400.00"}],
            "by_category": [{"category_name": "油费", "amount": "1,200.00"}],
        },
        "¥",
    )
    legacy_platform = legacy["platform_donut"]
    assert legacy_platform is not None
    assert legacy_platform["center_value"] == "¥2,400.00"
    assert legacy_platform["slices"][0]["percent"] == "100%"
    assert legacy_platform["legend"][0]["meta"] == "0 单 · 扣费 0.00 · 单均 —"
    assert legacy["category_donut"]["slices"][0]["percent"] == "100%"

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


def test_static_assets_are_versioned_and_chart_css_has_fallbacks(client, authed):
    page = client.get("/")
    assert page.status_code == 200
    assert f'/static/app.css?v={ASSET_VERSION}' in page.text
    assert f'/static/app.js?v={ASSET_VERSION}' in page.text
    assert ASSET_VERSION.startswith(__version__ + "-")

    css = client.get(f"/static/app.css?v={ASSET_VERSION}").text
    assert ".chart-line" in css and "fill: none" in css
    assert ".chart-grid" in css
    assert ".chart-last-pill" in css
    assert "prefers-reduced-motion" in css


def test_axis_number_formatting_is_compact_and_decimal():
    assert charts._format_tick(Decimal("0")) == "0"
    assert charts._format_tick(Decimal("-50")) == "-50"
    assert charts._format_tick(Decimal("12000"), "¥") == "¥1.2万"
    assert charts._format_tick(Decimal("200000000"), "¥") == "¥2亿"
    assert charts._format_number(Decimal("1234.5")) == "1,234.5"
    assert charts._format_number(Decimal("-1234.50")) == "-1,234.5"
    assert charts._compact_label(Decimal("3550.43"), "¥") == "¥3,550"
    assert charts._compact_label(Decimal("75.50"), "¥") == "¥75.5"


def test_vertical_bars_axis_ticks_and_value_labels():
    chart = charts.vertical_bars(
        [
            {"label": "01", "value": "2400.00", "display": "¥2,400.00", "title": "2026-01：¥2,400.00"},
            {"label": "02", "value": "-1234.50", "display": "¥-1,234.50", "title": "2026-02：¥-1,234.50"},
        ],
        caption="大额",
        aria_label="大额",
        axis_prefix="¥",
        gradient_id="chart-vbar-test",
    )
    assert chart is not None
    assert chart["gradient_id"] == "chart-vbar-test"
    labels = [tick["label"] for tick in chart["y_ticks"]]
    assert labels[0].startswith("¥-")
    assert "¥0" in labels
    assert any(label.startswith("¥") and not label.startswith("¥-") for label in labels)
    # 零线走 chart-axis，不重复进入虚线网格
    assert all(tick["value"] != "0" for tick in chart["grid_ticks"])
    assert len(chart["grid_ticks"]) == len(chart["y_ticks"]) - 1
    assert chart["rows"][0]["value_label"] == "¥2,400"
    assert chart["rows"][1]["value_label"] == "¥-1,235"
    assert Decimal(chart["rows"][1]["label_y"]) > Decimal(chart["zero_y"])

    # 无 display 的直接调用不绘制柱顶数值（保持向后兼容）
    plain = charts.vertical_bars(
        [{"label": "01", "value": "10", "title": "t"}], caption="c", aria_label="a"
    )
    assert plain is not None
    assert plain["rows"][0]["value_label"] is None


def test_line_chart_area_and_last_point_label():
    chart = charts.line_chart(
        [
            {"label": "01", "value": "-40.00", "display": "¥-40.00", "title": "2026-01：¥-40.00"},
            {"label": "02", "value": "20.00", "display": "¥20.00", "title": "2026-02：¥20.00"},
            {"label": "03", "value": "10.00", "display": "¥10.00", "title": "2026-03：¥10.00"},
        ],
        caption="效率分析 · 时薪",
        aria_label="效率分析 · 时薪",
        axis_prefix="¥",
    )
    assert chart is not None
    # 01 为负值孤立点不填充面积；02-03 同为正数连成一块渐变面积
    assert chart["area_negative"] == []
    assert len(chart["area_positive"]) == 1
    assert chart["area_positive"][0].endswith("Z")
    assert len(chart["y_ticks"]) >= 3
    assert chart["points"][-1]["last"] is True
    assert chart["points"][-1]["r"] == "5"
    assert chart["points"][0]["last"] is False
    assert chart["last_label"]["text"] == "¥10.00"

    # 紧凑趋势图不显示 Y 轴刻度/网格，但保留零线与最后值胶囊
    compact = charts.line_chart(
        [
            {"label": "01", "value": "10", "display": "¥10.00", "title": "t1"},
            {"label": "02", "value": "20", "display": "¥20.00", "title": "t2"},
        ],
        caption="",
        aria_label="趋势",
        compact=True,
        axis_prefix="¥",
    )
    assert compact is not None
    assert compact["y_ticks"] == []
    assert compact["grid_ticks"] == []
    assert compact["last_label"]["text"] == "¥20.00"


def test_rendered_charts_include_grid_area_fallback_attributes(client, cfg, authed):
    platform = make_platform(client, authed, name="美化图表平台")
    make_shift(client, authed, "2026-03-05", start="20:00", end="02:00")
    make_order(client, authed, "2026-03-05", platform["id"],
               accepted_time="21:00", amount="100.00", received_amount="100.00")
    make_shift(client, authed, "2026-04-10", start="20:00", end="02:00")
    make_order(client, authed, "2026-04-10", platform["id"],
               accepted_time="21:00", amount="200.00", received_amount="200.00")

    monthly = client.get("/reports?tab=monthly&month=2026-03")
    assert monthly.status_code == 200
    # 平台到账为环形图：扇区带内联兜底色与配色类，无支出分类扇区
    assert 'class="chart-slice-0"' in monthly.text
    assert 'fill="none" stroke="#2563eb"' in monthly.text
    assert 'id="chart-vbar-hours"' in monthly.text
    assert 'class="chart-slice-1"' not in monthly.text  # 单平台只有一个扇区

    yearly = client.get("/reports?tab=yearly&year=2026")
    assert yearly.status_code == 200
    ytext = yearly.text
    assert 'class="chart-grid"' in ytext
    assert 'class="chart-axis-tick"' in ytext
    assert 'class="chart-value-label"' in ytext
    assert 'id="chart-vbar-yearly"' in ytext
    assert 'id="chart-vbar-yearly-neg"' in ytext
    assert 'stroke-dasharray' in client.get(f"/static/app.css?v={ASSET_VERSION}").text

    efficiency = client.get("/reports?tab=efficiency&year=2026")
    assert efficiency.status_code == 200
    etext = efficiency.text
    assert 'class="chart-area"' in etext
    assert 'class="chart-dot-halo"' in etext
    assert 'class="chart-last-pill"' in etext
    assert 'class="chart-last-text"' in etext
    assert 'class="chart-line" d="' in etext and 'fill="none"' in etext
    assert 'class="chart-axis-tick"' in etext
    assert 'id="chart-line-efficiency-area"' in etext
    assert 'class="chart-hit"' in etext

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert 'class="chart-hit"' in dashboard.text
    assert "data-auto-submit" in client.get("/reports?tab=monthly").text
    html = client.get("/static/app.js").text
    assert "initChartTooltips" in html and "bindAutoSubmit" in html
    assert "data-auto-submit" in html


def test_band_dates_and_monthly_drilldown_view_models(client, cfg, authed):
    """月报时薪分桶附带出门日期、各图表钻取 URL 与结构化提示数据完整。"""
    p1 = make_platform(client, authed, name="钻取平台一")
    p2 = make_platform(client, authed, name="钻取平台二")
    make_shift(client, authed, "2026-03-05", start="20:00", end="22:00")  # 2 小时
    make_order(client, authed, "2026-03-05", p1["id"], accepted_time="21:30",
               amount="35.00", received_amount="30.00")  # 时薪 15.0 -> 10–20
    make_shift(client, authed, "2026-03-06", start="00:00", end="02:00")
    make_order(client, authed, "2026-03-06", p2["id"], accepted_time="00:15",
               amount="58.00", received_amount="50.00")  # 时薪 25.0 -> 20–30，小时 00
    make_shift(client, authed, "2026-03-07", start="20:00", end="22:00")
    make_order(client, authed, "2026-03-07", p1["id"], accepted_time="20:40",
               amount="7.00", received_amount="6.00")  # 时薪 3.0 -> ＜10，小时 20
    cat = make_expense_category(client, authed, name="钻取油费")
    make_expense(client, authed, cat["id"], "2026-03-06", amount="20.00")

    data = client.get("/api/v1/reports/monthly", params={"month": "2026-03"}).json()["data"]
    bands = data["hourly_bands"]["bands"]
    assert bands[0]["dates"] == ["2026-03-07"]
    assert bands[1]["dates"] == ["2026-03-05"]
    assert bands[2]["dates"] == ["2026-03-06"]
    assert bands[3]["dates"] == []
    assert sum(len(b["dates"]) for b in bands) == sum(b["shift_count"] for b in bands) == 3

    from driveops.web import charts as charts_mod
    vm = charts_mod.monthly_charts(data, cfg.currency_symbol, cfg.currency_decimals, month="2026-03")
    # 平台扇区与图例链接及多行 tooltip
    s0 = vm["platform_donut"]["slices"][0]
    assert "platform=" in s0["href"] and "date_from=2026-03-01" in s0["href"] and "date_to=2026-03-31" in s0["href"]
    assert [k for k, _ in s0["tip"]["rows"]] == ["占比", "单量", "扣费", "单均到账"]
    assert vm["platform_donut"]["legend"][0]["href"] == s0["href"]
    # 支出分类链接
    c0 = vm["category_donut"]["slices"][0]
    assert f"category={cat['id']}" in c0["href"]
    assert [k for k, _ in c0["tip"]["rows"]] == ["占比", "笔数"]

    # 时段链接：00 点 hour=0 不被真值逻辑吞掉；空档小时不生成跳转链接
    non_empty_links = {r["row_key"]: r["href"] for r in vm["hours"]["rows"] if r["href"]}
    assert non_empty_links["hour-0"].endswith("hour=0")
    assert non_empty_links["hour-21"].endswith("hour=21")
    idle = vm["hours"]["rows"][12]  # 12 时无订单
    assert idle["href"] is None and idle["tip"]["hint"] == ""

    # 时薪分桶行可选并带服务端下发的日期列表
    brows = vm["hourly_bands"]["rows"]
    assert [r["dates"] for r in brows[:3]] == [["2026-03-07"], ["2026-03-05"], ["2026-03-06"]]
    assert brows[3]["selectable"] is False

    # 无归属分类兜底显示「未分类」并链接 category=none
    none_cat = charts_mod.monthly_charts(
        {"by_category": [{"category_id": None, "category_name": "", "amount": "10.00",
                          "amount_minor": 1000, "expense_count": 1}]},
        "¥", 2, month="2026-03",
    )["category_donut"]
    assert none_cat["slices"][0]["tip"]["title"] == "未分类"
    assert none_cat["slices"][0]["href"].endswith("category=none")


def test_interactive_slots_and_efficiency_currency_symbol():
    """折线整列槽位覆盖断线月，效率图金额显示与末端胶囊补全货币符号。"""
    data = {"months": [
        {"month": "2026-01", "hourly": "12.5", "orders_per_shift": "4.0", "received_per_order": "30.00"},
        {"month": "2026-02", "hourly": None, "orders_per_shift": None, "received_per_order": None},
        {"month": "2026-03", "hourly": "20.0", "orders_per_shift": "6.0", "received_per_order": "36.00"},
    ]}
    c = charts.efficiency_chart(data, "hourly", "¥")
    assert c is not None
    assert c["last_label"]["text"] == "¥20.0"
    assert len(c["slots"]) == 3
    s0, s1, s2 = c["slots"]
    assert s0["href"] == "/reports?tab=monthly&month=2026-01"
    assert s0["tip"]["value"] == "¥12.5"
    # 断线月份：无跳转链接、有提示数据、无跳转引导
    assert s1["has_value"] is False and s1["href"] is None
    assert s1["tip"]["value"] == "暂无数据" and s1["tip"]["hint"] == ""
    assert s2["tip"]["value"] == "¥20.0"

    non_currency = charts.efficiency_chart(data, "orders_per_shift", "¥")
    assert non_currency is not None
    assert non_currency["slots"][0]["tip"]["value"] == "4.0"  # 纯数字指标不加货币符号

    trend = charts.trend_chart(
        [{"month": "2026-01", "net": "0.00", "net_minor": 0},
         {"month": "2026-02", "net": "10.00", "net_minor": 1000}],
        "¥",
    )
    assert trend is not None and len(trend["slots"]) == 2
    assert all(s["href"] for s in trend["slots"])

    # 年度柱链接与富提示（排除当前主指标字段，附其它同口径参考项）
    yc = charts.yearly_chart(
        {"months": [{"month": "2026-01", "net": "100.00", "net_minor": 10000,
                     "received": "120.00", "expenses": "20.00", "card_cost": "0.00",
                     "order_count": 5}]},
        "net", "¥",
    )
    assert yc is not None
    row = yc["rows"][0]
    assert row["href"] == "/reports?tab=monthly&month=2026-01"
    keys = [k for k, _ in row["tip"]["rows"]]
    assert "净入" not in keys and "到账" in keys and "单量" in keys


def test_rendered_interactive_markup_and_unique_ids(client, cfg, authed):
    """渲染后的 SVG 含原生链接、JSON 提示属性、唯一渐变 ID 与分桶联动钩子。"""
    p = make_platform(client, authed, name="渲染交互平台")
    make_shift(client, authed, "2026-03-05", start="20:00", end="22:00")
    make_order(client, authed, "2026-03-05", p["id"], accepted_time="21:10",
               amount="100.00", received_amount="90.00")
    make_shift(client, authed, "2026-04-06", start="20:00", end="22:00")
    make_order(client, authed, "2026-04-06", p["id"], accepted_time="21:40",
               amount="120.00", received_amount="110.00")

    m = client.get("/reports?tab=monthly&month=2026-03").text
    assert '<a class="donut-slice"' in m and '<a class="legend-link"' in m
    assert 'class="donut-active-ring"' in m and "data-donut-slice" in m
    assert '<a class="chart-col" href="/orders?date_from=2026-03-01&amp;date_to=2026-03-31&amp;hour=21"' in m
    assert 'role="button" tabindex="0" aria-pressed="false" data-band-select=' in m
    assert 'data-band-filter-bar hidden' in m and 'data-shift-date="2026-03-05"' in m

    # data-tip 属性可被标准 JSON 解析且包含完整中文结构
    raw_tips = re.findall(r"data-tip='([^']+)'", m)
    assert raw_tips
    decoded = json.loads(html_lib.unescape(raw_tips[0]))
    assert {"title", "value", "rows", "hint"} <= set(decoded.keys())

    for url, default_key in (
        ("/reports?tab=yearly&year=2026", "net"),
        ("/reports?tab=yearly&year=2026&metric=flow", "flow"),
        ("/reports?tab=efficiency&year=2026", "hourly"),
    ):
        text = client.get(url).text
        ids = re.findall(r'\bid="([^"]+)"', text)
        assert len(ids) == len(set(ids)), f"重复 DOM id: {url}"
        panels = re.findall(r'<div class="metric-panel" data-metric-panel="([^"]+)"( hidden)?>', text)
        visible = [key for key, hidden in panels if not hidden]
        assert visible == [default_key]
        assert len(panels) >= 4  # 全部指标面板已预渲染


def test_i18n_keys_for_templates_and_chart_js_exist():
    """模板 t('...') 与图表 JS 静态 i18n 键全部在目录中存在，提示渲染无内联中文。"""
    from driveops import i18n

    root = Path(__file__).resolve().parents[1] / "driveops"
    t_pattern = re.compile(r"\bt\(\s*['\"]([^'\"]+)['\"]\s*(?=[,)])")
    for tpl in (root / "web" / "templates").glob("*.html"):
        for key in t_pattern.findall(tpl.read_text(encoding="utf-8")):
            assert key in i18n.ZH, f"{tpl.name} 引用了不存在的 i18n 键: {key}"

    js = (root / "web" / "static" / "app.js").read_text(encoding="utf-8")
    start = js.index("function initChartTooltips()")
    end = js.index("/* ---------- 自定义日期 / 月份 / 时间选择面板")
    section = js[start:end]
    for key in re.findall(r'T\["([^"]+)"\]', section):
        assert key in i18n.ZH, f"图表 JS 引用了不存在的 i18n 键: {key}"
    for key in re.findall(r'fmt\("([^"]+)"', section):
        assert key in i18n.ZH, f"图表 JS fmt 引用了不存在的 i18n 键: {key}"
    # 用户可见字符串不内联中文（仅注释可含中文）
    for line in section.splitlines():
        stripped = line.strip()
        if "textContent =" in stripped or ".hint =" in stripped:
            assert not re.search(r"[\u4e00-\u9fff]", stripped.split("//")[0]), f"JS 内联中文文案: {stripped}"


def test_crosshair_single_instance_and_motion_a11y(client, authed):
    """折线共享十字准星每图仅一套；减弱动效媒体查询置于末尾且不被后写过渡覆盖。"""
    make_shift(client, authed, "2026-03-05", start="20:00", end="22:00")
    page = client.get("/reports?tab=efficiency&year=2026")
    assert page.status_code == 200
    # 效率折线默认预渲染 4 个指标面板，每个 <svg> 内只有一套十字准星节点
    for svg_part in page.text.split('<svg class="chart-svg"')[1:]:
        svg_html = svg_part.split("</svg>")[0]
        if 'class="chart-crosshair"' in svg_html:
            assert svg_html.count('class="chart-crosshair"') == 1
            assert svg_html.count("chart-guide-line") == 1
            assert svg_html.count("chart-dot-float-core") == 1
            assert "data-band-x=" in svg_html

    css = client.get("/static/app.css").text
    reduced_pos = css.rindex("@media (prefers-reduced-motion: reduce)")
    track_pos = css.index(".chart-dot-track")
    assert reduced_pos > track_pos  # 末尾覆盖层必须晚于图表轨道过渡规则
    tail = css[reduced_pos:]
    assert "transition: none !important" in tail
    assert "translate3d" in css and ".chart-tooltip.no-anim" in css
