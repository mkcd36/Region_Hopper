"""Align regions, convert with the captured rates, and refuse to invent a price."""

from __future__ import annotations

import json
from decimal import Decimal

from region_hopper.adapters.intrepid import parse_departures, parse_trip_page
from region_hopper.compare import build_report
from region_hopper.models import DepartureQuote, TripPage
from region_hopper.report import render_csv, render_markdown, report_json

from tests.conftest import DEPARTURE, FIXTURES, REFERENCE_PRICES, TRIP_URL

EUR_LOCALES = ["eu", "ie", "be", "nl", "de", "mt"]


def _quotes(locale: str) -> dict[str, DepartureQuote]:
    payload = json.loads((FIXTURES / f"{locale}.json").read_text())
    return parse_departures(payload)


def _page(locale: str, currency: str, **overrides) -> TripPage:
    page = TripPage(
        url=f"https://www.intrepidtravel.com/{locale}/uzbekistan/central-asia-five-stans-express-174262",
        locale=locale,
        name="Central Asia: Five Stans Express",
        product_code="KFSS",
        product_id=174262,
        currency=currency,
        deposit_amount=Decimal("400"),
        deposit_currency=currency,
        deposit_pay_in_full_days=56,
        deposit_non_refundable=False,
    )
    for key, value in overrides.items():
        setattr(page, key, value)
    return page


def _report(fx_table, **extra_pages):
    us_html = parse_trip_page((FIXTURES / "us.html").read_text(encoding="utf-8"), TRIP_URL)
    pages = {
        "us": us_html,
        "en": _page("en", "usd"),
        "au": _page("au", "aud", deposit_amount=Decimal("400"), deposit_currency="aud"),
        "ca": _page("ca", "cad"),
        "nz": _page("nz", "nzd"),
        "uk": _page("uk", "gbp", deposit_amount=Decimal("200"), deposit_currency="gbp"),
        "ch": _page("ch", "chf"),
        "za": _page("za", "zar"),
    }
    for locale in EUR_LOCALES:
        pages[locale] = _page(locale, "eur")
    pages.update(extra_pages)
    quotes = {locale: _quotes(locale) for locale in REFERENCE_PRICES}
    quotes["en"] = quotes["us"]
    for locale in EUR_LOCALES:
        if locale != "eu":
            quotes[locale] = quotes["eu"]
    return build_report(
        source_url=TRIP_URL,
        product_name=us_html.name,
        product_code="KFSS",
        product_id=174262,
        duration_days=24,
        pages=pages,
        quotes_by_locale=quotes,
        selected_dates=[DEPARTURE],
        fx=fx_table,
        fx_error=None,
        api_behavior="prices follow currency_code",
        fetched_at="2026-12-08T20:00:00+00:00",
    )


def test_reference_departure_converts_and_names_australia(fx_table):
    report = _report(fx_table)
    by_region = {row.region: row for row in report.rows}
    us = by_region["United States"]
    au = by_region["Australia"]
    assert us.local_price == Decimal("9030")
    assert us.usd == Decimal("9030.00")
    assert us.gap_usd == Decimal("0.00")
    assert us.gap_pct == Decimal("0.0")
    assert "en" in us.locales
    assert au.local_price == Decimal("10560")
    assert au.currency == "AUD"
    assert au.usd == Decimal("6953.47")
    assert au.gap_usd == Decimal("-2076.53")
    assert au.gap_pct == Decimal("-23.0")
    assert au.single_supplement == Decimal("1685")
    assert au.departure_end == "2027-06-09"
    priced = [row for row in report.rows if row.usd is not None]
    assert min(priced, key=lambda row: row.usd).region == "Australia"
    assert "Australia" in report.verdicts[0]
    assert "23.0%" in report.verdicts[0]
    assert "below" in report.verdicts[0]


def test_shared_currency_regions_collapse_to_one_row(fx_table):
    report = _report(fx_table)
    eur_rows = [row for row in report.rows if row.currency == "EUR" and row.status == "ok"]
    assert len(eur_rows) == 1
    assert eur_rows[0].region == "Europe"
    note = " ".join(eur_rows[0].notes)
    for name in ("Ireland", "Belgium", "Netherlands", "Germany", "Malta"):
        assert name in note
    us = next(row for row in report.rows if row.region == "United States")
    assert "Global (en)" in " ".join(us.notes)


def test_every_reference_local_price_is_present(fx_table):
    report = _report(fx_table)
    found = {row.currency: row.local_price for row in report.rows if row.status == "ok"}
    assert found["USD"] == Decimal("9030")
    assert found["CAD"] == Decimal("10860")
    assert found["GBP"] == Decimal("5745")
    assert found["NZD"] == Decimal("13190")
    assert found["CHF"] == Decimal("6085")
    assert found["ZAR"] == Decimal("128360")
    assert found["EUR"] == Decimal("6650")


def test_failed_region_does_not_inherit_another_price(fx_table):
    failed = TripPage(
        url="https://www.intrepidtravel.com/xx/trip",
        locale="xx",
        currency=None,
        error="HTTP 503 region page unavailable",
    )
    report = _report(fx_table, xx=failed)
    row = next(item for item in report.rows if "xx" in item.locales)
    assert row.status == "unavailable"
    assert row.local_price is None
    assert row.sale_price is None
    assert row.usd is None
    assert row.gap_usd is None
    assert "503" in (row.reason or "")
    assert row.local_price != Decimal("9030")


def test_missing_departure_is_unavailable_without_a_price(fx_table):
    quotes = {locale: _quotes(locale) for locale in REFERENCE_PRICES}
    for quote_map in quotes.values():
        quote_map.pop(DEPARTURE, None)
    us_html = parse_trip_page((FIXTURES / "us.html").read_text(encoding="utf-8"), TRIP_URL)
    pages = {locale: _page(locale, currency.lower()) for locale, (_, currency) in REFERENCE_PRICES.items()}
    pages["us"] = us_html
    report = build_report(
        source_url=TRIP_URL,
        product_name="Central Asia: Five Stans Express",
        product_code="KFSS",
        product_id=174262,
        duration_days=24,
        pages=pages,
        quotes_by_locale=quotes,
        selected_dates=[DEPARTURE],
        fx=fx_table,
        fx_error=None,
        api_behavior="test",
        fetched_at="2026-12-08T20:00:00+00:00",
    )
    assert report.rows
    assert all(row.local_price is None and row.usd is None for row in report.rows)
    assert all(row.status == "unavailable" for row in report.rows)
    assert "not listed" in (report.rows[0].reason or "")


def test_promo_only_in_one_region_is_flagged(fx_table):
    report = _report(fx_table)
    # Rebuild with a sale on Australia only.
    quotes = {locale: _quotes(locale) for locale in REFERENCE_PRICES}
    quotes["en"] = quotes["us"]
    for locale in EUR_LOCALES:
        if locale != "eu":
            quotes[locale] = quotes["eu"]
    au = quotes["au"][DEPARTURE]
    au.sale_price = Decimal("9000")
    au.is_highlight = True
    us_html = parse_trip_page((FIXTURES / "us.html").read_text(encoding="utf-8"), TRIP_URL)
    pages = {
        "us": us_html,
        "au": _page("au", "aud"),
    }
    report = build_report(
        source_url=TRIP_URL,
        product_name="Central Asia: Five Stans Express",
        product_code="KFSS",
        product_id=174262,
        duration_days=24,
        pages=pages,
        quotes_by_locale={"us": quotes["us"], "au": quotes["au"]},
        selected_dates=[DEPARTURE],
        fx=fx_table,
        fx_error=None,
        api_behavior="test",
        fetched_at="2026-12-08T20:00:00+00:00",
    )
    au_row = next(row for row in report.rows if row.region == "Australia")
    assert au_row.sale_price == Decimal("9000")
    assert au_row.promo == "sale, highlighted"
    assert au_row.usd == Decimal("5926.31") or au_row.usd == _sale_usd(fx_table)
    assert any("promo" in flag for flag in report.flags)


def _sale_usd(fx_table):
    from region_hopper.fx import to_usd

    return to_usd(Decimal("9000"), "AUD", fx_table.rates)


def test_deposit_and_fx_differences_are_flagged(fx_table):
    report = _report(fx_table)
    assert any("deposits convert to different USD" in flag for flag in report.flags)
    # The captured Frankfurter rates are within 1% of open.er-api.com.
    assert not any("FX cross-check" in flag for flag in report.flags)


def test_fx_outage_keeps_the_local_price_and_blanks_usd(fx_table):
    us_html = parse_trip_page((FIXTURES / "us.html").read_text(encoding="utf-8"), TRIP_URL)
    report = build_report(
        source_url=TRIP_URL,
        product_name="Central Asia: Five Stans Express",
        product_code="KFSS",
        product_id=174262,
        duration_days=24,
        pages={"us": us_html, "au": _page("au", "aud")},
        quotes_by_locale={"us": _quotes("us"), "au": _quotes("au")},
        selected_dates=[DEPARTURE],
        fx=None,
        fx_error="open.er-api.com timed out",
        api_behavior="test",
        fetched_at="2026-12-08T20:00:00+00:00",
    )
    au = next(row for row in report.rows if row.region == "Australia")
    assert au.local_price == Decimal("10560")
    assert au.usd is None
    assert au.gap_usd is None
    assert any("not estimated" in note for note in au.notes)


def test_markdown_csv_and_json_carry_the_same_facts(fx_table):
    report = _report(fx_table)
    markdown = render_markdown(report)
    assert "| Region |" in markdown
    assert "Australia" in markdown
    assert "-23.0%" in markdown
    assert "A$10,560" in markdown
    assert "$6,953.47" in markdown
    csv_text = render_csv(report)
    assert "Australia" in csv_text
    assert "10560" in csv_text
    document = report_json(report)
    au = next(row for row in document["rows"] if row["region"] == "Australia")
    assert au["local_price"] == "10560"
    assert au["sale_price"] is None
    assert au["usd"] == "6953.47"
    assert au["gap_pct"] == "-23.0"
    assert document["verdicts"]
    failed = TripPage(url="https://example.invalid", locale="zz", error="hidden")
    blank = build_report(
        source_url=TRIP_URL,
        product_name="Trip",
        product_code="KFSS",
        product_id=1,
        duration_days=None,
        pages={"zz": failed},
        quotes_by_locale={},
        selected_dates=[DEPARTURE],
        fx=fx_table,
        fx_error=None,
        api_behavior="test",
        fetched_at="2026-12-08T20:00:00+00:00",
    )
    zz = report_json(blank)["rows"][0]
    assert zz["local_price"] is None
    assert zz["usd"] is None
