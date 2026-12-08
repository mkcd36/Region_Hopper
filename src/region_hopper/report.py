"""Markdown, CSV, and JSON renderings of a comparison.

USD figures are mid-market conversions rounded half-up to the cent.
The USD column is the payable price: the sale price when one was published,
otherwise the list price. A missing figure is an em dash or a JSON null.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from region_hopper.models import ComparisonReport, PriceRow

_SYMBOLS = {
    "USD": "$",
    "AUD": "A$",
    "CAD": "C$",
    "NZD": "NZ$",
    "GBP": "£",
    "EUR": "€",
    "CHF": "CHF ",
    "ZAR": "R",
}


def render_markdown(report: ComparisonReport) -> str:
    lines: list[str] = []
    title = report.product_name or report.product_code or "Trip"
    code = f" ({report.product_code})" if report.product_code else ""
    lines.append(f"# {title}{code}")
    lines.append("")
    lines.append(f"Source: {report.source_url}")
    if report.duration_days:
        lines.append(f"Duration: {report.duration_days} days")
    lines.append(f"Fetched: {report.fetched_at}")
    lines.append("")
    lines.extend(_fx_lines(report))
    lines.append("")
    lines.append(report.api_behavior)
    lines.append("")
    for verdict in report.verdicts:
        lines.append(f"**{verdict}**")
    lines.append("")
    lines.append(
        "USD is the mid-market value of the payable price (sale price when the "
        "region publishes one, otherwise the list price), rounded half up to the cent. "
        "Percentages are rounded half up to 0.1%. Card fees are not included."
    )
    lines.append("")
    headers = [
        "Region",
        "Departure",
        "Local price",
        "Sale / promo",
        "USD",
        "Gap vs US",
        "Single supplement",
        "Deposit",
        "Notes",
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in report.rows:
        cells = [
            row.region,
            _departure(row),
            _fmt_money(row.local_price, row.currency) if row.status == "ok" else "—",
            _sale(row),
            _fmt_usd(row.usd),
            _fmt_gap(row),
            _fmt_money(row.single_supplement, row.currency) if row.single_supplement is not None else "—",
            _fmt_deposit(row),
            _notes(row),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    if report.flags:
        lines.append("## Flags")
        lines.append("")
        for flag in report.flags:
            lines.append(f"- {flag}")
        lines.append("")
    lines.append(
        "A cheaper published price is not a booking instruction. "
        "Read the regional booking conditions, card currency, and the README caveats before paying."
    )
    lines.append("")
    return "\n".join(lines)


def render_csv(report: ComparisonReport) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "region",
            "locales",
            "departure_start",
            "departure_end",
            "currency",
            "local_price",
            "sale_price",
            "promo",
            "usd",
            "gap_usd",
            "gap_pct",
            "single_supplement",
            "deposit",
            "deposit_currency",
            "deposit_days",
            "deposit_non_refundable",
            "status",
            "reason",
            "notes",
        ]
    )
    for row in report.rows:
        writer.writerow(
            [
                row.region,
                " ".join(row.locales),
                row.departure_start,
                row.departure_end or "",
                row.currency or "",
                _plain(row.local_price),
                _plain(row.sale_price),
                row.promo or "",
                _plain(row.usd),
                _plain(row.gap_usd),
                _plain(row.gap_pct),
                _plain(row.single_supplement),
                _plain(row.deposit_amount),
                row.deposit_currency or "",
                "" if row.deposit_days is None else row.deposit_days,
                "" if row.deposit_non_refundable is None else str(row.deposit_non_refundable).lower(),
                row.status,
                row.reason or "",
                " ".join(row.notes),
            ]
        )
    return buffer.getvalue()


def report_json(report: ComparisonReport) -> dict:
    """Agent-facing document. Money values are decimal strings. Null means unpublished."""
    fx = None
    if report.fx is not None:
        used = sorted({row.currency for row in report.rows if row.currency})
        fx = {
            "base": report.fx.base,
            "source": report.fx.source,
            "timestamp": report.fx.source_timestamp,
            "cross_check_source": report.fx.cross_check_source,
            "cross_check_date": report.fx.cross_check_date,
            "cross_check_error": report.fx.cross_check_error,
            "divergence_pct": {
                code: _json_amount(report.fx.divergence_pct(code))
                for code in used
                if report.fx.divergence_pct(code) is not None
            },
        }
    return {
        "operator": report.operator,
        "product": {
            "name": report.product_name,
            "code": report.product_code,
            "id": report.product_id,
            "url": report.source_url,
            "duration_days": report.duration_days,
        },
        "fetched_at": report.fetched_at,
        "selected_dates": report.selected_dates,
        "fx": fx,
        "fx_error": report.fx_error,
        "api_behavior": report.api_behavior,
        "verdicts": report.verdicts,
        "flags": report.flags,
        "rows": [_row_json(row) for row in report.rows],
    }


def _row_json(row: PriceRow) -> dict:
    return {
        "region": row.region,
        "locales": row.locales,
        "departure_start": row.departure_start,
        "departure_end": row.departure_end,
        "status": row.status,
        "reason": row.reason,
        "currency": row.currency,
        "local_price": _json_amount(row.local_price),
        "sale_price": _json_amount(row.sale_price),
        "promo": row.promo,
        "usd": _json_amount(row.usd),
        "gap_usd": _json_amount(row.gap_usd),
        "gap_pct": _json_amount(row.gap_pct),
        "single_supplement": _json_amount(row.single_supplement),
        "deposit": _json_amount(row.deposit_amount),
        "deposit_currency": row.deposit_currency,
        "deposit_days": row.deposit_days,
        "deposit_non_refundable": row.deposit_non_refundable,
        "deposit_usd": _json_amount(row.deposit_usd),
        "notes": row.notes,
    }


def _fx_lines(report: ComparisonReport) -> list[str]:
    if report.fx is None:
        return [f"FX: unavailable ({report.fx_error or 'no rate source'}). Local prices are shown; USD was not estimated."]
    lines = [
        f"FX: {report.fx.source}, USD base, updated {report.fx.source_timestamp}."
    ]
    if report.fx.cross_check_source:
        lines.append(
            f"Cross-check: {report.fx.cross_check_source}"
            + (f" {report.fx.cross_check_date}." if report.fx.cross_check_date else ".")
        )
        divergences = []
        for row in report.rows:
            if not row.currency:
                continue
            divergence = report.fx.divergence_pct(row.currency)
            if divergence is not None and all(code != row.currency for code, _ in divergences):
                divergences.append((row.currency, divergence))
        if divergences:
            currency, divergence = max(divergences, key=lambda item: item[1])
            lines.append(
                f"Largest Frankfurter gap versus open.er-api.com: {currency} {divergence}%."
            )
    elif report.fx.cross_check_error:
        lines.append(f"Cross-check: unavailable ({report.fx.cross_check_error}).")
    return lines


def _departure(row: PriceRow) -> str:
    if row.departure_end:
        return f"{row.departure_start} → {row.departure_end}"
    return row.departure_start


def _sale(row: PriceRow) -> str:
    if row.status != "ok":
        return "—"
    parts: list[str] = []
    if row.sale_price is not None:
        parts.append(_fmt_money(row.sale_price, row.currency))
    if row.promo:
        parts.append(row.promo)
    return " ".join(parts) if parts else "—"


def _fmt_deposit(row: PriceRow) -> str:
    if row.deposit_amount is None:
        return "—"
    text = _fmt_money(row.deposit_amount, row.deposit_currency)
    extra: list[str] = []
    if row.deposit_days is not None:
        extra.append(f"{row.deposit_days} days")
    if row.deposit_non_refundable:
        extra.append("non-refundable")
    if extra:
        return f"{text} ({', '.join(extra)})"
    return text


def _fmt_usd(amount: Decimal | None) -> str:
    if amount is None:
        return "—"
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def _fmt_gap(row: PriceRow) -> str:
    if row.gap_usd is None or row.gap_pct is None:
        return "—"
    money = _fmt_usd(row.gap_usd)
    if row.gap_usd > 0:
        money = "+" + money
    pct = f"{row.gap_pct:+.1f}%"
    return f"{money} ({pct})"


def _fmt_money(amount: Decimal | None, currency: str | None) -> str:
    if amount is None:
        return "—"
    code = (currency or "").upper()
    symbol = _SYMBOLS.get(code, f"{code} " if code else "")
    if amount == amount.to_integral_value():
        number = f"{int(amount):,}"
    else:
        number = f"{amount:,.2f}"
    return f"{symbol}{number}"


def _notes(row: PriceRow) -> str:
    parts: list[str] = []
    if row.status != "ok" and row.reason:
        parts.append(row.reason)
    parts.extend(row.notes)
    text = " ".join(parts).replace("|", "\\|")
    return text or "—"


def _json_amount(amount: Decimal | None) -> str | None:
    if amount is None:
        return None
    return format(amount, "f")


def _plain(amount: Decimal | None) -> str:
    if amount is None:
        return ""
    return format(amount, "f")
