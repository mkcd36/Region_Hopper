from decimal import Decimal

from openpyxl import load_workbook

from datetime import datetime
from pathlib import Path

from region_hopper.cli import xlsx_name
from region_hopper.report import open_command, render_summary
from region_hopper.xlsx import CHEAPEST_FILL, COL, COLUMNS, site_rows, write_xlsx
from tests.test_compare_and_report import fixture_comparison


def _header_row(sheet):
    headers = [name for name, _width in COLUMNS]
    for row in sheet.iter_rows():
        if [cell.value for cell in row[: len(headers)]] == headers:
            return row[0].row
    raise AssertionError("header row not found")


def _load(fixtures, tmp_path):
    comparison = fixture_comparison(fixtures)
    comparison.rows.reverse()  # most expensive first, so the workbook must sort them
    path = tmp_path / "report.xlsx"
    write_xlsx(comparison, path)
    sheet = load_workbook(path)["Comparison"]
    header = _header_row(sheet)
    return comparison, sheet, header, range(header + 1, sheet.max_row + 1)


def test_every_site_row_links_to_its_own_regional_page(fixtures, tmp_path):
    _comparison, sheet, _header, data = _load(fixtures, tmp_path)
    by_region = {sheet.cell(r, COL["Region"]).value: r for r in data}
    # The US row's shared price list (US + Global en) is expanded back to each site.
    for region, code in [("United States", "us"), ("Global (en)", "en"), ("Europe", "eu"), ("Australia", "au")]:
        r = by_region[region]
        url = sheet.cell(r, COL["Regional site"]).value
        assert url.startswith(f"https://www.intrepidtravel.com/{code}/uzbekistan/central-asia-five-stans-express-174262")
        assert sheet.cell(r, COL["Regional site"]).hyperlink.target == url
        assert sheet.cell(r, COL["Region"]).hyperlink.target == url
    assert sheet.cell(by_region["Global (en)"], COL["Price in USD"]).value == sheet.cell(by_region["United States"], COL["Price in USD"]).value
    assert len(list(data)) == 9  # 8 price lists, US one shared with Global (en)
    for r in data:
        assert sheet.cell(r, COL["Regional site"]).hyperlink is not None
        assert "](" not in (sheet.cell(r, COL["Notes"]).value or "")


def test_rows_are_sorted_by_usd_lowest_first_with_cheapest_green(fixtures, tmp_path):
    _comparison, sheet, _header, data = _load(fixtures, tmp_path)
    prices = [sheet.cell(r, COL["Price in USD"]).value for r in data]
    assert prices == sorted(prices)
    first = data[0]
    assert sheet.cell(first, COL["Region"]).value == "Australia"
    assert sheet.cell(first, COL["Price in USD"]).value == float(Decimal("6953.47"))
    assert sheet.cell(first, COL["Saving vs US (USD)"]).value == float(Decimal("2076.53"))
    assert abs(sheet.cell(first, COL["Saving vs US (%)"]).value - 0.23) < 1e-9
    assert sheet.cell(first, 1).fill.fgColor.rgb.endswith(CHEAPEST_FILL.fgColor.rgb)
    assert not sheet.cell(data[-1], 1).fill.fgColor.rgb.endswith(CHEAPEST_FILL.fgColor.rgb)


def test_unpriced_sites_sort_last(fixtures):
    comparison = fixture_comparison(fixtures)
    comparison.rows.reverse()
    comparison.rows[0].status = "unavailable"
    comparison.rows[0].usd = None
    items = site_rows(comparison.rows)
    assert items[-1].row is comparison.rows[0]
    usd = [item.row.usd for item in items if item.row.usd is not None]
    assert usd == sorted(usd)


def test_summary_is_short_and_points_to_the_spreadsheet(fixtures):
    comparison = fixture_comparison(fixtures)
    xlsx = Path("region-hopper-out/report-KFSS-2026-12-08_193215.xlsx")
    text = render_summary(comparison, "region-hopper-out", xlsx)
    assert "Cheapest for 2027-05-17: Australia at 6,953.47 USD" in text
    assert "https://" not in text
    assert "saves 2,076.53 (23.00%)" in text
    assert "US price" in text
    assert "Spreadsheet: region-hopper-out/report-KFSS-2026-12-08_193215.xlsx" in text
    assert text.rstrip().splitlines()[-1].strip() == open_command(xlsx)


def test_summary_without_a_workbook_gives_no_open_command(fixtures):
    text = render_summary(fixture_comparison(fixtures), "region-hopper-out", None)
    assert "Spreadsheet: not written" in text
    assert "Open the spreadsheet" not in text


def test_workbook_name_is_timestamped_per_run():
    first = xlsx_name("EEPJ", datetime(2026, 12, 8, 19, 32, 15))
    second = xlsx_name("EEPJ", datetime(2026, 12, 8, 19, 32, 16))
    assert first == "report-EEPJ-2026-12-08_193215.xlsx"
    assert first != second
    assert xlsx_name("a/b c", datetime(2026, 12, 8, 19, 32, 15)) == "report-abc-2026-12-08_193215.xlsx"


def test_open_command_per_platform(tmp_path):
    path = tmp_path / "My Projects" / "report.xlsx"
    assert open_command(path, "darwin") == f"open '{path.resolve()}'"
    assert open_command(path, "linux") == f"xdg-open '{path.resolve()}'"
    assert open_command(path, "win32") == f'start "" "{path.resolve()}"'


def test_summary_local_price_is_the_sale_price_the_usd_column_converts(fixtures):
    comparison = fixture_comparison(fixtures)
    au = next(row for row in comparison.rows if "au" in row.locales)
    au.sale_price = Decimal("9000")
    text = render_summary(comparison, "region-hopper-out", None)
    au_line = next(line for line in text.splitlines() if line.startswith("Australia"))
    assert "9,000 AUD (sale)" in au_line
    assert "10,580 AUD" not in au_line and f"{au.local_price:,.0f} AUD " not in au_line
    us_line = next(line for line in text.splitlines() if line.startswith("United States"))
    assert "(sale)" not in us_line


def test_site_rows_use_each_sites_own_url_not_a_path_rewrite(fixtures):
    comparison = fixture_comparison(fixtures)
    us = next(row for row in comparison.rows if "us" in row.locales)
    # An operator whose sites differ by domain, not by a /{locale}/ path segment.
    us.url = "https://www.example.com/trips/x"
    us.site_urls = {"us": us.url, "en": "https://www.example.co.uk/trips/x"}
    items = {item.locale: item.url for item in site_rows([us])}
    assert items["en"] == "https://www.example.co.uk/trips/x"
    assert items["us"] == "https://www.example.com/trips/x"
