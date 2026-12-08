"""Shared records. Money is Decimal. A missing price is None, never a guess."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class DateQuery:
    """Which departures to line up.

    With neither start nor end, the run uses the next `limit` upcoming
    departures (default 4, inside the 3–5 departure window).
    """

    start: date | None = None
    end: date | None = None
    limit: int = 4
    today: date | None = None


@dataclass
class Inclusions:
    accommodations: tuple[str, ...] = ()
    transport: tuple[str, ...] = ()
    meals: tuple[str, ...] = ()
    activities: tuple[str, ...] = ()
    notes_text: str = ""
    tax_note: str = ""
    fingerprint: str = ""


@dataclass
class TripPage:
    url: str
    locale: str
    name: str = ""
    product_code: str = ""
    product_id: int | None = None
    duration_days: int | None = None
    currency: str | None = None
    previous_season_product_id: int | None = None
    previous_season_product_url: str | None = None
    next_season_product_id: int | None = None
    next_season_product_url: str | None = None
    deposit_amount: Decimal | None = None
    deposit_currency: str | None = None
    deposit_pay_in_full_days: int | None = None
    deposit_non_refundable: bool | None = None
    inclusions: Inclusions = field(default_factory=Inclusions)
    locales: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class DepartureQuote:
    start_date: str
    end_date: str | None
    currency: str | None
    list_price: Decimal | None
    sale_price: Decimal | None
    is_highlight: bool
    single_supplement: Decimal | None
    availability: int | None
    on_request: bool
    compulsory_single: bool
    style: str | None
    status: str
    reason: str | None = None

    @property
    def promo(self) -> str | None:
        if self.sale_price is not None and self.is_highlight:
            return "sale, highlighted"
        if self.sale_price is not None:
            return "sale"
        if self.is_highlight:
            return "highlighted"
        return None


@dataclass
class FxTable:
    source: str
    source_timestamp: str
    base: str
    rates: dict[str, Decimal]
    cross_check_source: str | None = None
    cross_check_date: str | None = None
    cross_check_rates: dict[str, Decimal] = field(default_factory=dict)
    cross_check_error: str | None = None

    def divergence_pct(self, currency: str) -> Decimal | None:
        from decimal import ROUND_HALF_UP

        code = currency.upper()
        primary = self.rates.get(code)
        other = self.cross_check_rates.get(code)
        if primary is None or other is None or primary == 0:
            return None
        return (abs(primary - other) / primary * Decimal(100)).quantize(
            Decimal("0.01"), ROUND_HALF_UP
        )


@dataclass
class PriceRow:
    region: str
    locales: list[str]
    currency: str | None
    departure_start: str
    departure_end: str | None
    status: str
    reason: str | None
    local_price: Decimal | None
    sale_price: Decimal | None
    promo: str | None
    usd: Decimal | None
    gap_usd: Decimal | None
    gap_pct: Decimal | None
    single_supplement: Decimal | None
    deposit_amount: Decimal | None
    deposit_currency: str | None
    deposit_days: int | None
    deposit_non_refundable: bool | None
    deposit_usd: Decimal | None
    notes: list[str] = field(default_factory=list)


@dataclass
class ComparisonReport:
    operator: str
    product_name: str
    product_code: str
    product_id: int | None
    source_url: str
    duration_days: int | None
    rows: list[PriceRow]
    flags: list[str]
    verdicts: list[str]
    fx: FxTable | None
    fx_error: str | None
    api_behavior: str
    fetched_at: str
    selected_dates: list[str]
