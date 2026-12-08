"""Line up the same departure across regions and score the USD gap.

A price is copied only from a payload that published it. Failed regions stay
unavailable. Regions that share a currency and the same published price collapse
to one summary row, with the other locales named.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from region_hopper.fx import MissingRate, gap, to_usd
from region_hopper.models import (
    ComparisonReport,
    DateQuery,
    DepartureQuote,
    FxTable,
    PriceRow,
    TripPage,
)

# Display order when choosing the name of a collapsed price group.
# United States represents the USD list; Europe represents the EUR list.
LOCALE_NAMES: dict[str, str] = {
    "us": "United States",
    "en": "Global (en)",
    "au": "Australia",
    "ca": "Canada",
    "nz": "New Zealand",
    "uk": "United Kingdom",
    "ch": "Switzerland",
    "za": "South Africa",
    "eu": "Europe",
    "ie": "Ireland",
    "be": "Belgium",
    "nl": "Netherlands",
    "de": "Germany",
    "mt": "Malta",
}

LOCALE_PREFERENCE = [
    "us",
    "eu",
    "uk",
    "au",
    "ca",
    "nz",
    "ch",
    "za",
    "en",
    "ie",
    "de",
    "nl",
    "be",
    "mt",
]

BASELINE_LOCALE = "us"


def region_name(locale: str) -> str:
    return LOCALE_NAMES.get(locale, locale.upper())


def select_dates(available: list[str], query: DateQuery) -> list[str]:
    """Choose departure start dates. An explicit date is kept even if missing."""
    dates = sorted(set(available))
    if query.start and query.end and query.start == query.end:
        return [query.start.isoformat()]
    if query.start or query.end:
        start = query.start.isoformat() if query.start else "0001-01-01"
        end = query.end.isoformat() if query.end else "9999-12-31"
        chosen = [item for item in dates if start <= item <= end]
        if query.limit is not None:
            return chosen[: query.limit]
        return chosen
    today = (query.today or date.today()).isoformat()
    upcoming = [item for item in dates if item >= today]
    cap = 4 if query.limit is None else query.limit
    return upcoming[:cap]


def _locale_sort_key(locale: str) -> tuple[int, str]:
    if locale in LOCALE_PREFERENCE:
        return (LOCALE_PREFERENCE.index(locale), locale)
    return (len(LOCALE_PREFERENCE), locale)


def _representative(locales: list[str]) -> str:
    ordered = sorted(locales, key=_locale_sort_key)
    return ordered[0]


def _quote_key(quote: DepartureQuote) -> tuple:
    return (
        "ok",
        quote.currency,
        quote.list_price,
        quote.sale_price,
        quote.end_date,
        quote.single_supplement,
        quote.is_highlight,
        quote.promo,
    )


def build_report(
    *,
    source_url: str,
    product_name: str,
    product_code: str,
    product_id: int | None,
    duration_days: int | None,
    pages: dict[str, TripPage],
    quotes_by_locale: dict[str, dict[str, DepartureQuote]],
    selected_dates: list[str],
    fx: FxTable | None,
    fx_error: str | None,
    api_behavior: str,
    fetched_at: str,
    operator: str = "intrepid",
) -> ComparisonReport:
    locales = sorted(set(pages) | set(quotes_by_locale), key=_locale_sort_key)
    rows: list[PriceRow] = []
    flags: list[str] = []

    for departure in selected_dates:
        groups: dict[tuple, list[str]] = defaultdict(list)
        for locale in locales:
            groups[_group_key(locale, departure, pages.get(locale), quotes_by_locale)].append(locale)
        date_rows = [_row_for_group(departure, members, pages, quotes_by_locale, fx) for members in groups.values()]
        date_rows.sort(key=_row_sort_key)
        _apply_us_gap(date_rows)
        rows.extend(date_rows)
        flags.extend(_date_flags(departure, date_rows))

    flags.extend(_product_flags(pages, fx, rows))
    # Preserve order, drop duplicates.
    deduped_flags: list[str] = []
    for flag in flags:
        if flag not in deduped_flags:
            deduped_flags.append(flag)

    report = ComparisonReport(
        operator=operator,
        product_name=product_name,
        product_code=product_code,
        product_id=product_id,
        source_url=source_url,
        duration_days=duration_days,
        rows=rows,
        flags=deduped_flags,
        verdicts=[],
        fx=fx,
        fx_error=fx_error,
        api_behavior=api_behavior,
        fetched_at=fetched_at,
        selected_dates=selected_dates,
    )
    report.verdicts = [_verdict(report, departure) for departure in selected_dates]
    if not selected_dates:
        report.verdicts = ["No departures were listed in the requested window."]
    return report


def _group_key(
    locale: str,
    departure: str,
    page: TripPage | None,
    quotes_by_locale: dict[str, dict[str, DepartureQuote]],
) -> tuple:
    quote = quotes_by_locale.get(locale, {}).get(departure)
    if quote is not None and quote.status == "ok" and quote.list_price is not None:
        return _quote_key(quote)
    if quote is not None and quote.status != "ok":
        return ("unavailable", (page.currency if page else None), quote.reason or "unavailable")
    if page is not None and page.error:
        return ("unavailable", page.currency, page.error)
    currency = page.currency if page else None
    return ("unavailable", currency, f"departure {departure} is not listed")


def _row_for_group(
    departure: str,
    members: list[str],
    pages: dict[str, TripPage],
    quotes_by_locale: dict[str, dict[str, DepartureQuote]],
    fx: FxTable | None,
) -> PriceRow:
    rep = _representative(members)
    page = pages.get(rep)
    quote = quotes_by_locale.get(rep, {}).get(departure)
    notes: list[str] = []
    others = [locale for locale in sorted(members, key=_locale_sort_key) if locale != rep]
    status = "unavailable"
    reason = f"departure {departure} is not listed"
    currency = page.currency if page else None
    end = None
    local_price = None
    sale_price = None
    promo = None
    single = None
    if page is not None and page.error and quote is None:
        reason = page.error
    if quote is not None:
        currency = quote.currency or currency
        end = quote.end_date
        if quote.status == "ok" and quote.list_price is not None:
            status = "ok"
            reason = None
            local_price = quote.list_price
            sale_price = quote.sale_price
            promo = quote.promo
            single = quote.single_supplement
            if quote.on_request:
                notes.append("On request.")
            if quote.availability == 0:
                notes.append("Listed as sold out.")
            if quote.compulsory_single:
                notes.append("Single supplement is compulsory for solo travellers.")
        else:
            reason = quote.reason or reason
    if others and status == "ok":
        names = ", ".join(region_name(locale) for locale in sorted(others, key=region_name))
        notes.append(f"Same price list on {names}.")
    elif others and status != "ok":
        names = ", ".join(region_name(locale) for locale in others)
        notes.append(f"Also unavailable: {names}.")

    deposit_amount, deposit_currency, deposit_days, deposit_non_refundable = _deposit(members, pages, notes)

    usd = None
    single_note_currency = currency
    if status == "ok" and local_price is not None:
        if fx is None:
            notes.append("USD not converted: FX source unavailable. The local price was not estimated.")
        elif currency is None:
            notes.append("USD not converted: the region did not publish a currency.")
        else:
            try:
                usd = to_usd(local_price if sale_price is None else sale_price, currency, fx.rates)
            except MissingRate as exc:
                notes.append(f"USD not converted: {exc}.")
            if single is not None and single_note_currency:
                try:
                    single_usd = to_usd(single, single_note_currency, fx.rates)
                    notes.append(f"Single supplement is about ${single_usd:,.2f} USD before card fees.")
                except MissingRate:
                    pass

    deposit_usd = None
    if deposit_amount is not None and deposit_currency and fx is not None:
        try:
            deposit_usd = to_usd(deposit_amount, deposit_currency, fx.rates)
        except MissingRate:
            deposit_usd = None

    return PriceRow(
        region=region_name(rep),
        locales=sorted(members, key=_locale_sort_key),
        currency=currency.upper() if currency else None,
        departure_start=departure,
        departure_end=end if status == "ok" else None,
        status=status,
        reason=reason,
        local_price=local_price,
        sale_price=sale_price,
        promo=promo,
        usd=usd,
        gap_usd=None,
        gap_pct=None,
        single_supplement=single,
        deposit_amount=deposit_amount,
        deposit_currency=deposit_currency.upper() if deposit_currency else None,
        deposit_days=deposit_days,
        deposit_non_refundable=deposit_non_refundable,
        deposit_usd=deposit_usd,
        notes=notes,
    )


def _deposit(
    members: list[str],
    pages: dict[str, TripPage],
    notes: list[str],
) -> tuple:
    found: list[TripPage] = []
    for locale in members:
        page = pages.get(locale)
        if page is None or page.deposit_amount is None:
            continue
        found.append(page)
    if not found:
        return None, None, None, None
    rep_locale = _representative(members)
    chosen = next((page for page in found if page.locale == rep_locale), found[0])
    signatures = {
        (page.deposit_amount, (page.deposit_currency or "").upper(), page.deposit_pay_in_full_days, page.deposit_non_refundable)
        for page in found
    }
    if len(signatures) > 1:
        bits = [
            f"{region_name(page.locale)} {(page.deposit_currency or '').upper()} {page.deposit_amount}"
            for page in found
        ]
        notes.append("Deposit differs within this price list: " + "; ".join(bits) + ".")
    if chosen.deposit_non_refundable:
        notes.append("Deposit is published as non-refundable.")
    return (
        chosen.deposit_amount,
        chosen.deposit_currency,
        chosen.deposit_pay_in_full_days,
        chosen.deposit_non_refundable,
    )


def _apply_us_gap(rows: list[PriceRow]) -> None:
    baseline = next((row for row in rows if BASELINE_LOCALE in row.locales and row.status == "ok" and row.usd is not None), None)
    if baseline is None or baseline.usd is None:
        return
    for row in rows:
        if row.status != "ok" or row.usd is None:
            continue
        diff, pct = gap(row.usd, baseline.usd)
        row.gap_usd = diff
        row.gap_pct = pct


def _row_sort_key(row: PriceRow) -> tuple:
    missing = row.usd is None or row.status != "ok"
    return (row.departure_start, missing, row.usd if row.usd is not None else 0, row.region)


def _date_flags(departure: str, rows: list[PriceRow]) -> list[str]:
    flags: list[str] = []
    ok = [row for row in rows if row.status == "ok"]
    promos = {row.region: (row.promo or "none") for row in ok}
    if promos and len(set(promos.values())) > 1:
        sale_regions = [name for name, promo in promos.items() if promo != "none"]
        plain = [name for name, promo in promos.items() if promo == "none"]
        flags.append(
            f"{departure}: promo is not on every region "
            f"(with promo: {', '.join(sale_regions) or 'none'}; "
            f"without: {', '.join(plain) or 'none'})."
        )
    ends = {row.departure_end for row in ok if row.departure_end}
    if len(ends) > 1:
        flags.append(f"{departure}: the trip end date differs across regions ({', '.join(sorted(ends))}).")
    deposits = []
    for row in ok:
        if row.deposit_usd is None:
            continue
        deposits.append((row.region, row.deposit_usd))
    if len({amount for _, amount in deposits}) > 1:
        spread = ", ".join(f"{name} ${amount:,.2f}" for name, amount in deposits)
        flags.append(f"{departure}: published deposits convert to different USD amounts ({spread}).")
    days = {row.deposit_days for row in ok if row.deposit_days is not None}
    if len(days) > 1:
        flags.append(f"{departure}: pay-in-full deadlines differ ({', '.join(str(item) for item in sorted(days))} days).")
    refund = {row.deposit_non_refundable for row in ok if row.deposit_non_refundable is not None}
    if len(refund) > 1:
        flags.append(f"{departure}: regions disagree on whether the deposit is refundable.")
    return flags


def _product_flags(pages: dict[str, TripPage], fx: FxTable | None, rows: list[PriceRow]) -> list[str]:
    flags: list[str] = []
    fingerprints = {
        page.inclusions.fingerprint
        for page in pages.values()
        if page.error is None and page.inclusions.fingerprint
    }
    if len(fingerprints) > 1:
        flags.append("Inclusions or trip notes differ between regional pages.")
        tax = {
            page.locale: page.inclusions.tax_note
            for page in pages.values()
            if page.error is None and page.inclusions.tax_note
        }
        unique_tax = set(tax.values())
        if len(unique_tax) > 1:
            flags.append("Tax wording differs between regional pages.")
    if fx is not None:
        used = {row.currency for row in rows if row.status == "ok" and row.currency}
        worst: tuple[str, object] | None = None
        for currency in sorted(used):
            divergence = fx.divergence_pct(currency)
            if divergence is None:
                continue
            if worst is None or divergence > worst[1]:
                worst = (currency, divergence)
            if divergence >= 1:
                flags.append(
                    f"FX cross-check for {currency} differs by {divergence}% "
                    "(Frankfurter vs open.er-api.com). USD uses open.er-api.com."
                )
        if fx.cross_check_error:
            flags.append(f"Frankfurter cross-check unavailable: {fx.cross_check_error}")
    return flags


def _verdict(report: ComparisonReport, departure: str) -> str:
    rows = [row for row in report.rows if row.departure_start == departure and row.status == "ok" and row.usd is not None]
    if not rows:
        return f"{departure}: no published price could be converted to USD."
    cheapest = min(rows, key=lambda row: row.usd or 0)
    ties = [row for row in rows if row.usd == cheapest.usd]
    names = " and ".join(row.region for row in ties)
    usd_bit = _money_usd(cheapest.usd)
    baseline = next((row for row in rows if BASELINE_LOCALE in row.locales), None)
    if baseline is None or cheapest.gap_usd is None or cheapest.gap_pct is None:
        return (
            f"{departure}: cheapest listed region is {names} at {usd_bit} USD. "
            "The US price was unavailable, so the gap was not calculated."
        )
    if BASELINE_LOCALE in cheapest.locales and len(ties) == 1:
        return f"{departure}: the United States list is the cheapest (or tied) at {usd_bit} USD."
    savings = abs(cheapest.gap_usd)
    pct = abs(cheapest.gap_pct)
    direction = "below" if cheapest.gap_usd < 0 else "above"
    return (
        f"{departure}: cheapest region is {names} at {usd_bit} USD, "
        f"${savings:,.2f} ({pct}%) {direction} the US price of {_money_usd(baseline.usd)}."
    )


def _money_usd(amount) -> str:
    if amount is None:
        return "—"
    return f"${amount:,.2f}"
