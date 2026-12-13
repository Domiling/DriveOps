"""Date/time helpers.

Conventions (documented in README):
- Business dates use local time, format YYYY-MM-DD; times HH:MM.
- A shift belongs to its departure date ("出门日期"); it may cross midnight.
- Row timestamps (created_at / updated_at / deleted_at) are UTC ISO-8601.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone

from . import i18n
from .errors import ApiError

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_RE = re.compile(r"\d{2}:\d{2}")

MINUTES_PER_DAY = 24 * 60


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    """A shift crosses midnight when end <= start (end == start is rejected on save)."""
    return minutes_of(end) <= minutes_of(start)


def shift_span_minutes(start: time, end: time) -> int:
    """Total shift length in minutes, correctly handling the midnight crossover."""
    start_m = minutes_of(start)
    end_m = minutes_of(end)
    return end_m - start_m if end_m > start_m else MINUTES_PER_DAY - start_m + end_m


def shift_end_datetime(work_date: date, start: time, end: time) -> datetime:
    """Absolute end datetime of a shift (next day when crossing midnight)."""
    end_dt = datetime.combine(work_date, end)
    if shift_ends_next_day(start, end):
        end_dt += timedelta(days=1)
    return end_dt


def offset_from_start(t: time, start: time) -> int:
    """Minutes since shift start, wrapping past midnight."""
    return (minutes_of(t) - minutes_of(start)) % MINUTES_PER_DAY


def time_in_shift_window(t: time, start: time, end: time) -> bool:
    """Inclusive window check: [start .. end] with midnight wrap."""
    return offset_from_start(t, start) <= shift_span_minutes(start, end)


def check_order_times(start: time, end: time, accepted: time, completed: time | None) -> None:
    """Validate that order times fall inside the shift window and are ordered."""
    if not time_in_shift_window(accepted, start, end):
        raise ApiError(400, i18n.t("err.time_window"))
    if completed is not None:
        if not time_in_shift_window(completed, start, end):
            raise ApiError(400, i18n.t("err.time_window"))
        if offset_from_start(completed, start) < offset_from_start(accepted, start):
            raise ApiError(400, i18n.t("err.time_order"))


def month_range(day: date) -> tuple[str, str]:
    """First and last day (ISO strings) of the month containing `day`."""
    first = day.replace(day=1)
    next_month = (first + timedelta(days=32)).replace(day=1)
    return first.isoformat(), (next_month - timedelta(days=1)).isoformat()
