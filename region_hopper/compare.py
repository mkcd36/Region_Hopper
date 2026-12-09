"""Turn local quotes into USD rows, gaps, and a verdict. No estimated prices."""

from __future__ import annotations

import re
from decimal import Decimal

from region_hopper.adapters.base import FetchResult
from region_hopper.fx import FxTable
from region_hopper.models import Comparison, LocalQuote, ReportRow
from region_hopper.money import MoneyError, format_amount, gap_vs_base, quantize_money, to_usd

_TAX_RE = re.compile(r"\b(gst|vat|sales tax|taxes|tax)\b", re.IGNORECASE)
_FALLBACK_ORDER = 99


def _locale_order(fetched: FetchResult) -> dict[str, int]:
    return {spec.code: index for index, spec in enumerate(fetched.locales)}


def _locale_names(fetched: FetchResult) -> dict[str, str]:
    return {spec.code: spec.name for spec in fetched.locales}


def build_comparison(fetched: FetchResult, fx: FxTable) -> Comparison:
    order = _locale_order(fetched)
    clusters = _cluster(fetched.quotes, fetched.source_locale, order)
    dates = _dates(fetched.quotes)
    rows: list[ReportRow] = []
    for day in dates:
        day_rows = [_row_for(cluster, day, fx, fetched) for cluster in clusters]
        _annotate_promos(day_rows, clusters, day)
        rows.extend(_sort_rows(day_rows, order))
    verdicts = [_verdict(day, [row for row in rows if row.departure_start == day]) for day in dates]
    currencies = {code: format(rate, "f") for code, rate in sorted(fx.rates.items()) if code in _used_currencies(fetched.quotes)}
    return Comparison(
        product_code=fetched.product_code,
        product_id=fetched.product_id,
        product_name=fetched.product_name,
        source_url=fetched.source_url,
        source_locale=fetched.source_locale,
        operator=fetched.operator,
        rows=rows,
        verdicts=verdicts,
        fx_source=fx.source,
        fx_updated=fx.updated,
        fx_warnings=list(fx.warnings),
        deep_link=fetched.deep_link_note,
        locale_names=_locale_names(fetched),
        currencies=currencies,
        crosscheck_source=fx.crosscheck_source,
        crosscheck_updated=fx.crosscheck_updated,
    )


def _cluster(quotes: list[LocalQuote], source_locale: str, order: dict[str, int]) -> list[list[str]]:
    by_locale: dict[str, list[LocalQuote]] = {}
    for quote in quotes:
        by_locale.setdefault(quote.locale, []).append(quote)
    grouped: dict[tuple, list[str]] = {}
    for locale, items in by_locale.items():
        grouped.setdefault(_signature(items), []).append(locale)
    clusters: list[list[str]] = []
    for members in grouped.values():
        rep = source_locale if source_locale in members else min(members, key=lambda code: order.get(code, _FALLBACK_ORDER))
        rest = sorted((code for code in members if code != rep), key=lambda code: order.get(code, _FALLBACK_ORDER))
        clusters.append([rep, *rest])
    clusters.sort(key=lambda members: order.get(members[0], _FALLBACK_ORDER))
    return clusters


def _signature(items: list[LocalQuote]) -> tuple:
    # A site with any unpriced departure is never merged: "same published prices" needs prices.
    if any(quote.status != "ok" for quote in items):
        return ("unpriced", items[0].locale)
    return tuple(
        (
            quote.start_date,
            quote.status,
            quote.currency,
            quote.list_price,
            quote.sale_price,
            quote.single_supplement,
            quote.highlight,
            quote.deposit,
            quote.deposit_currency,
            quote.deposit_non_refundable,
            quote.deposit_pay_in_full_days,
            quote.inclusions_fingerprint,
            quote.notes_fingerprint,
        )
        for quote in sorted(items, key=lambda item: item.start_date)
    )


def _dates(quotes: list[LocalQuote]) -> list[str]:
    return sorted({quote.start_date for quote in quotes})


def _row_for(cluster: list[str], day: str, fx: FxTable, fetched: FetchResult) -> ReportRow:
    names = _locale_names(fetched)
    rep = cluster[0]
    quote = _quote(fetched.quotes, rep, day)
    if quote is None:
        raise KeyError(f"{rep} {day}")
    siblings = cluster[1:]
    notes: list[str] = []
    usd: Decimal | None = None
    gap_usd: Decimal | None = None
    gap_pct: Decimal | None = None
    supplement_usd: Decimal | None = None
    deposit_usd: Decimal | None = None
    promo = _promo_label(quote)

    if quote.status == "ok" and quote.payable is not None:
        try:
            usd = to_usd(quote.payable, quote.currency, fx.rates)
        except MoneyError as exc:
            notes.append(f"USD unavailable: {exc}")
    if quote.single_supplement is not None:
        try:
            supplement_usd = to_usd(quote.single_supplement, quote.currency, fx.rates)
        except MoneyError as exc:
            notes.append(f"single supplement USD unavailable: {exc}")
    if quote.deposit is not None and quote.deposit_currency:
        try:
            deposit_usd = to_usd(quote.deposit, quote.deposit_currency, fx.rates)
        except MoneyError as exc:
            notes.append(f"deposit USD unavailable: {exc}")

    us = _quote(fetched.quotes, "us", day)
    us_usd: Decimal | None = None
    if us is not None and us.status == "ok" and us.payable is not None:
        try:
            us_usd = to_usd(us.payable, us.currency, fx.rates)
        except MoneyError:
            us_usd = None
    if usd is not None and us_usd is not None and rep != "us":
        gap_usd, gap_pct = gap_vs_base(usd, us_usd)
    elif rep == "us" and usd is not None:
        gap_usd, gap_pct = quantize_money(Decimal(0)), quantize_money(Decimal(0))

    notes.extend(_difference_notes(quote, us, deposit_usd))
    if siblings:
        links = ", ".join(
            f"[{names.get(code, code)}]({sibling.url})"
            for code in siblings
            if (sibling := _quote(fetched.quotes, code, day)) is not None
        )
        notes.append(f"Same published prices also on: {links}.")
    if quote.availability is not None and quote.status == "ok":
        notes.append(f"{quote.availability} seats listed.")
    if quote.on_request:
        notes.append("On request.")
    if quote.compulsory_single:
        notes.append("Single supplement is compulsory for a solo traveller.")
    if quote.departure_id is not None:
        notes.append(f"Departure id {quote.departure_id}.")
    if not fetched.link_selects_departure:
        notes.append(f"Pick {quote.start_date} on the page; the link does not preselect it.")
    if quote.from_price is not None and quote.from_price_date and quote.from_price_date != quote.start_date:
        notes.append(
            "Headline from-price on this page is "
            f"{format_amount(quote.from_price)} {quote.from_price_currency or ''} "
            f"for {quote.from_price_date}, a different date."
        )
    if quote.page_error and quote.status == "ok":
        notes.append(f"Page details incomplete: {quote.page_error}")
    if quote.reason and quote.status != "ok":
        notes.append(quote.reason)

    region = names.get(rep, rep)
    return ReportRow(
        region=region,
        locales=[rep, *siblings],
        site_urls={
            code: sibling.url
            for code in [rep, *siblings]
            if (sibling := _quote(fetched.quotes, code, day)) is not None
        },
        departure_start=quote.start_date if quote else day,
        departure_end=quote.end_date,
        currency=quote.currency,
        local_price=quote.list_price if quote.status == "ok" else None,
        sale_price=quote.sale_price if quote.status == "ok" else None,
        promo=promo,
        usd=usd,
        gap_usd=gap_usd,
        gap_pct=gap_pct,
        single_supplement=quote.single_supplement,
        single_supplement_currency=quote.currency if quote.single_supplement is not None else None,
        single_supplement_usd=supplement_usd,
        deposit=quote.deposit,
        deposit_currency=quote.deposit_currency,
        deposit_usd=deposit_usd,
        url=quote.url,
        notes=" ".join(notes),
        status=quote.status,
        reason=quote.reason,
    )


def _difference_notes(
    quote: LocalQuote,
    us: LocalQuote | None,
    deposit_usd: Decimal | None,
) -> list[str]:
    if us is None or quote.locale == "us":
        return []
    notes: list[str] = []
    if quote.inclusions_fingerprint and us.inclusions_fingerprint and quote.inclusions_fingerprint != us.inclusions_fingerprint:
        detail = ""
        if quote.inclusions_summary and us.inclusions_summary and quote.inclusions_summary != us.inclusions_summary:
            detail = f" This page: {quote.inclusions_summary}. US page: {us.inclusions_summary}."
        notes.append("Inclusions differ from the US page." + detail)
    if quote.notes_fingerprint and us.notes_fingerprint and quote.notes_fingerprint != us.notes_fingerprint:
        notes.append("Important notes differ from the US page.")
        tax_note = _tax_note(quote.important_notes_text, us.important_notes_text)
        if tax_note:
            notes.append(tax_note)
    if quote.deposit is not None and us.deposit is not None:
        same_face = quote.deposit == us.deposit and (quote.deposit_currency or "").upper() == (
            us.deposit_currency or ""
        ).upper()
        if not same_face:
            left = f"{format_amount(quote.deposit)} {quote.deposit_currency or ''}".strip()
            right = f"{format_amount(us.deposit)} {us.deposit_currency or ''}".strip()
            converted = f" (about {format_amount(deposit_usd)} USD)" if deposit_usd is not None else ""
            notes.append(f"Deposit differs from the US page: {left}{converted} vs {right}.")
        elif deposit_usd is not None and (quote.deposit_currency or "").upper() != "USD":
            notes.append(
                f"Deposit face value is {format_amount(quote.deposit)} {quote.deposit_currency}, "
                f"the same number as the US {format_amount(us.deposit)} {us.deposit_currency} "
                f"but about {format_amount(deposit_usd)} USD at the mid-market rate."
            )
    if quote.deposit_non_refundable != us.deposit_non_refundable and quote.deposit_non_refundable is not None and us.deposit_non_refundable is not None:
        notes.append(
            "Deposit refund flag differs from the US page "
            f"(this region non-refundable={quote.deposit_non_refundable}, US={us.deposit_non_refundable})."
        )
    if (
        quote.deposit_pay_in_full_days is not None
        and us.deposit_pay_in_full_days is not None
        and quote.deposit_pay_in_full_days != us.deposit_pay_in_full_days
    ):
        notes.append(
            f"Pay-in-full window differs: {quote.deposit_pay_in_full_days} days vs US {us.deposit_pay_in_full_days} days."
        )
    return notes


def _tax_note(region_text: str | None, us_text: str | None) -> str | None:
    region_words = _tax_words(region_text)
    us_words = _tax_words(us_text)
    if region_words == us_words:
        return None
    return f"Tax wording differs (this page: {', '.join(region_words) or 'none'}; US page: {', '.join(us_words) or 'none'})."


def _tax_words(text: str | None) -> list[str]:
    if not text:
        return []
    return sorted({match.group(1).lower() for match in _TAX_RE.finditer(text)})


def _annotate_promos(rows: list[ReportRow], clusters: list[list[str]], day: str) -> None:
    promo_regions = [row.region for row in rows if row.promo and row.departure_start == day]
    if not promo_regions or len(promo_regions) == len(rows):
        return
    listed = ", ".join(promo_regions)
    for row in rows:
        extra = f"Promo or highlighted price only in: {listed}."
        row.notes = f"{row.notes} {extra}".strip()


def _promo_label(quote: LocalQuote) -> str:
    if quote.status != "ok":
        return ""
    parts: list[str] = []
    if quote.sale_price is not None:
        parts.append(f"sale {format_amount(quote.sale_price)} {quote.currency}")
    if quote.highlight:
        parts.append("highlighted deal")
    return ", ".join(parts)


def _verdict(day: str, rows: list[ReportRow]) -> str:
    priced = [row for row in rows if row.usd is not None]
    if not priced:
        return f"No published USD price for {day}; nothing to rank."
    cheapest = min(priced, key=lambda row: row.usd or Decimal(0))
    tied = [row for row in priced if row.usd == cheapest.usd]
    us = next((row for row in rows if "us" in row.locales), None)
    names = " and ".join(row.region for row in tied)
    link = cheapest.url
    if us is None or us.usd is None or "us" in cheapest.locales:
        if us is not None and us.usd is not None and "us" in cheapest.locales:
            return (
                f"Cheapest for {day}: {names} at {format_amount(cheapest.usd)} USD, "
                f"same as the US price. {link}"
            )
        return f"Cheapest for {day}: {names} at {format_amount(cheapest.usd)} USD. US price unavailable, so no gap is shown. {link}"
    saving = quantize_money((us.usd or Decimal(0)) - (cheapest.usd or Decimal(0)))
    if saving > 0:
        pct = ((saving / us.usd) * Decimal(100)).quantize(Decimal("0.01"))
        return (
            f"Cheapest for {day}: {names} at {format_amount(cheapest.usd)} USD, "
            f"saving {format_amount(saving)} USD ({pct}%) versus the US price of {format_amount(us.usd)} USD. {link}"
        )
    if saving < 0:
        extra = quantize_money(-saving)
        pct = ((extra / us.usd) * Decimal(100)).quantize(Decimal("0.01"))
        return (
            f"Cheapest published price for {day} is the US price of {format_amount(us.usd)} USD. "
            f"{names} is {format_amount(extra)} USD ({pct}%) higher. {link}"
        )
    return f"Cheapest for {day}: {names} at {format_amount(cheapest.usd)} USD, same as the US price. {link}"


def _sort_rows(rows: list[ReportRow], order: dict[str, int]) -> list[ReportRow]:
    def key(row: ReportRow) -> tuple:
        missing = row.usd is None
        return (missing, row.usd if row.usd is not None else Decimal(0), order.get(row.locales[0], _FALLBACK_ORDER))

    return sorted(rows, key=key)


def _quote(quotes: list[LocalQuote], locale: str, day: str) -> LocalQuote | None:
    for quote in quotes:
        if quote.locale == locale and quote.start_date == day:
            return quote
    return None


def _used_currencies(quotes: list[LocalQuote]) -> set[str]:
    codes = {"USD"}
    for quote in quotes:
        if quote.currency:
            codes.add(quote.currency.upper())
        if quote.deposit_currency:
            codes.add(quote.deposit_currency.upper())
    return codes
