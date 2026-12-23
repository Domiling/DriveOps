"""服务端内联 SVG 图表视图模型（纯几何计算，无业务口径）。

图表只负责把已有聚合数据转换成 SVG 所需的坐标与文本，全部使用
``Decimal``（不引入 float，不依赖第三方图表库）。业务口径仍由
``services/reports.py`` 等聚合函数定义，本模块不重复查询数据库。
"""

from __future__ import annotations

import unicodedata
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from urllib.parse import urlencode

from .. import i18n
from ..timeutil import month_range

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
_Y_LEFT = Decimal("58")
_Y_RIGHT = Decimal("584")
_Y_TOP = Decimal("20")
_Y_BOTTOM = Decimal("176")
_Y_LABEL_Y = Decimal("208")
_Y_TICK_X = _Y_LEFT - Decimal("8")
_TICK_TEXT_OFFSET = Decimal("3.5")

# 工作台迷你趋势图的紧凑高度参数。
_Y_COMPACT_HEIGHT = Decimal("130")
_Y_COMPACT_TOP = Decimal("14")
_Y_COMPACT_BOTTOM = Decimal("96")
_Y_COMPACT_LABEL_Y = Decimal("118")

# 坐标轴刻度目标数量（1/2/5×10ⁿ 好看刻度）。
_AXIS_TARGET_TICKS = 4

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

# 效率指标中带货币符号前缀的项（其余为单量/分钟等纯数字）。
_EFFICIENCY_CURRENCY_METRICS = {"hourly", "received_per_order"}

# ---------- 环形图（饼图）分类色板 ----------
#
# 8 色循环：SVG 扇区用类名 chart-slice-{i} 取 CSS 变量（随明暗主题切换），
# 内联 stroke 十六进制仅作样式表未加载时的兜底；HTML 图例色块的配色
# 完全走 CSS（见 app.css 的 .legend-swatch 规则），不写内联颜色。
_SLICE_COUNT = 8
_SLICE_FALLBACKS = (
    "#2563eb", "#0891b2", "#059669", "#d97706",
    "#dc2626", "#7c3aed", "#db2777", "#64748b",
)


def slice_color_class(index: int) -> str:
    """按序号取环形图/图例的分类色类名（8 色循环）。"""
    return f"chart-slice-{index % _SLICE_COUNT}"


def slice_fallback(index: int) -> str:
    """与 slice_color_class 对应的内联兜底色。"""
    return _SLICE_FALLBACKS[index % _SLICE_COUNT]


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


# ---------- 交互视图数据（tooltip / 钻取链接 / 联动键） ----------


def _tip(title: str, value: str, rows: list[tuple[str, str]] | None = None, hint: str = "") -> dict:
    """构造结构化悬浮提示数据；前端只负责渲染文本节点，不做金额运算。"""
    return {
        "title": title,
        "value": value,
        "rows": [[label, text] for label, text in (rows or [])],
        "hint": hint,
    }


def _money_text(raw: object, currency_symbol: str) -> str:
    """把已格式化的金额字符串补上货币符号；空值或占位符统一显示 —。"""
    if raw is None:
        return "—"
    text = str(raw).strip()
    if not text or text == "—":
        return "—"
    return f"{currency_symbol}{text}"


def _month_bounds(month: object) -> tuple[str, str] | None:
    """由 YYYY-MM 推导含首尾的自然月日期范围；非法或缺失返回 None。"""
    text = str(month or "").strip()
    if len(text) != 7 or text[4] != "-" or not text[:4].isdigit() or not text[5:7].isdigit():
        return None
    year, mon = int(text[:4]), int(text[5:7])
    if not (1 <= mon <= 12) or year < 1:
        return None
    return month_range(date(year, mon, 1))


def _monthly_url(month: object) -> str | None:
    """跳转到指定月份月度结算页的 URL。"""
    bounds = _month_bounds(month)
    if bounds is None:
        return None
    return "/reports?" + urlencode({"tab": "monthly", "month": str(month).strip()})


# ---------- 坐标轴刻度与数字格式化（全部 Decimal） ----------


def _nice_step(span: Decimal, target: int = _AXIS_TARGET_TICKS) -> Decimal:
    """按 1/2/5×10ⁿ 规则选出“好看”的刻度步长。"""
    if span <= 0:
        return Decimal(1)
    rough = span / Decimal(target)
    exponent = rough.adjusted()
    base = Decimal(1).scaleb(exponent)
    fraction = rough / base
    if fraction <= 1:
        mantissa = Decimal(1)
    elif fraction <= 2:
        mantissa = Decimal(2)
    elif fraction <= 5:
        mantissa = Decimal(5)
    else:
        mantissa = Decimal(10)
    return mantissa * base


def _axis_bounds(
    low: Decimal, high: Decimal
) -> tuple[Decimal, Decimal, list[Decimal]]:
    """把数据值域扩展到好看刻度边界，返回 (轴最小, 轴最大, 刻度列表)。"""
    if high <= low:
        high = low + Decimal(1)
    step = _nice_step(high - low)
    axis_low = (low / step).to_integral_value(rounding=ROUND_FLOOR) * step
    axis_high = (high / step).to_integral_value(rounding=ROUND_CEILING) * step
    if axis_high == axis_low:
        axis_high = axis_low + step
    ticks: list[Decimal] = []
    value = axis_low
    # 正常范围最多约 6 个刻度；上限保护避免异常输入导致死循环。
    while value <= axis_high and len(ticks) < 50:
        ticks.append(value)
        value += step
    return axis_low, axis_high, ticks


def _strip_decimal(value: Decimal, places: int) -> str:
    """按指定小数位四舍五入并去掉无意义的尾随 0。"""
    quantum = Decimal(1).scaleb(-places)
    quantized = value.quantize(quantum, rounding=ROUND_HALF_UP)
    if quantized == 0:
        quantized = Decimal(0)
    text = format(quantized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _group_digits(text: str) -> str:
    """给十进制字符串的整数部分添加千分位分隔符（保留负号与小数）。"""
    negative = text.startswith("-")
    body = text[1:] if negative else text
    integer, dot, fraction = body.partition(".")
    grouped = f"{int(integer):,}" if integer else "0"
    result = grouped + (dot + fraction if dot else "")
    return f"-{result}" if negative else result


def _format_number(value: Decimal, places: int = 2) -> str:
    """格式化刻度数字：去尾随 0 并加千分位。"""
    return _group_digits(_strip_decimal(value, places))


def _format_tick(value: Decimal, prefix: str = "") -> str:
    """坐标轴刻度文本：大额自动切换为万/亿单位，避免左侧标签挤压绘图区。"""
    abs_value = abs(value)
    suffix = ""
    scaled = value
    if abs_value >= Decimal("100000000"):
        scaled = value / Decimal("100000000")
        suffix = i18n.t("chart.unit_yi")
    elif abs_value >= Decimal("10000"):
        scaled = value / Decimal("10000")
        suffix = i18n.t("chart.unit_wan")
    return f"{prefix}{_format_number(scaled)}{suffix}"


def _compact_label(value: Decimal, prefix: str = "") -> str:
    """柱顶数值标签的精简文本（精确值保留在悬浮提示与表格中）。"""
    abs_value = abs(value)
    if abs_value >= Decimal("10000"):
        return _format_tick(value, prefix)
    places = 0 if abs_value >= 100 else 1
    return f"{prefix}{_format_number(value, places)}"


def _y_ticks(
    tick_values: list[Decimal],
    y_of,
    prefix: str,
) -> tuple[list[dict], list[dict]]:
    """把刻度值转换为 SVG 文本坐标；同时返回不含零线的网格线列表。"""
    zero = Decimal(0)
    ticks: list[dict] = []
    grids: list[dict] = []
    for value in tick_values:
        y = y_of(value)
        tick = {
            "value": _num(value),
            "label": _format_tick(value, prefix),
            "y": _num(y),
            "text_y": _num(y + _TICK_TEXT_OFFSET),
        }
        ticks.append(tick)
        if value != zero:
            grids.append(tick)
    return ticks, grids


# ---------- 三种图表视图模型 ----------


def horizontal_bars(
    items: list[dict],
    *,
    caption: str,
    aria_label: str,
    gradient_id: str = "chart-hbar",
) -> dict | None:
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
            "hit_y": _num(row_top),
            "ax": _num(_BAR_X + bar_w),
            "ay": _num(row_top + _ROW_HEIGHT / Decimal(2)),
            "tip": item.get("tip"),
            "dates": item.get("dates") or [],
            "selectable": bool(item.get("selectable")),
            "band_index": item.get("band_index"),
        })

    height = _PAD_Y * Decimal(2) + _ROW_HEIGHT * Decimal(len(rows))
    return {
        "caption": caption,
        "aria_label": aria_label,
        "gradient_id": gradient_id,
        "width": _num(_WIDTH),
        "height": _num(height),
        "hit_width": _num(_WIDTH),
        "hit_height": _num(_ROW_HEIGHT),
        "label_x": _num(_LABEL_X),
        "bar_x": _num(_BAR_X),
        "track_width": _num(_TRACK_WIDTH),
        "value_x": _num(_VALUE_X),
        "bar_height": _num(_BAR_HEIGHT),
        "rows": rows,
    }


def vertical_bars(
    items: list[dict],
    *,
    caption: str,
    aria_label: str,
    axis_prefix: str = "",
    gradient_id: str = "chart-vbar",
) -> dict | None:
    """构造纵向柱状图视图模型（支持负值，以 0 为基线）。

    每个元素需包含：``label``（横轴短标签）、``value``（数值，可为负）、
    ``title``（悬浮提示与无障碍文本）；可选 ``display`` 存在且值非零时
    在柱顶/柱底绘制精简数值标签。无数据或全为 0 时返回 None。
    """
    if not items:
        return None
    values = [_decimal(item["value"]) for item in items]
    if all(value == 0 for value in values):
        return None

    zero = Decimal(0)
    raw_min = min(zero, min(values))
    raw_max = max(zero, max(values))
    axis_low, axis_high, tick_values = _axis_bounds(raw_min, raw_max)
    span = axis_high - axis_low
    plot_width = _Y_RIGHT - _Y_LEFT
    plot_height = _Y_BOTTOM - _Y_TOP
    slot_width = plot_width / Decimal(len(items))
    bar_width = slot_width * Decimal("0.55")

    def _y_of(value: Decimal) -> Decimal:
        return _Y_TOP + (axis_high - value) / span * plot_height

    zero_y = _y_of(zero)
    y_ticks, grid_ticks = _y_ticks(tick_values, _y_of, axis_prefix)
    rows: list[dict] = []
    x_labels: list[dict] = []
    for index, (item, value) in enumerate(zip(items, values)):
        center = _Y_LEFT + (Decimal(index) + Decimal("0.5")) * slot_width
        x_labels.append({"label": item["label"], "x": _num(center)})
        top = _y_of(max(value, zero))
        bottom = _y_of(min(value, zero))
        row = {
            "title": item["title"],
            "x": _num(center - bar_width / Decimal(2)),
            "y": _num(top),
            "width": _num(bar_width),
            "height": _num(max(bottom - top, zero)),
            "negative": value < zero,
            "value_label": None,
            "label_x": _num(center),
            "label_y": "",
            "hit_x": _num(center - slot_width / Decimal(2)),
            "hit_w": _num(slot_width),
            "ax": _num(center),
            "ay": _num(top if value >= zero else bottom),
            "href": item.get("href"),
            "tip": item.get("tip"),
            "row_key": item.get("row_key"),
        }
        if item.get("display") is not None and value != zero:
            row["value_label"] = _compact_label(value, axis_prefix)
            if value > zero:
                row["label_y"] = _num(max(top - Decimal("5"), Decimal("10")))
            else:
                row["label_y"] = _num(bottom + Decimal("13"))
        rows.append(row)

    return {
        "caption": caption,
        "aria_label": aria_label,
        "gradient_id": gradient_id,
        "width": _num(_Y_WIDTH),
        "height": _num(_Y_HEIGHT),
        "plot_left": _num(_Y_LEFT),
        "plot_right": _num(_Y_RIGHT),
        "plot_top": _num(_Y_TOP),
        "plot_bottom": _num(_Y_BOTTOM),
        "plot_height": _num(_Y_BOTTOM - _Y_TOP),
        "zero_y": _num(zero_y),
        "label_y": _num(_Y_LABEL_Y),
        "tick_x": _num(_Y_TICK_X),
        "y_ticks": y_ticks,
        "grid_ticks": grid_ticks,
        "rows": rows,
        "x_labels": x_labels,
    }


def line_chart(
    items: list[dict],
    *,
    caption: str,
    aria_label: str,
    compact: bool = False,
    axis_prefix: str = "",
    gradient_id: str = "chart-line",
) -> dict | None:
    """构造折线图视图模型；value 为 None 的月份断开折线、不补 0。

    每个元素需包含：``label``（横轴短标签）、``value``（数值或 None）、
    ``title``（非空点的悬浮提示与无障碍文本）；可选 ``display`` 用于最后
    一个数据点的数值胶囊标签。全部为 None 时返回 None。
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
    raw_min = min(zero, min(present))
    raw_max = max(zero, max(present))
    axis_low, axis_high, tick_values = _axis_bounds(raw_min, raw_max)
    span = axis_high - axis_low
    plot_width = _Y_RIGHT - _Y_LEFT
    plot_height = bottom - top
    slot_width = plot_width / Decimal(len(items))

    def _y_of(value: Decimal) -> Decimal:
        return top + (axis_high - value) / span * plot_height

    zero_y = _y_of(zero)
    zero_y_text = _num(zero_y)
    last_index = max(index for index, value in enumerate(parsed) if value is not None)

    points: list[dict] = []
    segments: list[list[tuple[str, str, Decimal, str | None]]] = []
    current: list[tuple[str, str, Decimal, str | None]] = []
    x_labels: list[dict] = []
    last_entry: tuple[str, str, Decimal, str | None] | None = None
    slot_anchors: list[tuple[str, str, bool]] = []
    for index, (item, value) in enumerate(zip(items, parsed)):
        center = _Y_LEFT + (Decimal(index) + Decimal("0.5")) * slot_width
        x_labels.append({"label": item["label"], "x": _num(center)})
        if value is None:
            slot_anchors.append((_num(center), _num(zero_y), False))
            if current:
                segments.append(current)
                current = []
            continue
        x_text = _num(center)
        y_text = _num(_y_of(value))
        slot_anchors.append((x_text, y_text, True))
        display = item.get("display")
        entry = (x_text, y_text, value, display)
        points.append({
            "x": x_text,
            "y": y_text,
            "title": item["title"],
            "last": index == last_index,
            "r": "5" if index == last_index else "3.5",
            "hit_r": "14",
        })
        current.append(entry)
        if index == last_index:
            last_entry = entry
    if current:
        segments.append(current)

    paths = [
        "M " + segment[0][0] + " " + segment[0][1]
        + "".join(f" L {point[0]} {point[1]}" for point in segment[1:])
        for segment in segments
        if len(segment) >= 2
    ]

    # 正/负分区间的渐变面积：跨零线的连线不填充，避免视觉误导。
    area_positive: list[str] = []
    area_negative: list[str] = []
    for segment in segments:
        run: list[tuple[str, str, Decimal, str | None]] = []
        run_positive = segment[0][2] >= zero
        for entry in segment:
            entry_positive = entry[2] >= zero
            if entry_positive != run_positive:
                if len(run) >= 2:
                    target = area_positive if run_positive else area_negative
                    target.append(_area_path(run, zero_y_text))
                run = []
                run_positive = entry_positive
            run.append(entry)
        if len(run) >= 2:
            target = area_positive if run_positive else area_negative
            target.append(_area_path(run, zero_y_text))

    y_ticks: list[dict] = []
    grid_ticks: list[dict] = []
    if not compact:
        y_ticks, grid_ticks = _y_ticks(tick_values, _y_of, axis_prefix)

    last_label = None
    if last_entry is not None and last_entry[3]:
        last_label = _last_label(*last_entry)

    # 整列交互槽位：覆盖包括 None（断线）月份在内的全部横轴档位，
    # 前端按槽位吸附参考线与 tooltip，避免只在圆点小热区可交互。
    slots: list[dict] = []
    for index, (item, _value) in enumerate(zip(items, parsed)):
        ax, ay, has_value = slot_anchors[index]
        slots.append({
            "index": index,
            "x": ax,
            "y": ay,
            "hit_x": _num(_Y_LEFT + Decimal(index) * slot_width),
            "slot_w": _num(slot_width),
            "has_value": has_value,
            "href": item.get("href") if has_value else None,
            "tip": item.get("tip"),
            "row_key": item.get("row_key"),
        })

    return {
        "caption": caption,
        "aria_label": aria_label,
        "gradient_id": gradient_id,
        "compact": compact,
        "width": _num(_Y_WIDTH),
        "height": _num(height),
        "plot_left": _num(_Y_LEFT),
        "plot_right": _num(_Y_RIGHT),
        "plot_top": _num(top),
        "plot_bottom": _num(bottom),
        "plot_height": _num(plot_height),
        "slot_w": _num(slot_width),
        "zero_y": zero_y_text,
        "label_y": _num(label_y),
        "tick_x": _num(_Y_TICK_X),
        "y_ticks": y_ticks,
        "grid_ticks": grid_ticks,
        "paths": paths,
        "area_positive": area_positive,
        "area_negative": area_negative,
        "points": points,
        "slots": slots,
        "last_label": last_label,
        "x_labels": x_labels,
    }


def _area_path(entries: list[tuple[str, str, Decimal, str | None]], zero_y: str) -> str:
    """由同号连续点构造折线到零线的闭合面积路径。"""
    first = entries[0]
    last = entries[-1]
    middle = "".join(f" L {entry[0]} {entry[1]}" for entry in entries)
    return f"M {first[0]} {zero_y}{middle} L {last[0]} {zero_y} Z"


def _last_label(
    x_text: str, y_text: str, _value: Decimal, display: str
) -> dict:
    """构造折线最后一点的数值胶囊位置（自动避让顶部与右侧边界）。"""
    units = sum(_char_units(ch) for ch in display)
    width = Decimal(units) * Decimal("6.4") + Decimal("16")
    height = Decimal("19")
    x = Decimal(x_text)
    y = Decimal(y_text)
    rect_x = min(max(x - width / Decimal(2), _Y_LEFT), _Y_RIGHT - width)
    rect_y = y - Decimal("30")
    if rect_y < Decimal("2"):
        rect_y = y + Decimal("12")
    return {
        "text": display,
        "rect_x": _num(rect_x),
        "rect_y": _num(rect_y),
        "width": _num(width),
        "height": _num(height),
        "rx": "9.5",
        "text_x": _num(rect_x + width / Decimal(2)),
        "text_y": _num(rect_y + Decimal("13.5")),
    }


# ---------- 适配器与指标切换 ----------


def donut(
    items: list[dict],
    *,
    aria_label: str,
    center_value: str,
    center_label: str,
    legend: list[dict] | None = None,
    gradient_id: str = "chart-donut",
) -> dict | None:
    """环形图（饼图）视图模型：stroke-dasharray 扇区，纯 Decimal 几何。

    每个元素需包含 ``label``、``value``（数值，字符串或 Decimal）、
    ``title``（扇区悬浮提示与无障碍文本）。value ≤ 0 的项不参与分环；
    无正数项或空列表返回 None，由模板显示空状态。扇区颜色通过
    ``chart-slice-{i}`` 类名走 CSS 变量（随主题切换），``fallback`` 为
    样式表未加载时的内联兜底色。
    """
    if not items:
        return None
    rows: list[tuple[dict, Decimal]] = []
    for item in items:
        value = _decimal(item["value"])
        if value > 0:
            rows.append((item, value))
    if not rows:
        return None
    total = sum(value for _, value in rows)

    size = Decimal(180)
    center = size / Decimal(2)
    radius = Decimal(70)
    ring = Decimal(26)
    circumference = Decimal("3.141592653589793") * radius * Decimal(2)

    slices: list[dict] = []
    cumulative = Decimal(0)
    for index, (item, value) in enumerate(rows):
        dash = value / total * circumference
        pct = (value / total * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        slices.append({
            "title": item["title"],
            "class": slice_color_class(index),
            "fallback": slice_fallback(index),
            "dash": _num(dash),
            "gap": _num(circumference - dash),
            "offset": _num(-cumulative),
            "percent": _format_number(pct, 1) + "%",
            "index": index,
            "tip": item.get("tip"),
            "href": item.get("href"),
            "center_label": item.get("center_label") or _format_number(pct, 1) + "%",
        })
        cumulative += dash

    return {
        "aria_label": aria_label,
        "gradient_id": gradient_id,
        "size": _num(size),
        "center": _num(center),
        "center_value_y": _num(center),
        "center_label_y": _num(center + Decimal(18)),
        "radius": _num(radius),
        "ring": _num(ring),
        "ring_active": _num(ring + Decimal(6)),
        "center_value": center_value,
        "center_label": center_label,
        "slices": slices,
        "legend": legend or [],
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


def monthly_charts(
    data: dict,
    currency_symbol: str,
    decimals: int = 2,
    month: str | None = None,
) -> dict:
    """月度数据看板的图表视图模型。

    平台到账与支出分类用环形图 + 图例（含占比、扣费与单均到账），
    接单时段分布用 24 档纵向柱状图（横轴每 3 小时一个刻度），班次
    时薪分布保留横向条形图。数值优先取整数最小单位，仅有带千分位
    的格式化字符串（旧数据形状）时回退解析。交互所需的 tooltip 文本、
    钻取链接与分桶日期均在此由服务端生成。
    """
    month_value = month or (data.get("summary") or {}).get("month")
    bounds = _month_bounds(month_value)
    percent_label = i18n.t("chart.percent")

    platform_rows = data.get("by_platform") or []
    received_total = sum(
        _value_decimal(row, "received", "received_minor", decimals)
        for row in platform_rows
    ) if platform_rows else Decimal(0)

    # 环形图只收正数项；图例与扇区共用同一套序号与配色。
    donut_items = []
    legend = []
    for row in platform_rows:
        value = _value_decimal(row, "received", "received_minor", decimals)
        if value <= 0:
            continue
        display = f"{currency_symbol}{row['received']}"
        per_order = row.get("received_per_order") or "—"
        deduction_text = row.get("deduction") or "0.00"
        percent = _percent_text(value, received_total)
        platform_id = row.get("platform_id")
        href = None
        if bounds and platform_id is not None:
            href = "/orders?" + urlencode({
                "date_from": bounds[0], "date_to": bounds[1], "platform": platform_id,
            })
        tip = _tip(
            row["platform_name"],
            display,
            [
                (percent_label, percent),
                (i18n.t("reports.order_count"), str(row.get("order_count") or 0)),
                (i18n.t("reports.deduction"), _money_text(deduction_text, currency_symbol)),
                (i18n.t("reports.received_per_order"), _money_text(per_order, currency_symbol)),
            ],
            i18n.t("chart.open_orders") if href else "",
        )
        donut_items.append({
            "label": row["platform_name"],
            "value": value,
            "title": i18n.t(
                "reports.chart_platform_slice_title",
                label=row["platform_name"], value=display,
            ),
            "tip": tip,
            "href": href,
            "center_label": percent,
        })
        legend.append({
            "name": row["platform_name"],
            "color_class": slice_color_class(len(legend)),
            "main": row["received"],
            "main_prefix": currency_symbol,
            "percent": percent,
            "meta": i18n.t(
                "reports.legend_platform_meta",
                n=row.get("order_count") or 0, deduction=deduction_text, per_order=per_order,
            ),
            "href": href,
            "tip": tip,
        })

    category_rows = data.get("by_category") or []
    expense_total = sum(
        _value_decimal(row, "amount", "amount_minor", decimals)
        for row in category_rows
    ) if category_rows else Decimal(0)
    category_items = []
    category_legend = []
    for row in category_rows:
        value = _value_decimal(row, "amount", "amount_minor", decimals)
        if value <= 0:
            continue
        label = row["category_name"] or i18n.t("expenses.category_none")
        display = f"{currency_symbol}{row['amount']}"
        percent = _percent_text(value, expense_total)
        category_id = row.get("category_id")
        href = None
        if bounds:
            href = "/expenses?" + urlencode({
                "date_from": bounds[0],
                "date_to": bounds[1],
                "category": category_id if category_id is not None else "none",
            })
        tip = _tip(
            label,
            display,
            [
                (percent_label, percent),
                (i18n.t("reports.expense_count"), str(row.get("expense_count") or 0)),
            ],
            i18n.t("chart.open_expenses") if href else "",
        )
        category_items.append({
            "label": label,
            "value": value,
            "title": i18n.t("reports.chart_row_title", label=label, value=display),
            "tip": tip,
            "href": href,
            "center_label": percent,
        })
        category_legend.append({
            "name": label,
            "color_class": slice_color_class(len(category_legend)),
            "main": row["amount"],
            "main_prefix": currency_symbol,
            "percent": percent,
            "meta": i18n.t("reports.legend_category_meta", n=row.get("expense_count") or 0),
            "href": href,
            "tip": tip,
        })

    received_caption = i18n.t("reports.chart_platform_received")
    category_caption = i18n.t("reports.chart_category_amount")

    # 接单时段分布：24 档纵向柱状图，横轴每 3 小时一个刻度；
    # 空档保留占位（值为 0，不出柱），悬浮提示说明无订单。
    hours_items = []
    for row in data.get("hours") or []:
        hour_text = row["hour"]
        hour_int = int(hour_text)
        order_count = row["order_count"]
        received_display = f"{currency_symbol}{row['received']}"
        if order_count:
            title = i18n.t(
                "reports.chart_hour_title",
                h=hour_text, received=received_display,
                n=order_count, per_order=row["received_per_order"] or "—",
            )
        else:
            title = i18n.t("reports.chart_hour_idle", h=hour_text)
        href = None
        if bounds and order_count:
            href = "/orders?" + urlencode({
                "date_from": bounds[0], "date_to": bounds[1], "hour": hour_int,
            })
        tip = _tip(
            i18n.t("chart.hour_title", h=hour_text),
            received_display,
            [
                (i18n.t("reports.order_count"), str(order_count)),
                (i18n.t("reports.received_per_order"), _money_text(row.get("received_per_order"), currency_symbol)),
            ],
            i18n.t("chart.open_orders") if href else "",
        )
        hours_items.append({
            "label": hour_text if hour_int % 3 == 0 else "",
            "value": _value_decimal(row, "received", "received_minor", decimals),
            "title": title,
            "href": href,
            "tip": tip,
            "row_key": f"hour-{hour_int}",
        })
    hours_chart = vertical_bars(
        hours_items,
        caption="",
        aria_label=i18n.t("reports.hours_title"),
        axis_prefix=currency_symbol,
        gradient_id="chart-vbar-hours",
    )

    # 班次时薪分布：只有存在可计算时薪的班次时才出图。
    band_rows = (data.get("hourly_bands") or {}).get("bands") or []
    band_items = []
    if band_rows and sum(row["shift_count"] for row in band_rows) > 0:
        for band_index, row in enumerate(band_rows):
            display = i18n.t("reports.band_count", n=row["shift_count"])
            selectable = row["shift_count"] > 0
            band_items.append({
                "label": row["label"],
                "value": row["shift_count"],
                "display": display,
                "title": i18n.t("reports.chart_row_title", label=row["label"], value=display),
                "tip": _tip(
                    i18n.t("chart.band_title", label=row["label"]),
                    display,
                    [],
                    i18n.t("chart.filter_band") if selectable else "",
                ),
                "selectable": selectable,
                "dates": row.get("dates") or [],
                "band_index": band_index,
            })
    band_caption = i18n.t("reports.chart_hourly_bands")

    return {
        "platform_donut": donut(
            donut_items,
            aria_label=received_caption,
            center_value=f"{currency_symbol}{_center_total(received_total)}",
            center_label=i18n.t("reports.donut_total_received"),
            legend=legend,
        ),
        "platform_legend": legend,
        "category_donut": donut(
            category_items,
            aria_label=category_caption,
            center_value=f"{currency_symbol}{_center_total(expense_total)}",
            center_label=i18n.t("reports.donut_total_expense"),
            legend=category_legend,
        ),
        "category_legend": category_legend,
        "hours": hours_chart,
        "hourly_bands": horizontal_bars(
            band_items,
            caption=band_caption,
            aria_label=band_caption,
            gradient_id="chart-hbar-hourly-bands",
        ),
    }


def _center_total(total: Decimal) -> str:
    """环形图中心总额文本：带千分位、固定两位小数。"""
    quantized = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return _group_digits(format(quantized, "f"))


def _percent_text(part: Decimal, total: Decimal) -> str:
    """图例占比文本：part ÷ total × 100，保留 1 位小数。"""
    if total <= 0:
        return "0%"
    pct = (part / total * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return _format_number(pct, 1) + "%"


def yearly_chart(data: dict, metric: str, currency_symbol: str, decimals: int = 2) -> dict | None:
    """年度汇总页的月度柱状图视图模型（支持指标切换与月度钻取）。"""
    label_key = dict(YEARLY_METRICS).get(metric, YEARLY_METRICS[0][1])
    metric_label = i18n.t(label_key)
    items: list[dict] = []
    # tooltip 参考行候选：均为年度报表已返回的同口径字段，排除当前主指标避免重复。
    extra_money_fields = ("received", "expenses", "card_cost", "net")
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
        href = _monthly_url(month)
        tip_rows: list[tuple[str, str]] = []
        for key in extra_money_fields:
            if key == metric or row.get(key) is None:
                continue
            tip_rows.append((i18n.t(f"reports.{key}"), _money_text(row[key], currency_symbol)))
        if row.get("order_count") is not None:
            tip_rows.append((i18n.t("reports.order_count"), str(row["order_count"])))
        items.append({
            "label": month[-2:],
            "value": value,
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=month, value=display),
            "href": href,
            "tip": _tip(month, display, tip_rows, i18n.t("chart.open_month") if href else ""),
            "row_key": month,
        })
    caption = i18n.t("reports.chart_yearly_caption", metric=metric_label)
    return vertical_bars(
        items,
        caption=caption,
        aria_label=caption,
        axis_prefix=currency_symbol,
        gradient_id="chart-vbar-yearly",
    )


def efficiency_chart(
    data: dict, metric: str, currency_symbol: str = ""
) -> dict | None:
    """效率分析页的逐月折线图视图模型（无数据月份断线，但保留空档交互）。"""
    label_key = dict(EFFICIENCY_METRICS).get(metric, EFFICIENCY_METRICS[0][1])
    metric_label = i18n.t(label_key)
    prefix = currency_symbol if metric in _EFFICIENCY_CURRENCY_METRICS else ""
    items: list[dict] = []
    for row in data.get("months", []):
        month = row["month"]
        raw = row.get(metric)
        # 主值带指标对应的货币符号；纯数字指标（班均单量/单均分钟）保持原字符串。
        display = f"{prefix}{raw}" if raw is not None else None
        href = _monthly_url(month) if raw is not None else None
        tip_rows: list[tuple[str, str]] = []
        for m_key, m_label_key in EFFICIENCY_METRICS:
            if m_key == metric and raw is not None:
                continue
            m_raw = row.get(m_key)
            if m_raw is None:
                continue
            m_prefix = currency_symbol if m_key in _EFFICIENCY_CURRENCY_METRICS else ""
            tip_rows.append((i18n.t(m_label_key), f"{m_prefix}{m_raw}"))
        tip = _tip(
            month,
            display if display is not None else i18n.t("chart.no_data"),
            tip_rows,
            i18n.t("chart.open_month") if href else "",
        )
        items.append({
            "label": month[-2:],
            "value": None if raw is None else _decimal(raw),
            "display": display,
            "title": (
                i18n.t("reports.chart_row_title", label=month, value=display)
                if display is not None else None
            ),
            "href": href,
            "tip": tip,
            "row_key": month,
        })
    caption = i18n.t("reports.chart_efficiency_caption", metric=metric_label)
    return line_chart(
        items,
        caption=caption,
        aria_label=caption,
        axis_prefix=prefix,
        gradient_id="chart-line-efficiency",
    )


def trend_chart(series: list[dict], currency_symbol: str, decimals: int = 2) -> dict | None:
    """工作台迷你趋势图：最近 N 个自然月净入折线（紧凑尺寸）。"""
    items: list[dict] = []
    for row in series:
        display = f"{currency_symbol}{row['net']}"
        href = _monthly_url(row["month"])
        items.append({
            "label": row["month"][-2:],
            "value": _value_decimal(row, "net", "net_minor", decimals),
            "display": display,
            "title": i18n.t("reports.chart_row_title", label=row["month"], value=display),
            "href": href,
            "tip": _tip(row["month"], display, [], i18n.t("chart.open_month") if href else ""),
            "row_key": row["month"],
        })
    if not items:
        return None
    aria_label = i18n.t("dash.trend_title", n=len(items))
    return line_chart(
        items,
        caption="",
        aria_label=aria_label,
        compact=True,
        axis_prefix=currency_symbol,
        gradient_id="chart-line-trend",
    )
