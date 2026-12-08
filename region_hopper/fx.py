"""Mid-market USD rates. Primary: open.er-api.com. Cross-check: Frankfurter (ECB)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import httpx

from region_hopper.money import MONEY, to_decimal

ER_API_URL = "https://open.er-api.com/v6/latest/USD"
FRANKFURTER_URL = "https://api.frankfurter.app/latest"
# Relative gap above this is recorded. It does not change which rate is used.
CROSSCHECK_WARN = Decimal("0.01")


class FxError(Exception):
    """Neither published FX source returned a usable USD table."""


@dataclass
class FxTable:
    source: str
    updated: str
    rates: dict[str, Decimal]
    crosscheck_source: str | None = None
    crosscheck_updated: str | None = None
    crosscheck_rates: dict[str, Decimal] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    primary_payload: dict | None = None
    crosscheck_payload: dict | None = None

    def rate(self, currency: str) -> Decimal | None:
        return self.rates.get(currency.upper())


def parse_er_api(payload: dict) -> tuple[dict[str, Decimal], str]:
    if payload.get("result") != "success":
        raise FxError(f"open.er-api.com result={payload.get('result')!r}")
    if str(payload.get("base_code", "")).upper() != "USD":
        raise FxError(f"open.er-api.com base is {payload.get('base_code')!r}, expected USD")
    rates = _rate_map(payload.get("rates"))
    updated = str(payload.get("time_last_update_utc") or payload.get("time_last_update_unix") or "")
    if not updated:
        raise FxError("open.er-api.com response has no timestamp")
    return rates, updated


def parse_frankfurter(payload: dict) -> tuple[dict[str, Decimal], str]:
    if str(payload.get("base", "")).upper() != "USD":
        raise FxError(f"Frankfurter base is {payload.get('base')!r}, expected USD")
    rates = _rate_map(payload.get("rates"))
    rates.setdefault("USD", Decimal(1))
    updated = str(payload.get("date") or "")
    if not updated:
        raise FxError("Frankfurter response has no date")
    return rates, updated


def _rate_map(raw: object) -> dict[str, Decimal]:
    if not isinstance(raw, dict) or not raw:
        raise FxError("FX payload has no rates object")
    rates: dict[str, Decimal] = {}
    for code, value in raw.items():
        amount = to_decimal(value)
        if amount is None or amount <= 0:
            raise FxError(f"invalid rate for {code}")
        rates[str(code).upper()] = amount
    if "USD" not in rates:
        rates["USD"] = Decimal(1)
    return rates


def crosscheck_warnings(
    primary: dict[str, Decimal],
    other: dict[str, Decimal],
    currencies: set[str],
) -> list[str]:
    notes: list[str] = []
    for code in sorted(currencies):
        if code == "USD":
            continue
        left = primary.get(code)
        right = other.get(code)
        if left is None or right is None:
            notes.append(f"{code}: no Frankfurter cross-check (rate missing on one source)")
            continue
        gap = abs(left - right) / left
        if gap > CROSSCHECK_WARN:
            pct = (gap * Decimal(100)).quantize(MONEY)
            notes.append(
                f"{code}: primary {left} vs Frankfurter {right} ({pct}% apart); USD math uses the primary rate"
            )
    return notes


def load_fx(client: httpx.Client, currencies: set[str]) -> FxTable:
    """Fetch the primary table, then Frankfurter. Primary failure falls through only if ECB succeeded."""
    primary_payload: dict | None = None
    primary_error: str | None = None
    try:
        response = client.get(ER_API_URL)
        response.raise_for_status()
        primary_payload = response.json()
        rates, updated = parse_er_api(primary_payload)
        source = "open.er-api.com (USD base)"
    except (httpx.HTTPError, FxError, ValueError) as exc:
        primary_error = str(exc)
        rates = {}
        updated = ""
        source = ""

    cross_payload: dict | None = None
    cross_rates: dict[str, Decimal] = {}
    cross_updated = ""
    cross_error: str | None = None
    try:
        response = client.get(FRANKFURTER_URL, params={"from": "USD"})
        response.raise_for_status()
        cross_payload = response.json()
        cross_rates, cross_updated = parse_frankfurter(cross_payload)
    except (httpx.HTTPError, FxError, ValueError) as exc:
        cross_error = str(exc)

    if rates:
        warnings = []
        if cross_rates:
            warnings.extend(crosscheck_warnings(rates, cross_rates, currencies))
        elif cross_error:
            warnings.append(f"Frankfurter cross-check unavailable: {cross_error}")
        return FxTable(
            source=source,
            updated=updated,
            rates=rates,
            crosscheck_source="Frankfurter (ECB)" if cross_rates else None,
            crosscheck_updated=cross_updated or None,
            crosscheck_rates=cross_rates,
            warnings=warnings,
            primary_payload=primary_payload,
            crosscheck_payload=cross_payload,
        )

    if cross_rates:
        return FxTable(
            source="Frankfurter (ECB) — primary open.er-api.com failed",
            updated=cross_updated,
            rates=cross_rates,
            crosscheck_source=None,
            warnings=[f"open.er-api.com failed ({primary_error}); USD amounts use Frankfurter"],
            primary_payload=primary_payload,
            crosscheck_payload=cross_payload,
        )

    raise FxError(
        "no published USD rates. "
        f"open.er-api.com: {primary_error}. Frankfurter: {cross_error}. "
        "Local prices are not converted."
    )
