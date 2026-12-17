"""金额精度与班次时间计算的单元测试。"""

from __future__ import annotations

from datetime import date, time, timedelta, timezone

import pytest

from driveops import money
from driveops.errors import ApiError
from driveops.timeutil import (
    check_order_times,
    format_local_timestamp,
    month_range,
    parse_date_str,
    shift_span_minutes,
    time_in_shift_window,
)


def test_cli_seed_demo_and_version(monkeypatch, tmp_path, capsys):
    """CLI 入口：seed-demo 写入中性演示数据后正常返回，不因缺少 i18n 导入崩溃。"""
    from driveops import db
    from driveops.__main__ import main
    from driveops.config import load_config

    monkeypatch.setenv("DRIVEOPS_DATA_DIR", str(tmp_path / "data"))
    assert main(["seed-demo"]) == 0
    out = capsys.readouterr().out
    assert "演示数据已写入" in out
    cfg = load_config()
    conn = db.connect(cfg)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM platforms").fetchone()["n"] == 3
        assert conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()["n"] > 0
    finally:
        conn.close()
    assert main(["version"]) == 0
    assert capsys.readouterr().out.strip()


def test_format_local_timestamp_converts_utc_to_readable_local_time():
    tz = timezone(timedelta(hours=8))
    assert format_local_timestamp("2026-12-17T18:34:38Z", tz) == "2026-12-18 02:34:38"
    assert format_local_timestamp("2026-12-17T18:34:38+00:00", tz) == "2026-12-18 02:34:38"
    assert format_local_timestamp("", tz) == ""
    assert format_local_timestamp(None, tz) == ""
    assert format_local_timestamp("not-a-timestamp", tz) == "not-a-timestamp"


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
        check_order_times(time(20, 0), time(2, 0), time(23, 50), time(0, 10))  # 合法
        with pytest.raises(ApiError):
            check_order_times(time(20, 0), time(2, 0), time(19, 0), None)  # 窗口之前
        with pytest.raises(ApiError):
            check_order_times(time(9, 0), time(18, 0), time(10, 0), time(9, 0))  # 完成时间早于接单时间
        with pytest.raises(ApiError):
            check_order_times(time(9, 0), time(18, 0), time(19, 0), None)  # 窗口之后

    def test_parse_helpers(self):
        assert parse_date_str("2026-02-15") == date(2026, 2, 15)
        with pytest.raises(ApiError):
            parse_date_str("2026-02-30")  # 非法的日历日期
        with pytest.raises(ApiError):
            parse_date_str("20260215")

    def test_month_range(self):
        start, end = month_range(date(2026, 2, 15))
        assert (start, end) == ("2026-02-01", "2026-02-28")
