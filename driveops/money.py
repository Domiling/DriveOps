"""Money helpers.

Precision strategy (documented in README):
- All amounts are stored in SQLite as INTEGER minor units (e.g. cents/fen).
- Parsing/formatting happens at system boundaries through `decimal.Decimal`.
- Floating point is never used for money arithmetic.

API convention: amounts are exchanged as two-decimal strings ("123.45").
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
    """Parse a user-supplied amount into Decimal. Raises ApiError on bad input.

    Accepts plain digits ("1234.5") or thousands-separated digits ("1,234.50").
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
    """Convert a Decimal amount to integer minor units. Must be exact."""
    scaled = amount * (Decimal(10) ** decimals)
    integral = scaled.to_integral_value()
    if scaled != integral:  # defensive; regex already bounds decimal places
        raise ApiError(400, i18n.t("err.amount_format", field="金额", d=decimals))
    return int(integral)


def minor_to_decimal(minor: int, decimals: int = 2) -> Decimal:
    return (Decimal(minor) / (Decimal(10) ** decimals)).quantize(Decimal(1).scaleb(-decimals))


def format_minor(minor: int | None, decimals: int = 2) -> str:
    """Format integer minor units as a plain decimal string ("1234.50")."""
    if minor is None:
        return ""
    return f"{minor_to_decimal(minor, decimals):,f}" if decimals else f"{minor:,d}"


def parse_commission_percent(value: object) -> str:
    """Parse a commission percent (0-100, up to 2 decimals) into canonical text."""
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
    """Canonical plain string for a Decimal, without exponent notation."""
    return format(dec.normalize(), "f")
