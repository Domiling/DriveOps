"""日期/时间工具。

约定（已在 README 文档化）：
- 业务日期使用本地时间，格式 YYYY-MM-DD；时间为 HH:MM。
- 班次归属其出门日期（"出门日期"）；可以跨午夜。
- 行时间戳（created_at / updated_at / deleted_at）为 UTC ISO-8601。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from . import i18n
from .errors import ApiError

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_RE = re.compile(r"\d{2}:\d{2}")

MINUTES_PER_DAY = 24 * 60


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def format_local_timestamp(value: str | None, tz: tzinfo | None = None) -> str:
    """把数据库/API 中的 UTC ISO 时间戳转换为本地可读格式 YYYY-MM-DD HH:MM:SS。

    仅用于页面展示层；API 与数据库仍保持 UTC ISO-8601 约定。空值或无法解析的
    内容原样返回（空值返回空串），不因展示层格式化影响业务数据。
    """
    if not value:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if tz is not None:
        moment = moment.astimezone(tz)
    else:
        moment = moment.astimezone()
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def parse_date_str(value: object, field: str = "日期") -> date:
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ApiError(400, i18n.t("err.date_format", field=field))
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ApiError(400, i18n.t("err.date_invalid", field=field, value=value)) from None


def parse_time_str(value: object, field: str = "时间") -> time:
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        raise ApiError(400, i18n.t("err.time_format", field=field))
    hour, minute = value.split(":")
    if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
        raise ApiError(400, i18n.t("err.time_format", field=field))
    return time(int(hour), int(minute))


def minutes_of(t: time) -> int:
    return t.hour * 60 + t.minute


def shift_ends_next_day(start: time, end: time) -> bool:
    """当 end <= start 时班次跨午夜（end == start 在保存时会被拒绝）。"""
    return minutes_of(end) <= minutes_of(start)


def shift_span_minutes(start: time, end: time) -> int:
    """班次总时长（分钟），正确处理跨午夜的情形。"""
    start_m = minutes_of(start)
    end_m = minutes_of(end)
    return end_m - start_m if end_m > start_m else MINUTES_PER_DAY - start_m + end_m


def shift_end_datetime(work_date: date, start: time, end: time) -> datetime:
    """班次的绝对结束时间（跨午夜时为次日）。"""
    end_dt = datetime.combine(work_date, end)
    if shift_ends_next_day(start, end):
        end_dt += timedelta(days=1)
    return end_dt


def offset_from_start(t: time, start: time) -> int:
    """相对班次开始时间的分钟数，跨午夜时按模回绕。"""
    return (minutes_of(t) - minutes_of(start)) % MINUTES_PER_DAY


def time_in_shift_window(t: time, start: time, end: time) -> bool:
    """闭区间窗口判断：[start .. end]，含跨午夜回绕。"""
    return offset_from_start(t, start) <= shift_span_minutes(start, end)


def check_order_times(start: time, end: time, accepted: time, completed: time | None) -> None:
    """校验订单时间落在班次窗口内且先后顺序正确。"""
    if not time_in_shift_window(accepted, start, end):
        raise ApiError(400, i18n.t("err.time_window"))
    if completed is not None:
        if not time_in_shift_window(completed, start, end):
            raise ApiError(400, i18n.t("err.time_window"))
        if offset_from_start(completed, start) < offset_from_start(accepted, start):
            raise ApiError(400, i18n.t("err.time_order"))


def month_range(day: date) -> tuple[str, str]:
    """`day` 所在月份的第一天与最后一天（ISO 字符串）。"""
    first = day.replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    return first.isoformat(), (next_month - timedelta(days=1)).isoformat()
