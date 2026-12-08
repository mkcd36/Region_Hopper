"""Mid-market USD conversion.

Primary source is open.er-api.com (USD base). Frankfurter (ECB) is a cross-check
only. A missing rate is an error for that currency. Nothing here estimates one.
"""

from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from region_hopper.models import FxTable

ER_API_URL = "https://open.er-api.com/v6/latest/USD"
# api.frankfurter.app redirects to api.frankfurter.dev. Request the current host
# directly so the cross-check is one call, and still allow the old host.
FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest?from=USD"

CENTS = Decimal("0.01")
TENTH = Decimal("0.1")
DOLLAR = Decimal("1")


class MissingRate(LookupError):
    def __init__(self, currency: str) -> None:
        self.currency = currency.upper()
        super().__init__(f"no mid-market USD rate for {self.currency}")


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def parse_er_api(payload: dict[str, Any]) -> tuple[str, dict[str, Decimal]]:
    if payload.get("result") != "success":
        raise ValueError("open.er-api.com did not return result=success")
    if str(payload.get("base_code", "")).upper() != "USD":
        raise ValueError("open.er-api.com base is not USD")
    rates = {str(code).upper(): _decimal(value) for code, value in payload["rates"].items()}
    if "USD" not in rates:
        rates["USD"] = Decimal(1)
    timestamp = str(payload.get("time_last_update_utc") or "")
    return timestamp, rates


def parse_frankfurter(payload: dict[str, Any]) -> tuple[str, dict[str, Decimal]]:
    if str(payload.get("base", "")).upper() != "USD":
        raise ValueError("Frankfurter base is not USD")
    rates = {str(code).upper(): _decimal(value) for code, value in payload["rates"].items()}
    rates.setdefault("USD", Decimal(1))
    return str(payload.get("date") or ""), rates


def loads_fx(text: str) -> Any:
    """Parse JSON with Decimal floats so rates stay at the published precision."""
    return json.loads(text, parse_float=Decimal)


def to_usd(amount: Decimal, currency: str, rates: dict[str, Decimal]) -> Decimal:
    """Convert `amount` of `currency` into USD using foreign-per-1-USD rates.

    Result is rounded half up to the cent. USD amounts are only re-rounded.
    """
    code = currency.upper()
    if code == "USD":
        return amount.quantize(CENTS, ROUND_HALF_UP)
    rate = rates.get(code)
    if rate is None or rate == 0:
        raise MissingRate(code)
    return (amount / rate).quantize(CENTS, ROUND_HALF_UP)


def nearest_dollar(amount: Decimal) -> Decimal:
    return amount.quantize(DOLLAR, ROUND_HALF_UP)


def gap(usd: Decimal, baseline_usd: Decimal) -> tuple[Decimal, Decimal]:
    """Return (usd - baseline, percent) quantized to cents and 0.1%."""
    if baseline_usd == 0:
        raise ZeroDivisionError("baseline USD price is 0")
    diff = (usd - baseline_usd).quantize(CENTS, ROUND_HALF_UP)
    pct = (diff / baseline_usd * Decimal(100)).quantize(TENTH, ROUND_HALF_UP)
    return diff, pct


def load_fx(get_text) -> tuple[FxTable, dict[str, Any]]:
    """Fetch both sources. Primary failure raises. Cross-check failure is recorded."""
    primary_text = get_text(ER_API_URL)
    primary = loads_fx(primary_text)
    timestamp, rates = parse_er_api(primary)
    table = FxTable(
        source="open.er-api.com",
        source_timestamp=timestamp,
        base="USD",
        rates=rates,
    )
    raw: dict[str, Any] = {"primary": json.loads(primary_text)}
    try:
        cross_text = get_text(FRANKFURTER_URL)
        cross = loads_fx(cross_text)
        cross_date, cross_rates = parse_frankfurter(cross)
        table.cross_check_source = "Frankfurter (ECB)"
        table.cross_check_date = cross_date
        table.cross_check_rates = cross_rates
        raw["cross_check"] = json.loads(cross_text)
    except Exception as exc:  # network, parse, or shape — keep the primary rate
        table.cross_check_error = str(exc)
        raw["cross_check_error"] = str(exc)
    return table, raw
