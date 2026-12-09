import json
from decimal import Decimal

from region_hopper.adapters.base import FetchResult
from region_hopper.adapters.intrepid import DEEP_LINK_NOTE, LOCALE_BY_CODE, LOCALES, quote_for
from region_hopper.compare import build_comparison
from region_hopper.fx import FxTable, parse_er_api
from region_hopper.nuxt import PageFacts
from region_hopper.report import render_csv, render_markdown

URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"
SLUG = "uzbekistan/central-asia-five-stans-express-174262"
DATE = "2027-05-17"
FILES = {
    "us": "departures_us.json",
    "au": "departures_au.json",
    "ca": "departures_ca.json",
    "uk": "departures_uk.json",
    "nz": "departures_nz.json",
    "eu": "departures_eu.json",
    "ch": "departures_ch.json",
    "za": "departures_za.json",
}
EXPECTED = {
    "us": Decimal("9030.00"),
    "au": Decimal("6953.47"),
    "nz": Decimal("7120.68"),
    "ch": Decimal("7138.49"),
    "eu": Decimal("7225.94"),
    "za": Decimal("7378.73"),
    "uk": Decimal("7465.21"),
    "ca": Decimal("7628.20"),
}


def fixture_comparison(fixtures):
    rates, updated = parse_er_api(json.loads((fixtures / "fx_erapi.json").read_text()))
    fx = FxTable(source="open.er-api.com (USD base)", updated=updated, rates=rates)
    quotes = []
    for code, filename in FILES.items():
        payload = json.loads((fixtures / filename).read_text())
        quotes.append(
            quote_for(
                spec=LOCALE_BY_CODE[code],
                slug=SLUG,
                departure=DATE,
                payload=payload,
                facts=PageFacts(),
                region_error=None,
                page_error=None,
            )
        )
    # Global (en) publishes the same USD list in this fixture pair.
    us_payload = json.loads((fixtures / "departures_us.json").read_text())
    quotes.append(
        quote_for(
            spec=LOCALE_BY_CODE["en"],
            slug=SLUG,
            departure=DATE,
            payload=us_payload,
            facts=PageFacts(),
            region_error=None,
            page_error=None,
        )
    )
    fetched = FetchResult(
        operator="intrepid",
        product_code="KFSS",
        product_id=174262,
        product_name="Central Asia: Five Stans Express",
        source_url=URL,
        source_locale="us",
        quotes=quotes,
        raw_departures={},
        raw_pages={},
        errors={},
        locales=LOCALES,
        deep_link_note=DEEP_LINK_NOTE,
    )
    comparison = build_comparison(fetched, fx)
    return comparison


def test_fixture_departure_converts_and_links(fixtures):
    comparison = fixture_comparison(fixtures)
    by_locale = {row.locales[0]: row for row in comparison.rows}
    assert "en" not in by_locale
    us = next(row for row in comparison.rows if "us" in row.locales)
    assert "en" in us.locales
    assert "https://www.intrepidtravel.com/en/" in us.notes
    for code, usd in EXPECTED.items():
        row = next(row for row in comparison.rows if code in row.locales)
        assert row.usd == usd
        assert row.url.startswith(f"https://www.intrepidtravel.com/{row.locales[0]}/")
        assert row.url.endswith("#dates-and-prices")
        assert "174262" in row.url
        assert row.local_price is not None
    au = next(row for row in comparison.rows if "au" in row.locales)
    assert au.gap_usd == Decimal("-2076.53")
    assert au.gap_pct == Decimal("-23.00")
    assert au.single_supplement == Decimal(1685)
    markdown = render_markdown(comparison)
    assert "https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices" in markdown
    assert "Cheapest for 2027-05-17: Australia at 6,953.47 USD" in markdown
    assert "23.00%" in markdown
    csv_text = render_csv(comparison)
    assert "https://www.intrepidtravel.com/za/" in csv_text
    assert "6953.47" in csv_text


def test_failed_region_stays_unavailable_and_is_not_priced():
    quote = quote_for(
        spec=LOCALE_BY_CODE["uk"],
        slug=SLUG,
        departure=DATE,
        payload=None,
        facts=PageFacts(),
        region_error="departures HTTP 500: upstream",
        page_error=None,
    )
    assert quote.status == "unavailable"
    assert quote.list_price is None
    assert quote.payable is None
    fetched = FetchResult(
        operator="intrepid",
        product_code="KFSS",
        product_id=174262,
        product_name=None,
        source_url=URL,
        source_locale="us",
        quotes=[quote],
        raw_departures={},
        raw_pages={},
        errors={"uk": "departures HTTP 500: upstream"},
        locales=LOCALES,
        deep_link_note=DEEP_LINK_NOTE,
    )
    fx = FxTable(source="test", updated="n/a", rates={"USD": Decimal(1), "GBP": Decimal("0.77")})
    comparison = build_comparison(fetched, fx)
    assert comparison.rows[0].usd is None
    assert comparison.rows[0].status == "unavailable"
    assert "HTTP 500" in comparison.rows[0].notes
    assert comparison.rows[0].url.startswith("https://www.intrepidtravel.com/uk/")


def test_two_unavailable_regions_are_not_merged_as_same_prices():
    quotes = [
        quote_for(
            spec=LOCALE_BY_CODE[code],
            slug=SLUG,
            departure=DATE,
            payload=None,
            facts=PageFacts(),
            region_error="departures HTTP 500: upstream",
            page_error=None,
        )
        for code in ("eu", "ie")
    ]
    fetched = FetchResult(
        operator="intrepid",
        product_code="KFSS",
        product_id=174262,
        product_name=None,
        source_url=URL,
        source_locale="us",
        quotes=quotes,
        raw_departures={},
        raw_pages={},
        errors={},
        locales=LOCALES,
        deep_link_note=DEEP_LINK_NOTE,
    )
    fx = FxTable(source="test", updated="n/a", rates={"USD": Decimal(1), "EUR": Decimal("0.92")})
    comparison = build_comparison(fetched, fx)
    assert sorted(row.locales for row in comparison.rows) == [["eu"], ["ie"]]
    assert all("Same published prices" not in row.notes for row in comparison.rows)


def test_intrepid_rows_still_say_the_link_does_not_preselect_the_date(fixtures):
    comparison = fixture_comparison(fixtures)
    priced = [row for row in comparison.rows if row.usd is not None]
    assert priced and all("does not preselect" in row.notes for row in priced)
