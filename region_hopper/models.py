"""Shared result records. Money fields are Decimal or None — never a guessed zero."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class LocalQuote:
    """One region's published price for one departure, before FX."""

    locale: str
    region_name: str
    currency: str
    url: str
    start_date: str
    end_date: str | None
    status: str
    reason: str | None = None
    list_price: Decimal | None = None
    sale_price: Decimal | None = None
    highlight: bool = False
    single_supplement: Decimal | None = None
    availability: int | None = None
    on_request: bool = False
    compulsory_single: bool = False
    departure_id: int | None = None
    deposit: Decimal | None = None
    deposit_currency: str | None = None
    deposit_pay_in_full_days: int | None = None
    deposit_non_refundable: bool | None = None
    from_price: Decimal | None = None
    from_price_currency: str | None = None
    from_price_date: str | None = None
    inclusions_fingerprint: str | None = None
    notes_fingerprint: str | None = None
    inclusions_summary: str | None = None
    important_notes_text: str | None = None
    page_error: str | None = None
    sibling_locales: list[str] = field(default_factory=list)
    sibling_urls: list[str] = field(default_factory=list)

    @property
    def payable(self) -> Decimal | None:
        if self.status != "ok":
            return None
        if self.sale_price is not None:
            return self.sale_price
        return self.list_price


@dataclass
class ReportRow:
    region: str
    locales: list[str]
    departure_start: str
    departure_end: str | None
    currency: str
    local_price: Decimal | None
    sale_price: Decimal | None
    promo: str
    usd: Decimal | None
    gap_usd: Decimal | None
    gap_pct: Decimal | None
    single_supplement: Decimal | None
    single_supplement_currency: str | None
    single_supplement_usd: Decimal | None
    deposit: Decimal | None
    deposit_currency: str | None
    deposit_usd: Decimal | None
    url: str
    notes: str
    status: str
    reason: str | None = None
    site_urls: dict[str, str] = field(default_factory=dict)  # locale -> that site's own trip URL


@dataclass
class Comparison:
    product_code: str
    product_id: int
    product_name: str | None
    source_url: str
    source_locale: str
    operator: str
    rows: list[ReportRow]
    verdicts: list[str]
    fx_source: str
    fx_updated: str
    fx_warnings: list[str]
    deep_link: str
    currencies: dict[str, str]
    crosscheck_source: str | None = None
    crosscheck_updated: str | None = None
    locale_names: dict[str, str] = field(default_factory=dict)
