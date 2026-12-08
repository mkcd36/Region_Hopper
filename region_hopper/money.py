"""Decimal money and USD conversion. No fallback rate and no guessed price."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

MONEY = Decimal("0.01")
PERCENT = Decimal("0.01")


class MoneyError(Exception):
    """A published amount or rate is missing. Callers must not substitute one."""


def to_decimal(value: object) -> Decimal | None:
    """Parse a published number. None stays None. Booleans are not numbers."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        return Decimal(text)
    raise MoneyError(f"cannot read amount from {type(value).__name__}")


def quantize_money(amount: Decimal) -> Decimal:
    return amount.quantize(MONEY, rounding=ROUND_HALF_UP)


def to_usd(amount: Decimal, currency: str, rates: dict[str, Decimal]) -> Decimal:
    """Convert ``amount`` of ``currency`` into USD using foreign-per-1-USD rates.

    ``rates['AUD'] == Decimal('1.52')`` means 1 USD buys 1.52 AUD, so
    AUD 10560 / 1.52 is the USD amount. Missing rates raise MoneyError.
    """
    code = currency.strip().upper()
    if code == "USD":
        return quantize_money(amount)
    rate = rates.get(code)
    if rate is None:
        raise MoneyError(f"no USD rate published for {code}")
    if rate <= 0:
        raise MoneyError(f"non-positive USD rate for {code}")
    return quantize_money(amount / rate)


def gap_vs_base(amount_usd: Decimal | None, base_usd: Decimal | None) -> tuple[Decimal | None, Decimal | None]:
    """Return (usd difference, percent). Negative means cheaper than the base."""
    if amount_usd is None or base_usd is None:
        return None, None
    diff = quantize_money(amount_usd - base_usd)
    if base_usd == 0:
        return diff, None
    pct = ((diff / base_usd) * Decimal(100)).quantize(PERCENT, rounding=ROUND_HALF_UP)
    return diff, pct


def format_amount(amount: Decimal | None) -> str:
    if amount is None:
        return ""
    quantized = quantize_money(amount)
    sign = "-" if quantized < 0 else ""
    absolute = abs(quantized)
    text = f"{absolute:.2f}"
    whole, frac = text.split(".")
    grouped = f"{int(whole):,}"
    if frac == "00":
        return f"{sign}{grouped}"
    return f"{sign}{grouped}.{frac}"
