"""Formatted Excel workbook for people. report.csv stays the plain machine file.

One row per regional site (a shared price list is expanded back to each site that
publishes it), each with a clickable link to that site's trip page, sorted by USD
price, lowest first. Rows without a price go last.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from region_hopper.models import Comparison, ReportRow

MONEY = "#,##0.00"
PERCENT = "+0.00%;-0.00%;0.00%"
HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
CHEAPEST_FILL = PatternFill("solid", fgColor="D8F0DC")
US_FILL = PatternFill("solid", fgColor="EEF2F7")
LINK_FONT = Font(color="1F5FBF", underline="single")
_MD_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")

# (header, width)
COLUMNS = [
    ("Region", 16),
    ("Departure", 25),
    ("Local price", 15),
    ("Sale price", 12),
    ("Price in USD", 13),
    ("Saving vs US (USD)", 17),
    ("Saving vs US (%)", 15),
    ("Regional site", 70),
    ("Single supplement (USD)", 20),
    ("Deposit", 13),
    ("Deposit (USD)", 13),
    ("Status", 11),
    ("Notes", 90),
]
COL = {name: index for index, (name, _width) in enumerate(COLUMNS, start=1)}


@dataclass
class SiteRow:
    """One regional site's line: a report row plus that site's own name and link."""

    row: ReportRow
    locale: str
    region: str
    url: str


def site_rows(rows: list[ReportRow], names: dict[str, str] | None = None) -> list[SiteRow]:
    """Expand shared price lists to one line per site, sorted by USD, lowest first."""
    expanded: list[SiteRow] = []
    for row in rows:
        primary = row.locales[0] if row.locales else ""
        for locale in row.locales or [primary]:
            # Each site's own URL from its quote; operators differ in domain and path shape.
            url = row.url if locale == primary else row.site_urls.get(locale, row.url)
            region = row.region if locale == primary else (names or {}).get(locale, locale.upper())
            expanded.append(SiteRow(row=row, locale=locale, region=region, url=url))
    priced = [item for item in expanded if item.row.status == "ok" and item.row.usd is not None]
    unpriced = [item for item in expanded if item not in priced]
    priced.sort(key=lambda item: (item.row.usd, item.row.departure_start, item.region))
    return priced + unpriced


def write_xlsx(comparison: Comparison, path: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Comparison"

    title = comparison.product_name or comparison.product_code
    sheet["A1"] = title
    sheet["A1"].font = Font(bold=True, size=14)
    info = [
        f"Product {comparison.product_code} / {comparison.product_id}. Source: {comparison.source_url}",
        f"Exchange rates: {comparison.fx_source}, updated {comparison.fx_updated}.",
        *(verdict.split(" https://")[0] for verdict in comparison.verdicts),
        "Sorted by price in USD, lowest first. Saving is positive when the site is cheaper than the US site. "
        "Green rows are the cheapest price for that departure. The link opens that site's trip page; pick the date there.",
    ]
    for offset, line in enumerate(info, start=2):
        sheet.cell(row=offset, column=1, value=line).font = Font(italic=True, color="555555")

    header_row = len(info) + 3
    for col, (name, width) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=header_row, column=col, value=name)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(col)].width = width
    sheet.row_dimensions[header_row].height = 30

    cheapest = _cheapest_usd_by_departure(comparison.rows)
    items = site_rows(comparison.rows, comparison.locale_names)
    for index, item in enumerate(items, start=header_row + 1):
        _write_row(sheet, index, item, cheapest)

    last_row = header_row + max(len(items), 1)
    sheet.freeze_panes = sheet.cell(row=header_row + 1, column=2)
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(COLUMNS))}{last_row}"
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)


def _write_row(sheet, index: int, item: SiteRow, cheapest: dict[str, Decimal]) -> None:
    row = item.row
    departure = row.departure_start
    if row.departure_end:
        departure = f"{row.departure_start} to {row.departure_end}"
    ok = row.status == "ok"
    values = {
        "Region": item.region,
        "Departure": departure,
        "Local price": _num(row.local_price) if ok else None,
        "Sale price": _num(row.sale_price),
        "Price in USD": _num(row.usd),
        "Saving vs US (USD)": _num(-row.gap_usd) if row.gap_usd is not None else None,
        "Saving vs US (%)": float(-row.gap_pct / 100) if row.gap_pct is not None else None,
        "Regional site": item.url,
        "Single supplement (USD)": _num(row.single_supplement_usd),
        "Deposit": _num(row.deposit),
        "Deposit (USD)": _num(row.deposit_usd),
        "Status": "ok" if ok else (row.reason or row.status),
        "Notes": _MD_LINK.sub(r"\1", row.notes or ""),
    }
    for name, value in values.items():
        cell = sheet.cell(row=index, column=COL[name], value=value)
        cell.alignment = Alignment(vertical="top")
    for name in ("Sale price", "Price in USD", "Saving vs US (USD)", "Single supplement (USD)", "Deposit (USD)"):
        sheet.cell(row=index, column=COL[name]).number_format = MONEY
    sheet.cell(row=index, column=COL["Saving vs US (%)"]).number_format = PERCENT
    sheet.cell(row=index, column=COL["Local price"]).number_format = _with_currency(row.currency)
    sheet.cell(row=index, column=COL["Sale price"]).number_format = _with_currency(row.currency)
    sheet.cell(row=index, column=COL["Deposit"]).number_format = _with_currency(row.deposit_currency)

    for name in ("Region", "Regional site"):
        cell = sheet.cell(row=index, column=COL[name])
        cell.hyperlink = item.url
        cell.font = LINK_FONT

    if ok and row.usd is not None and cheapest.get(row.departure_start) == row.usd:
        fill = CHEAPEST_FILL
    elif item.locale == "us":
        fill = US_FILL
    else:
        fill = None
    if fill is not None:
        for col in range(1, len(COLUMNS) + 1):
            sheet.cell(row=index, column=col).fill = fill
    if item.locale == "us":
        sheet.cell(row=index, column=COL["Region"]).font = Font(bold=True, color="1F5FBF", underline="single")


def _cheapest_usd_by_departure(rows: list[ReportRow]) -> dict[str, Decimal]:
    best: dict[str, Decimal] = {}
    for row in rows:
        if row.status != "ok" or row.usd is None:
            continue
        if row.departure_start not in best or row.usd < best[row.departure_start]:
            best[row.departure_start] = row.usd
    return best


def _with_currency(currency: str | None) -> str:
    return f'#,##0.00 "{currency}"' if currency else MONEY


def _num(amount: Decimal | None) -> float | None:
    return None if amount is None else float(amount)
