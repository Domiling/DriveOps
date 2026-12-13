"""金额工具。

精度策略（已在 README 文档化）：
- 所有金额以整数最小货币单位（如分）存储为 SQLite 中的 INTEGER。
- 解析与格式化只发生在系统边界，通过 `decimal.Decimal` 完成。
- 金额运算绝不使用浮点数。

API 约定：金额以两位小数字符串交换（"123.45"）。
"""

from __future__ import annotations

import re
from decimal import Decimal

from . import i18n
from .errors import ApiError


_AMOUNT_WITH_COMMAS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?")


def _amount_regex(decimals: int) -> re.Pattern[str]:
    return re.compile(rf"\d+(?:\.\d{{1,{decimals}}})?")


def parse_amount(value: object, decimals: int = 2, field: str = "金额") -> Decimal:
    """把用户输入的金额解析为 Decimal。输入非法时抛出 ApiError。

    接受纯数字（"1234.5"）或带千位分隔符的数字（"1,234.50"）。
    """
    if value is None:
        raise ApiError(400, i18n.t("err.amount_required", field=field))
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ApiError(400, i18n.t("err.amount_format", field=field, d=decimals))
    text = str(value).strip()
    if _AMOUNT_WITH_COMMAS.fullmatch(text):
        text = text.replace(",", "")
    if not _amount_regex(decimals).fullmatch(text):
        raise ApiError(400, i18n.t("err.amount_format", field=field, d=decimals))
    return Decimal(text)


def to_minor(amount: Decimal, decimals: int) -> int:
    """把 Decimal 金额换算为整数最小货币单位。必须精确。"""
    scaled = amount * (Decimal(10) ** decimals)
    integral = scaled.to_integral_value()
    if scaled != integral:  # 防御性检查；正则已限制小数位数
        raise ApiError(400, i18n.t("err.amount_format", field="金额", d=decimals))
    return int(integral)


def minor_to_decimal(minor: int, decimals: int = 2) -> Decimal:
    return (Decimal(minor) / (Decimal(10) ** decimals)).quantize(Decimal(1).scaleb(-decimals))


def format_minor(minor: int | None, decimals: int = 2) -> str:
    """把整数最小货币单位格式化为普通小数字符串（"1234.50"）。"""
    if minor is None:
        return ""
    return f"{minor_to_decimal(minor, decimals):,f}" if decimals else f"{minor:,d}"


def parse_commission_percent(value: object) -> str:
    """解析抽成比例（0-100，最多 2 位小数）为规范化文本。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "0"
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ApiError(400, i18n.t("err.amount_format", field="抽成比例", d=2))
    text = str(value).strip()
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", text):
        raise ApiError(400, i18n.t("err.amount_format", field="抽成比例", d=2))
    dec = Decimal(text)
    if dec > Decimal("100"):
        raise ApiError(400, i18n.t("err.amount_format", field="抽成比例", d=2))
    return canonical_decimal(dec)


def canonical_decimal(dec: Decimal) -> str:
    """Decimal 的规范化普通字符串，不使用指数记法。"""
    return format(dec.normalize(), "f")
