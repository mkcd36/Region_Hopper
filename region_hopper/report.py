"""Markdown, CSV, and JSON renderings. Every data row carries the regional trip URL."""

from __future__ import annotations

import csv
import json
import shlex
import sys
from decimal import Decimal
from io import StringIO
from pathlib import Path

from region_hopper.models import Comparison, ReportRow
from region_hopper.money import format_amount
from region_hopper.rules import HARD_RULES


def render_markdown(comparison: Comparison) -> str:
    title = comparison.product_name or comparison.product_code
    lines = [
        f"# {title}",
        "",
        f"Operator: {comparison.operator}. Product {comparison.product_code} / {comparison.product_id}.",
        f"Source: {comparison.source_url}",
        "",
        f"FX: {comparison.fx_source}, updated {comparison.fx_updated}.",
    ]
    if comparison.crosscheck_source:
        lines.append(
            f"Cross-check: {comparison.crosscheck_source}, {comparison.crosscheck_updated}. "
            "USD amounts use the primary source."
        )
    for warning in comparison.fx_warnings:
        lines.append(f"FX note: {warning}")
    lines.append("")
    lines.append(comparison.deep_link)
    lines.append("")
    if not comparison.verdicts:
        lines.append("No departures to compare.")
    for verdict in comparison.verdicts:
        lines.append(verdict)
        lines.append("")
    lines.append(_table(comparison.rows))
    lines.append("")
    lines.append(
        "USD is the mid-market conversion of the payable price (sale price when one is published, otherwise the list price). "
        "A blank price means the site did not publish one. Nothing in this table is estimated."
    )
    lines.append("")
    return "\n".join(lines)


def render_summary(comparison: Comparison, out_dir: str | None = None, xlsx_path: Path | None = None) -> str:
    """Short plain-text view for the terminal. The full detail lives in the saved files."""
    title = comparison.product_name or comparison.product_code
    lines = [title, f"Exchange rates: {comparison.fx_source}, {comparison.fx_updated}.", ""]
    days = list(dict.fromkeys(row.departure_start for row in comparison.rows))
    if not days:
        lines.append("No departures to compare.")
    for day, verdict in zip(days, comparison.verdicts):
        rows = [row for row in comparison.rows if row.departure_start == day]
        end = next((row.departure_end for row in rows if row.departure_end), None)
        lines.append(f"Departure {day}" + (f" to {end}" if end else ""))
        lines.append(verdict.split(" https://")[0])
        lines.append("")
        table = [("Region", "Local price", "USD", "Saving vs US")]
        for row in rows:
            ok = row.status == "ok"
            table.append(
                (
                    row.region,
                    _payable_local(row) if ok else "unavailable",
                    _money(row.usd, "USD") if row.usd is not None else "—",
                    _saving(row),
                )
            )
        widths = [max(len(item[i]) for item in table) for i in range(4)]
        for number, item in enumerate(table):
            lines.append(
                "  ".join(
                    item[i].ljust(widths[i]) if i == 0 else item[i].rjust(widths[i]) for i in range(4)
                ).rstrip()
            )
            if number == 0:
                lines.append("  ".join("-" * width for width in widths))
        lines.append("")
    if out_dir is not None:
        if xlsx_path is not None:
            lines.append(f"Spreadsheet: {xlsx_path}  (links, deposits, notes)")
        else:
            lines.append("Spreadsheet: not written (see the message above).")
        lines.append(f"Also saved: {out_dir}/report.md, report.csv, result.json")
    if xlsx_path is not None:
        lines.append("")
        lines.append("Open the spreadsheet:")
        lines.append(f"  {open_command(xlsx_path)}")
    return "\n".join(lines) + "\n"


def open_command(path: Path, platform: str | None = None) -> str:
    """Shell command that opens the file with the default app on this OS."""
    platform = platform or sys.platform
    absolute = str(Path(path).resolve())
    if platform.startswith("win"):
        return f'start "" "{absolute}"'
    opener = "open" if platform == "darwin" else "xdg-open"
    return f"{opener} {shlex.quote(absolute)}"


def _payable_local(row: ReportRow) -> str:
    """The local price the USD column converts: the sale price when one is published."""
    if row.sale_price is not None:
        return f"{_money(row.sale_price, row.currency)} (sale)"
    return _money(row.local_price, row.currency)


def _saving(row: ReportRow) -> str:
    if row.gap_usd is None or row.gap_pct is None:
        return "—"
    if row.gap_usd == 0:
        return "US price" if "us" in row.locales else "same as US"
    word = "saves" if row.gap_usd < 0 else "costs"
    return f"{word} {format_amount(abs(row.gap_usd))} ({abs(row.gap_pct):.2f}%)" + ("" if row.gap_usd < 0 else " more")


def render_csv(comparison: Comparison) -> str:
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_CSV_FIELDS)
    writer.writeheader()
    for row in comparison.rows:
        writer.writerow(_csv_row(row))
    return buffer.getvalue()


def comparison_dict(comparison: Comparison) -> dict:
    return {
        "schema_version": 1,
        "operator": comparison.operator,
        "product": {
            "code": comparison.product_code,
            "id": comparison.product_id,
            "name": comparison.product_name,
            "source_url": comparison.source_url,
            "source_locale": comparison.source_locale,
        },
        "fx": {
            "source": comparison.fx_source,
            "updated": comparison.fx_updated,
            "base": "USD",
            "rates_used": comparison.currencies,
            "crosscheck_source": comparison.crosscheck_source,
            "crosscheck_updated": comparison.crosscheck_updated,
            "warnings": comparison.fx_warnings,
        },
        "deep_link": comparison.deep_link,
        "verdicts": comparison.verdicts,
        "rows": [_json_row(row) for row in comparison.rows],
        "rules": list(HARD_RULES),
        "markdown": render_markdown(comparison),
    }


def render_json(comparison: Comparison) -> str:
    return json.dumps(comparison_dict(comparison), indent=2, ensure_ascii=False) + "\n"


def _table(rows: list[ReportRow]) -> str:
    header = (
        "| Region | Departure | Local price | Sale / promo | USD | Gap vs US $ | Gap vs US % "
        "| Single supplement | Deposit | Regional link | Notes |"
    )
    rule = "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    body = [header, rule]
    if not rows:
        body.append("| — | — | — | — | — | — | — | — | — | — | No rows. |")
        return "\n".join(body)
    for row in rows:
        departure = row.departure_start
        if row.departure_end:
            departure = f"{row.departure_start} to {row.departure_end}"
        local = _money(row.local_price, row.currency) if row.status == "ok" else "unavailable"
        link = f"[{row.region}]({row.url})"
        cells = [
            _cell(row.region),
            _cell(departure),
            _cell(local),
            _cell(row.promo or "—"),
            _cell(_money(row.usd, "USD") if row.usd is not None else "unavailable"),
            _cell(_signed(row.gap_usd)),
            _cell(_pct(row.gap_pct)),
            _cell(_supplement(row)),
            _cell(_deposit(row)),
            link,
            _cell(row.notes or "—"),
        ]
        body.append("| " + " | ".join(cells) + " |")
    return "\n".join(body)


def _money(amount: Decimal | None, currency: str) -> str:
    if amount is None:
        return "—"
    return f"{format_amount(amount)} {currency}"


def _signed(amount: Decimal | None) -> str:
    if amount is None:
        return "—"
    text = format_amount(amount)
    if amount > 0 and not text.startswith("+"):
        return f"+{text}"
    return text


def _pct(amount: Decimal | None) -> str:
    if amount is None:
        return "—"
    text = f"{amount:.2f}%"
    if amount > 0:
        return f"+{text}"
    return text


def _supplement(row: ReportRow) -> str:
    if row.single_supplement is None:
        return "—"
    text = f"{format_amount(row.single_supplement)} {row.single_supplement_currency or ''}".strip()
    if row.single_supplement_usd is not None:
        text += f" (about {format_amount(row.single_supplement_usd)} USD)"
    return text


def _deposit(row: ReportRow) -> str:
    if row.deposit is None:
        if row.status != "ok":
            return "—"
        return "unavailable"
    text = f"{format_amount(row.deposit)} {row.deposit_currency or ''}".strip()
    if row.deposit_usd is not None:
        text += f" (about {format_amount(row.deposit_usd)} USD)"
    return text


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ")


_CSV_FIELDS = [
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
    "single_supplement_currency",
    "single_supplement_usd",
    "deposit",
    "deposit_currency",
    "deposit_usd",
    "url",
    "status",
    "notes",
]


def _csv_row(row: ReportRow) -> dict[str, str]:
    return {
        "region": row.region,
        "locales": " ".join(row.locales),
        "departure_start": row.departure_start,
        "departure_end": row.departure_end or "",
        "currency": row.currency,
        "local_price": _plain(row.local_price),
        "sale_price": _plain(row.sale_price),
        "promo": row.promo,
        "usd": _plain(row.usd),
        "gap_usd": _plain(row.gap_usd),
        "gap_pct": _plain(row.gap_pct),
        "single_supplement": _plain(row.single_supplement),
        "single_supplement_currency": row.single_supplement_currency or "",
        "single_supplement_usd": _plain(row.single_supplement_usd),
        "deposit": _plain(row.deposit),
        "deposit_currency": row.deposit_currency or "",
        "deposit_usd": _plain(row.deposit_usd),
        "url": row.url,
        "status": row.status,
        "notes": row.notes,
    }


def _json_row(row: ReportRow) -> dict:
    payload = _csv_row(row)
    payload["locales"] = list(row.locales)
    payload["reason"] = row.reason
    return payload


def _plain(amount: Decimal | None) -> str:
    if amount is None:
        return ""
    return format(amount, "f")
