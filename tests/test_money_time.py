"""Money precision and shift-time calculation unit tests."""

from __future__ import annotations

from datetime import date, time

import pytest

from driveops import money
from driveops.errors import ApiError
from driveops.timeutil import (
    check_order_times,
    month_range,
    parse_date_str,
    shift_span_minutes,
    time_in_shift_window,
)


class TestAmounts:
    def test_parse_ok(self):
        assert money.parse_amount("12.34") == money.Decimal("12.34")
        assert money.parse_amount("12.3") == money.Decimal("12.3")
        assert money.parse_amount("12") == money.Decimal("12")
        assert money.parse_amount(45) == money.Decimal("45")

    def test_parse_rejects_bad_input(self):
        for bad in ["-5", "12.345", "1,2", "abc", "", "1e5", None, True]:
            with pytest.raises(ApiError):
                money.parse_amount(bad)

    def test_minor_conversion_exact(self):
        assert money.to_minor(money.Decimal("19.99"), 2) == 1999
        assert money.to_minor(money.Decimal("0"), 2) == 0
        assert money.format_minor(1999, 2) == "19.99"
        assert money.format_minor(0, 2) == "0.00"
        assert money.format_minor(1234567, 2) == "12,345.67"

    def test_commission_percent(self):
        assert money.parse_commission_percent("10.5") == "10.5"
        assert money.parse_commission_percent("10.50") == "10.5"
        assert money.parse_commission_percent("0") == "0"
        assert money.parse_commission_percent(100) == "100"
        with pytest.raises(ApiError):
            money.parse_commission_percent("101")
        with pytest.raises(ApiError):
            money.parse_commission_percent("-3")


class TestShiftTimes:
    def test_span_same_day(self):
        assert shift_span_minutes(time(9, 0), time(18, 0)) == 540

    def test_span_cross_midnight(self):
        assert shift_span_minutes(time(19, 30), time(2, 10)) == 400  # 4h30 + 2h10
        assert shift_span_minutes(time(23, 50), time(0, 10)) == 20

    def test_window_membership(self):
        assert time_in_shift_window(time(23, 50), time(20, 0), time(2, 0))
        assert time_in_shift_window(time(0, 10), time(20, 0), time(2, 0))
        assert not time_in_shift_window(time(19, 59), time(20, 0), time(2, 0))
        assert not time_in_shift_window(time(2, 1), time(20, 0), time(2, 0))

    def test_order_times_validations(self):
        check_order_times(time(20, 0), time(2, 0), time(23, 50), time(0, 10))  # ok
        with pytest.raises(ApiError):
            check_order_times(time(20, 0), time(2, 0), time(19, 0), None)  # before window
        with pytest.raises(ApiError):
            check_order_times(time(9, 0), time(18, 0), time(10, 0), time(9, 0))  # completed before accepted
        with pytest.raises(ApiError):
            check_order_times(time(9, 0), time(18, 0), time(19, 0), None)  # after window

    def test_parse_helpers(self):
        assert parse_date_str("2026-02-15") == date(2026, 2, 15)
        with pytest.raises(ApiError):
            parse_date_str("2026-02-30")  # invalid calendar date
        with pytest.raises(ApiError):
            parse_date_str("20260215")

    def test_month_range(self):
        start, end = month_range(date(2026, 2, 15))
        assert (start, end) == ("2026-02-01", "2026-02-28")
