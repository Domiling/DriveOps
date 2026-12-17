"""服务端内联 SVG 图表视图模型（纯几何计算，无业务口径）。

图表只负责把已有聚合数据转换成 SVG 所需的坐标与文本，全部使用
``Decimal``（不引入 float，不依赖第三方图表库）。业务口径仍由
``services/reports.py`` 等聚合函数定义，本模块不重复查询数据库。
"""

from __future__ import annotations

import unicodedata
from decimal import Decimal, ROUND_HALF_UP

from .. import i18n

# 横向条形图布局参数（SVG 用户单位，与 viewBox 一致）。
_WIDTH = Decimal("600")
_PAD_Y = Decimal("6")
_ROW_HEIGHT = Decimal("36")
_BAR_HEIGHT = Decimal("14")
_LABEL_X = Decimal("164")
_BAR_X = Decimal("176")
_TRACK_WIDTH = Decimal("300")
_VALUE_X = Decimal("590")
_MAX_LABEL_UNITS = 20

_ROUND_2 = Decimal("0.01")

# 纵向柱状图 / 折线图共用的绘图区参数（SVG 用户单位）。
_Y_WIDTH = Decimal("600")
_Y_HEIGHT = Decimal("220")
_Y_LEFT = Decimal("16")
_Y_RIGHT = Decimal("584")
_Y_TOP = Decimal("20")
_Y_BOTTOM = Decimal("176")
_Y_LABEL_Y = Decimal("198")

# 工作台迷你趋势图的紧凑高度参数。
_Y_COMPACT_HEIGHT = Decimal("130")
_Y_COMPACT_TOP = Decimal("14")
_Y_COMPACT_BOTTOM = Decimal("96")
_Y_COMPACT_LABEL_Y = Decimal("118")

# 各报表页签可切换的指标：键为查询参数值，值为 i18n 标签键。
YEARLY_METRICS: tuple[tuple[str, str], ...] = (
    ("net", "reports.net"),
    ("received", "reports.received"),
    ("flow", "reports.flow"),
    ("expenses", "reports.expenses"),
    ("card_cost", "reports.card_cost"),
)
EFFICIENCY_METRICS: tuple[tuple[str, str], ...] = (
    ("hourly", "reports.hourly"),
    ("orders_per_shift", "reports.orders_per_shift"),
    ("received_per_order", "reports.received_per_order"),
    ("minutes_per_order", "reports.minutes_per_order"),
)


def _num(value: Decimal) -> str:
    """把 Decimal 坐标/宽度格式化为紧凑的十进制字符串。"""
    text = format(value.quantize(_ROUND_2, rounding=ROUND_HALF_UP), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _char_units(ch: str) -> int:
    """估算字符显示宽度：全角/宽字符按 2，其余按 1。"""
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def truncate_label(label: str, max_units: int = _MAX_LABEL_UNITS) -> str:
    """按显示宽度截断过长标签并追加省略号。"""
    text = (label or "").strip() or "—"
    if sum(_char_units(ch) for ch in text) <= max_units:
        return text
    limit = max(max_units - 1, 0)
    out: list[str] = []
    used = 0
    for ch in text:
        width = _char_units(ch)
        if used + width > limit:
            break
        out.append(ch)
        used += width
    return "".join(out).rstrip() + "…"


def _decimal(value: object) -> Decimal:
    """把数值或格式化金额字符串转换为 Decimal。

    兼容 ``format_minor`` 生成的千分位字符串（如 ``"2,750.43"``、
    ``"-1,234.50"``）；图表几何计算优先使用服务层提供的整数最小单位，
    此处的去逗号只作为对字符串输入的防御。
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise TypeError("boolean is not a chart value")
    if isinstance(value, int):
        return Decimal(value)
    return Decimal(str(value).strip().replace(",", ""))


def _value_decimal(item: dict, raw_key: str, minor_key: str, decimals: int) -> Decimal:
    """优先从整数最小单位读取图表数值，缺失时回退解析格式化字符串。"""
    minor = item.get(minor_key)
    if minor is not None:
        return Decimal(int(minor)).scaleb(-decimals)
    return _decimal(item[raw_key])


def horizontal_bars(items: list[dict], *, caption: str, aria_label: str) -> dict | None:
    """构造横向条形图视图模型。

    每个元素需包含：``label``（完整标签）、``value``（非负数值，字符串或
    Decimal）、``display``（显示在条形末端的格式化文本）、``title``（悬浮
    提示与无障碍文本）。空列表返回 None，由模板显示空状态。
    """
    if not items:
        return None

    values = [_decimal(item["value"]) for item in items]
    max_value = max(values) if values else Decimal(0)
    rows: list[dict] = []
    for index, (item, value) in enumerate(zip(items, values)):
        safe_value = value if value > 0 else Decimal(0)
        bar_w = (
            safe_value / max_value * _TRACK_WIDTH
            if max_value > 0 else Decimal(0)
        )
        row_top = _PAD_Y + Decimal(index) * _ROW_HEIGHT
        bar_y = row_top + (_ROW_HEIGHT - _BAR_HEIGHT) / Decimal(2)
        text_y = row_top + _ROW_HEIGHT / Decimal(2) + Decimal("4.5")
        rows.append({
            "label": truncate_label(item["label"]),
            "title": item["title"],
            "display": item["display"],
            "bar_w": _num(bar_w),
            "bar_y": _num(bar_y),
            "text_y": _num(text_y),
        })

    height = _PAD_Y * Decimal(2) + _ROW_HEIGHT * Decimal(len(rows))
    return {
        "caption": caption,
        "aria_label": aria_label,
        "width": _num(_WIDTH),
        "height": _num(height),
        "label_x": _num(_LABEL_X),
        "bar_x": _num(_BAR_X),
        "track_width": _num(_TRACK_WIDTH),
        "value_x": _num(_VALUE_X),
        "bar_height": _num(_BAR_HEIGHT),
        "rows": rows,
    }


def vertical_bars(items: list[dict], *, caption: str, aria_label: str) -> dict | None:
    """构造纵向柱状图视图模型（支持负值，以 0 为基线）。

    每个元素需包含：``label``（横轴短标签）、``value``（数值，可为负）、
    ``title``（悬浮提示与无障碍文本）。无数据或全为 0 时返回 None。
    """
    if not items:
        return None
    values = [_decimal(item["value"]) for item in items]
    if all(value == 0 for value in values):
        return None

    zero = Decimal(0)
    min_value = min(zero, min(values))
    max_value = max(zero, max(values))
    span = max_value - min_value
    plot_width = _Y_RIGHT - _Y_LEFT
    plot_height = _Y_BOTTOM - _Y_TOP
    slot_width = plot_width / Decimal(len(items))
    bar_width = slot_width * Decimal("0.55")

    def _y_of(value: Decimal) -> Decimal:
        return _Y_TOP + (max_value - value) / span * plot_height

    zero_y = _y_of(zero)
    rows: list[dict] = []
    x_labels: list[dict] = []
    for index, (item, value) in enumerate(zip(items, values)):
        center = _Y_LEFT + (Decimal(index) + Decimal("0.5")) * slot_width
        x_labels.append({"label": item["label"], "x": _num(center)})
        top = _y_of(max(value, zero))
        bottom = _y_of(min(value, zero))
        rows.append({
            "title": item["title"],
            "x": _num(center - bar_width / Decimal(2)),
            "y": _num(top),
            "width": _num(bar_width),
            "height": _num(max(bottom - top, zero)),
            "negative": value < zero,
        })

    return {
        "caption": caption,
        "aria_label": aria_label,
        "width": _num(_Y_WIDTH),
        "height": _num(_Y_HEIGHT),
        "plot_left": _num(_Y_LEFT),
        "plot_right": _num(_Y_RIGHT),
        "zero_y": _num(zero_y),
        "label_y": _num(_Y_LABEL_Y),
        "rows": rows,
        "x_labels": x_labels,
    }


def line_chart(
    items: list[dict], *, caption: str, aria_label: str, compact: bool = False
) -> dict | None:
    """构造折线图视图模型；value 为 None 的月份断开折线、不补 0。

    每个元素需包含：``label``（横轴短标签）、``value``（数值或 None）、
    ``title``（非空点的悬浮提示与无障碍文本）。全部为 None 时返回 None。
    支持负值（以 0 为基线）；``compact=True`` 使用工作台迷你趋势图尺寸。
    """
    if not items:
        return None
    parsed = [
        None if item.get("value") is None else _decimal(item["value"])
        for item in items
    ]
    present = [value for value in parsed if value is not None]
    if not present:
        return None

    if compact:
        height = _Y_COMPACT_HEIGHT
        top = _Y_COMPACT_TOP
        bottom = _Y_COMPACT_BOTTOM
        label_y = _Y_COMPACT_LABEL_Y
    else:
        height = _Y_HEIGHT
        top = _Y_TOP
        bottom = _Y_BOTTOM
        label_y = _Y_LABEL_Y

    zero = Decimal(0)
    min_value = min(zero, min(present))
    max_value = max(zero, max(present))
    if max_value == min_value:
        max_value = zero + Decimal(1)  # 全部为 0 时避免除零：点落在基线上
    span = max_value - min_value
    plot_width = _Y_RIGHT - _Y_LEFT
    plot_height = bottom - top
    slot_width = plot_width / Decimal(len(items))

    def _y_of(value: Decimal) -> Decimal:
        return top + (max_value - value) / span * plot_height

    points: list[dict] = []
    segments: list[list[str]] = []
    current: list[str] = []
    x_labels: list[dict] = []
    for index, (item, value) in enumerate(zip(items, parsed)):
        center = _Y_LEFT + (Decimal(index) + Decimal("0.5")) * slot_width
        x_labels.append({"label": item["label"], "x": _num(center)})
        if value is None:
            if current:
                segments.append(current)
                current = []
            continue
        x_text = _num(center)
        y_text = _num(_y_of(value))
        points.append({
            "x": x_text,
            "y": y_text,
            "title": item["title"],
        })
        current.append(f"{x_text} {y_text}")
    if current:
        segments.append(current)

    paths = [
        "M " + segment[0] + "".join(" L " + point for point in segment[1:])
        for segment in segments
        if len(segment) >= 2
    ]

    return {
        "caption": caption,
        "aria_label": aria_label,
        "width": _num(_Y_WIDTH),
        "height": _num(height),
        "plot_left": _num(_Y_LEFT),
        "plot_right": _num(_Y_RIGHT),
        "zero_y": _num(_y_of(zero)),
        "label_y": _num(label_y),
        "paths": paths,
        "points": points,
        "x_labels": x_labels,
    }


def metric_specs(tab: str) -> tuple[tuple[str, str], ...]:
    """返回页签支持的指标定义；无指标切换的页签返回空元组。"""
    if tab == "yearly":
        return YEARLY_METRICS
    if tab == "efficiency":
        return EFFICIENCY_METRICS
    return ()


def resolve_metric(tab: str, metric: str | None) -> str:
    """校验指标查询参数；缺省或非法值回退到该页签默认指标。"""
    specs = metric_specs(tab)
    if not specs:
        return ""
    keys = [key for key, _ in specs]
    return metric if metric in keys else specs[0][0]


def metric_options(tab: str) -> list[tuple[str, str]]:
    """指标切换链接的 (键, 中文标签) 列表。"""
    return [(key, i18n.t(label_key)) for key, label_key in metric_specs(tab)]


def monthly_charts(data: dict, currency_symbol: str, decimals: int = 2) -> dict:
    """月度结算页的图表视图模型：按平台到账、支出按分类金额。"""
    platform_items = []
    for row in data.get("by_platform", []):
        display = f"{currency_symbol}{row['received']}"
        platform_items.append({
            "label": row["platform_name"],
            "value": _value_decimal(row, "received", "received_minor", decimals),
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=row["platform_name"], value=display),
        })

    category_items = []
    for row in data.get("by_category", []):
        label = row["category_name"] or "—"
        display = f"{currency_symbol}{row['amount']}"
        category_items.append({
            "label": label,
            "value": _value_decimal(row, "amount", "amount_minor", decimals),
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=label, value=display),
        })

    platform_caption = i18n.t("reports.chart_by_platform")
    category_caption = i18n.t("reports.chart_by_category")
    return {
        "platform": horizontal_bars(
            platform_items, caption=platform_caption, aria_label=platform_caption
        ),
        "category": horizontal_bars(
            category_items, caption=category_caption, aria_label=category_caption
        ),
    }


def yearly_chart(data: dict, metric: str, currency_symbol: str, decimals: int = 2) -> dict | None:
    """年度汇总页的月度柱状图视图模型（支持指标切换）。"""
    label_key = dict(YEARLY_METRICS).get(metric, YEARLY_METRICS[0][1])
    metric_label = i18n.t(label_key)
    items: list[dict] = []
    for row in data.get("months", []):
        month = row["month"]
        raw = row.get(metric)
        if raw is None:
            raw = "0"
        minor = row.get(f"{metric}_minor")
        value = (
            Decimal(int(minor)).scaleb(-decimals)
            if minor is not None else _decimal(raw)
        )
        display = f"{currency_symbol}{raw}"
        items.append({
            "label": month[-2:],
            "value": value,
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=month, value=display),
        })
    caption = i18n.t("reports.chart_yearly_caption", metric=metric_label)
    return vertical_bars(items, caption=caption, aria_label=caption)


def efficiency_chart(data: dict, metric: str) -> dict | None:
    """效率分析页的逐月折线图视图模型（无数据月份断线）。"""
    label_key = dict(EFFICIENCY_METRICS).get(metric, EFFICIENCY_METRICS[0][1])
    metric_label = i18n.t(label_key)
    items: list[dict] = []
    for row in data.get("months", []):
        month = row["month"]
        raw = row.get(metric)
        items.append({
            "label": month[-2:],
            "value": None if raw is None else _decimal(raw),
            "display": raw,
            "title": (
                i18n.t("reports.chart_row_title", label=month, value=raw)
                if raw is not None else None
            ),
        })
    caption = i18n.t("reports.chart_efficiency_caption", metric=metric_label)
    return line_chart(items, caption=caption, aria_label=caption)


def trend_chart(series: list[dict], currency_symbol: str, decimals: int = 2) -> dict | None:
    """工作台迷你趋势图：最近 N 个自然月净入折线（紧凑尺寸）。"""
    items: list[dict] = []
    for row in series:
        display = f"{currency_symbol}{row['net']}"
        items.append({
            "label": row["month"][-2:],
            "value": _value_decimal(row, "net", "net_minor", decimals),
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=row["month"], value=display),
        })
    if not items:
        return None
    aria_label = i18n.t("dash.trend_title", n=len(items))
    return line_chart(items, caption="", aria_label=aria_label, compact=True)
