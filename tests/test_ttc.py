"""Contiki and Trafalgar adapter. Offline: pages are trimmed captures from 2026-12-08 under
tests/fixtures/ttc, or small synthetic pages built here. Nothing touches the network."""

import json
import subprocess
import sys
from decimal import Decimal

import httpx
import pytest

from region_hopper.adapters import adapter_for
from region_hopper.adapters import ttc
from region_hopper.adapters.base import AdapterError, DateQuery
from region_hopper.adapters.ttc import (
    CONTIKI,
    CONTIKI_ADAPTER,
    LOCALES,
    SITE_LOCALE,
    TRAFALGAR,
    TRAFALGAR_ADAPTER,
    join_rsc_chunks,
    parse_page,
    parse_trip_url,
    quote_for,
    select_upcoming,
)
from region_hopper.compare import build_comparison
from region_hopper.fx import FxTable
from region_hopper.http_client import PoliteClient

CONTIKI_URL = "https://www.contiki.com/en-us/tours/european-discovery"
TRAFALGAR_URL = "https://www.trafalgar.com/en-us/tours/best-of-italy"
DAY = "2027-04-18"

# Fixed rates (foreign currency per 1 USD) so the expected USD figures are hand-checkable.
RATES = {
    "USD": Decimal(1),
    "GBP": Decimal("0.75"),
    "CAD": Decimal("1.25"),
    "AUD": Decimal("1.5"),
    "NZD": Decimal("1.6"),
    "EUR": Decimal("0.9"),
    "ZAR": Decimal(17),
}
FX = FxTable(source="fixed test table", updated="2026-12-08", rates=RATES)

# Published payable amounts on 2027-04-18 (contiki.com european-discovery, MULTI_SHARE).
CONTIKI_APR_18 = {
    "us": ("USD", Decimal(2495)),
    "uk": ("GBP", Decimal(1875)),
    "ca": ("CAD", Decimal(3137)),
    "au": ("AUD", Decimal(3665)),
    "nz": ("NZD", Decimal(4155)),
    "eu": ("EUR", Decimal(2155)),
    "za": ("ZAR", Decimal(41015)),
    "sg": ("USD", Decimal(2495)),
}


def _fixture_html(fixtures, brand: str, code: str) -> str:
    return (fixtures / "ttc" / f"{brand}-{code}.html").read_text()


def _site(brand, fixtures, *, missing=(), redirect=None, seen=None):
    """A mock of the brand's site that serves the trimmed fixture for each locale's trip page."""
    by_site = {SITE_LOCALE[code]: code for code in SITE_LOCALE}

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        parts = request.url.path.strip("/").split("/")
        site = parts[0]
        assert request.url.host == f"www.{brand.domain}"
        assert parts[1] == "tours"
        code = by_site[site]
        if code in missing:
            return httpx.Response(404, text="not found")
        if redirect and code in redirect and parts[2] in ("european-discovery", "best-of-italy"):
            return httpx.Response(301, headers={"location": redirect[code]})
        return httpx.Response(200, text=_fixture_html(fixtures, brand.name, code))

    return PoliteClient(client=httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True), delay_seconds=0)


# --- URL parsing -------------------------------------------------------------------


@pytest.mark.parametrize(
    "brand, url, locale, site, slug",
    [
        (CONTIKI, CONTIKI_URL, "us", "en-us", "european-discovery"),
        (CONTIKI, "https://contiki.com/en-gb/tours/european-discovery/", "uk", "en-gb", "european-discovery"),
        (CONTIKI, "https://www.contiki.com/en-eu/tours/european-discovery?tab=dates#prices", "eu", "en-eu", "european-discovery"),
        (CONTIKI, "https://www.contiki.com/en-sg/tours/european-discovery", "sg", "en-sg", "european-discovery"),
        (TRAFALGAR, TRAFALGAR_URL, "us", "en-us", "best-of-italy"),
        (TRAFALGAR, "https://www.trafalgar.com/en-au/tours/best-of-italy", "au", "en-au", "best-of-italy"),
        (TRAFALGAR, "https://www.trafalgar.com/en-za/tours/best-of-italy", "za", "en-za", "best-of-italy"),
    ],
)
def test_parse_trip_url(brand, url, locale, site, slug):
    ref = parse_trip_url(url, brand)
    assert (ref.locale, ref.site_locale, ref.slug) == (locale, site, slug)


@pytest.mark.parametrize(
    "brand, url",
    [
        (CONTIKI, "https://www.trafalgar.com/en-us/tours/best-of-italy"),
        (TRAFALGAR, CONTIKI_URL),
        (CONTIKI, "https://www.contiki.com/en-ie/tours/european-discovery"),
        (CONTIKI, "https://www.contiki.com/en-us/tours/european-discovery/2656"),
        (CONTIKI, "https://www.contiki.com/en-us/destinations/europe"),
        (CONTIKI, "https://example.com/en-us/tours/european-discovery"),
    ],
)
def test_parse_trip_url_rejects(brand, url):
    with pytest.raises(AdapterError):
        parse_trip_url(url, brand)


def test_registry_routes_each_brand_and_keeps_intrepid():
    assert adapter_for(CONTIKI_URL) is CONTIKI_ADAPTER
    assert adapter_for(TRAFALGAR_URL) is TRAFALGAR_ADAPTER
    assert adapter_for("https://www.intrepidtravel.com/us/x/y-1").name == "intrepid"
    assert CONTIKI_ADAPTER.name == "contiki" and TRAFALGAR_ADAPTER.name == "trafalgar"
    assert not CONTIKI_ADAPTER.matches(TRAFALGAR_URL)


def test_locale_order_and_currencies():
    assert [spec.code for spec in LOCALES] == ["us", "uk", "ca", "au", "nz", "eu", "za", "sg"]
    assert {spec.code: spec.currency for spec in LOCALES} == {
        "us": "USD", "uk": "GBP", "ca": "CAD", "au": "AUD", "nz": "NZD", "eu": "EUR", "za": "ZAR", "sg": "USD",
    }


# --- RSC chunks --------------------------------------------------------------------


def test_join_rsc_chunks_decodes_escapes_and_joins_in_order():
    html = (
        '<script>self.__next_f.push([0])</script>'
        '<script>self.__next_f.push([1,"a:{\\"url\\":\\"https://x/CH/us/19/2656/20270418?rooms=1xMTS\\u0026adults=1\\",\\"note\\":\\"line\\\\nbreak\\"}\\n"])</script>'
        '<script>self.__next_f.push([2,"ignored"])</script>'
        '<script>self.__next_f.push([1,"b:null\\n"])</script>'
    )
    joined = join_rsc_chunks(html)
    assert joined == 'a:{"url":"https://x/CH/us/19/2656/20270418?rooms=1xMTS&adults=1","note":"line\\nbreak"}\nb:null\n'


def test_join_rsc_chunks_skips_a_chunk_that_does_not_decode():
    html = '<script>self.__next_f.push([1,"ok\\n"])</script><script>self.__next_f.push([1,"bad\\q"])</script>'
    assert join_rsc_chunks(html) == "ok\n"


def test_chunk_boundary_inside_a_value_still_parses():
    table = [_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)])]
    html = _page(table, split=37)
    assert html.count("self.__next_f.push([1,") > 5
    page = parse_page(html, CONTIKI)
    assert page.departures["2027-04-18"].list_price == Decimal(2495)


# --- departures and prices ---------------------------------------------------------


@pytest.mark.parametrize("code", list(CONTIKI_APR_18))
def test_contiki_fixture_prices_by_locale(fixtures, code):
    page = parse_page(_fixture_html(fixtures, "contiki", code), CONTIKI)
    currency, amount = CONTIKI_APR_18[code]
    assert page.error is None
    assert page.currency == currency
    assert page.product_name == "European Discovery"
    assert page.tour_id == 19
    assert page.total == 27
    found = page.departures[DAY]
    assert found.status == "ok"
    assert found.end_date == "2027-04-30"
    assert found.room_type == "MULTI_SHARE"
    assert found.option_id == 2656
    if code == "ca":
        assert (found.list_price, found.sale_price) == (Decimal(3485), amount)
    else:
        assert (found.list_price, found.sale_price) == (amount, None)


def test_ca_is_discounted_and_payable_is_the_sale_price(fixtures):
    page = parse_page(_fixture_html(fixtures, "contiki", "ca"), CONTIKI)
    quote = quote_for(
        brand=CONTIKI, spec=ttc.LOCALE_BY_CODE["ca"], slug="european-discovery", departure=DAY, page=page, region_error=None
    )
    assert quote.status == "ok"
    assert (quote.list_price, quote.sale_price, quote.payable) == (Decimal(3485), Decimal(3137), Decimal(3137))
    assert quote.currency == "CAD"
    assert quote.url == "https://www.contiki.com/en-ca/tours/european-discovery"


def test_other_variants_in_the_aggregations_are_not_read(fixtures):
    # 2027-04-11 exists only under departureAggregations (a different itinerary, option 2660).
    text = join_rsc_chunks(_fixture_html(fixtures, "contiki", "us"))
    assert "20270411" in text
    page = parse_page(_fixture_html(fixtures, "contiki", "us"), CONTIKI)
    assert "2027-04-11" not in page.departures
    assert sorted(page.departures) == ["2027-03-28", "2027-04-18", "2027-06-06", "2027-07-18", "2027-08-22"]


def test_trafalgar_reads_the_twin_room_sale_and_closed_departures(fixtures):
    page = parse_page(_fixture_html(fixtures, "trafalgar", "us"), TRAFALGAR)
    assert (page.product_name, page.currency, page.tour_id, page.total) == ("Best of Italy", "USD", 58, 220)
    assert sorted(page.departures) == ["2026-12-21", "2027-02-14", "2027-03-14", "2027-03-26"]
    sale = page.departures["2026-12-21"]
    assert (sale.list_price, sale.sale_price, sale.room_type, sale.option_id) == (
        Decimal(4995), Decimal(4396), "TWIN", 79
    )
    closed = page.departures["2027-02-14"]
    assert closed.status == "unavailable"
    assert closed.list_price is None and closed.sale_price is None
    assert "closed" in closed.reason
    assert page.departures["2027-03-14"].list_price == Decimal(4595)


def test_trafalgar_au_is_aud(fixtures):
    page = parse_page(_fixture_html(fixtures, "trafalgar", "au"), TRAFALGAR)
    assert page.currency == "AUD"
    assert page.departures["2027-03-14"].list_price == Decimal(6925)


def test_duplicate_options_take_the_lowest_open_payable():
    table = [
        _dep("2027-04-18", [_block("MULTI_SHARE", 2795, option=2656), _block("MULTI_SHARE", 2700, option=2657)]),
        # The same date listed again, and a closed copy that must not win on price.
        _dep("2027-06-06", [_block("MULTI_SHARE", 2900, option=2656)]),
        _dep("2027-06-06", [_block("MULTI_SHARE", 2850, option=2657)]),
        _dep("2027-07-18", [_block("MULTI_SHARE", 2000, option=2656)], status="Closed"),
        _dep("2027-07-18", [_block("MULTI_SHARE", 2800, option=2657)]),
    ]
    page = parse_page(_page(table), CONTIKI)
    assert (page.departures["2027-04-18"].list_price, page.departures["2027-04-18"].option_id) == (Decimal(2700), 2657)
    assert (page.departures["2027-06-06"].list_price, page.departures["2027-06-06"].option_id) == (Decimal(2850), 2657)
    july = page.departures["2027-07-18"]
    assert (july.status, july.list_price, july.option_id) == ("ok", Decimal(2800), 2657)


def test_only_the_base_room_is_compared():
    table = [_dep("2027-04-18", [_block("SINGLE", 3500, option=2658), _block("TWIN", 2600, option=2658)])]
    page = parse_page(_page(table), CONTIKI)
    found = page.departures["2027-04-18"]
    assert found.status == "unavailable"
    assert found.list_price is None
    assert "multi-share room" in found.reason


def test_unreadable_amounts_are_never_guessed():
    table = [
        _dep("2027-04-18", [_block("MULTI_SHARE", "N/A", option=2656)]),
        _dep("2027-04-25", [_block("MULTI_SHARE", 0, option=2656)]),
        _dep("2027-05-02", [_block("MULTI_SHARE", 2495, option=2656, old="TBC", discounted=True)]),
        _dep("2027-05-09", [_block("MULTI_SHARE", 2495, option=2656, old="$$2,000", discounted=True)]),
    ]
    page = parse_page(_page(table), CONTIKI)
    assert page.departures["2027-04-18"].status == "unavailable"
    assert page.departures["2027-04-25"].status == "unavailable"
    # No readable list price: the payable amount is the list price, with no invented sale.
    assert (page.departures["2027-05-02"].list_price, page.departures["2027-05-02"].sale_price) == (Decimal(2495), None)
    # A "was" price below the payable amount is not a sale.
    assert (page.departures["2027-05-09"].list_price, page.departures["2027-05-09"].sale_price) == (Decimal(2495), None)


def test_date_comes_from_the_booking_url_and_falls_back_to_start_date():
    no_url = _block("MULTI_SHARE", 2495, option=2656)
    no_url["priceBreakdown"]["bookCTAUrl"] = None
    table = [
        _dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)], book_by_phone=None, start_date="1999-01-01"),
        _dep("2027-04-25", [no_url]),
    ]
    page = parse_page(_page(table), CONTIKI)
    assert page.departures["2027-04-18"].tour_id == 19
    assert "1999-01-01" not in page.departures
    assert page.departures["2027-04-25"].status == "ok"
    assert page.departures["2027-04-25"].tour_id is None


def test_a_booking_url_from_the_other_brand_is_not_read_as_this_brands():
    table = [_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656, prefix="TT")])]
    page = parse_page(_page(table), CONTIKI)
    assert page.tour_id is None  # no CTA matched, so the id is unknown rather than guessed


def test_page_without_a_departures_table_is_an_error_not_a_price():
    page = parse_page("<html><script>self.__next_f.push([1,\"nothing\\n\"])</script></html>", CONTIKI)
    assert page.departures is None
    assert "no departures table" in page.error


# --- fetch -------------------------------------------------------------------------


def test_fetch_requests_only_the_eight_trip_pages(fixtures):
    seen: list[httpx.Request] = []
    client = _site(CONTIKI, fixtures, seen=seen)
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    assert [request.url.path for request in seen] == [
        "/en-us/tours/european-discovery",
        "/en-gb/tours/european-discovery",
        "/en-ca/tours/european-discovery",
        "/en-au/tours/european-discovery",
        "/en-nz/tours/european-discovery",
        "/en-eu/tours/european-discovery",
        "/en-za/tours/european-discovery",
        "/en-sg/tours/european-discovery",
    ]
    for request in seen:
        assert request.method == "GET"
        assert request.url.query == b""
        assert request.url.host == "www.contiki.com"
        assert "cookie" not in request.headers
        assert not any(name.lower().startswith("x-forwarded") or name.lower() == "cf-ipcountry" for name in request.headers)
    assert (result.operator, result.product_code, result.product_id, result.product_name) == (
        "contiki", "european-discovery", 19, "European Discovery"
    )
    assert result.source_locale == "us"
    assert result.locales == LOCALES
    assert "does not preselect the departure" in result.deep_link_note
    assert {quote.locale: quote.payable for quote in result.quotes} == {
        code: amount for code, (_cur, amount) in {**CONTIKI_APR_18, "ca": ("CAD", Decimal(3137))}.items()
    }
    assert set(result.raw_departures) == set(SITE_LOCALE)
    assert result.raw_departures["ca"]["departures"][DAY]["sale_price"] == "3137"
    json.dumps(result.raw_departures)
    json.dumps(result.raw_pages)


def test_fetch_starts_from_the_source_locale_given(fixtures):
    seen: list[httpx.Request] = []
    client = _site(CONTIKI, fixtures, seen=seen)
    result = CONTIKI_ADAPTER.fetch("https://www.contiki.com/en-au/tours/european-discovery", DateQuery(dates=[DAY]), client)
    assert seen[0].url.path.startswith("/en-au/")
    assert result.source_locale == "au"


def test_locale_that_404s_is_unavailable_with_a_reason(fixtures):
    client = _site(CONTIKI, fixtures, missing={"za"})
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    za = next(quote for quote in result.quotes if quote.locale == "za")
    assert za.status == "unavailable"
    assert za.list_price is None and za.payable is None
    assert "HTTP 404" in za.reason
    assert "za" in result.errors
    assert "za" not in result.raw_departures
    assert next(quote for quote in result.quotes if quote.locale == "uk").status == "ok"


def test_redirect_to_another_region_is_not_read(fixtures):
    client = _site(
        CONTIKI, fixtures, redirect={"nz": "https://www.contiki.com/en-us/tours/european-discovery"}
    )
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    nz = next(quote for quote in result.quotes if quote.locale == "nz")
    assert nz.status == "unavailable"
    assert "redirected" in nz.reason


def test_departure_missing_from_a_page_says_how_much_the_page_lists(fixtures):
    client = _site(CONTIKI, fixtures)
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=["2027-05-30"]), client)
    for quote in result.quotes:
        assert quote.status == "unavailable"
        assert quote.reason == "departure 2027-05-30 is not among the 5 of 27 departures this region's page lists"


def test_trafalgar_closed_departure_is_unavailable_in_every_region(fixtures):
    client = _site(TRAFALGAR, fixtures)
    result = TRAFALGAR_ADAPTER.fetch(TRAFALGAR_URL, DateQuery(dates=["2027-02-14"]), client)
    assert len(result.quotes) == 8
    for quote in result.quotes:
        assert quote.status == "unavailable"
        assert quote.list_price is None
        assert "closed" in quote.reason


def test_product_mismatch_between_locales_is_unavailable(fixtures):
    seen = []
    base = _site(CONTIKI, fixtures, seen=seen)
    original = base.client._transport.handle_request

    def handler(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.url.path.startswith("/en-nz/"):
            response = httpx.Response(200, text=response.read().decode().replace("/CH/nz/19/", "/CH/nz/20/"))
        return response

    client = PoliteClient(client=httpx.Client(transport=httpx.MockTransport(handler)), delay_seconds=0)
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    nz = next(quote for quote in result.quotes if quote.locale == "nz")
    assert nz.status == "unavailable"
    assert "product id 20" in nz.reason


def test_unreadable_source_page_stops_before_any_price(fixtures):
    client = _site(CONTIKI, fixtures, missing={"us"})
    with pytest.raises(AdapterError, match="HTTP 404"):
        CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)


# --- DateQuery ---------------------------------------------------------------------


def test_select_upcoming_applies_window_limit_and_skips_closed(fixtures):
    page = parse_page(_fixture_html(fixtures, "trafalgar", "us"), TRAFALGAR)
    assert select_upcoming(page.departures, start="2026-12-01", end=None, limit=5) == [
        "2026-12-21", "2027-03-14", "2027-03-26"
    ]
    assert select_upcoming(page.departures, start="2026-12-22", end=None, limit=1) == ["2027-03-14"]
    assert select_upcoming(page.departures, start="2027-01-01", end="2027-03-14", limit=5) == ["2027-03-14"]
    assert select_upcoming(page.departures, start="2027-04-01", end=None, limit=5) == []


def test_fetch_without_dates_takes_the_next_priced_departures_in_the_window(fixtures):
    client = _site(CONTIKI, fixtures)
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(start="2027-04-01", end="2027-07-31", limit=2), client)
    assert sorted({quote.start_date for quote in result.quotes}) == ["2027-04-18", "2027-06-06"]
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(start="2027-04-01", end="2027-07-31", limit=9), client)
    assert sorted({quote.start_date for quote in result.quotes}) == ["2027-04-18", "2027-06-06", "2027-07-18"]


def test_fetch_default_window_starts_today(fixtures, monkeypatch):
    monkeypatch.setattr(ttc, "_today", lambda: "2027-06-07")
    client = _site(CONTIKI, fixtures)
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(limit=1), client)
    assert {quote.start_date for quote in result.quotes} == {"2027-07-18"}


def test_fetch_explicit_dates_are_sorted_and_each_gets_every_region(fixtures):
    client = _site(CONTIKI, fixtures)
    query = DateQuery(dates=["2027-06-06", DAY])
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, query, client)
    assert query.dates == [DAY, "2027-06-06"]
    assert len(result.quotes) == 16


def test_fetch_with_no_priced_departure_in_the_window_stops(fixtures):
    client = _site(CONTIKI, fixtures)
    with pytest.raises(AdapterError, match=r"no priced departure.*5 of 27 departures"):
        CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(start="2028-01-01"), client)


def test_preview_lists_the_source_sites_departures(fixtures, monkeypatch):
    monkeypatch.setattr(ttc, "_today", lambda: "2027-06-01")
    client = _site(CONTIKI, fixtures)
    preview = CONTIKI_ADAPTER.preview(CONTIKI_URL, client)
    # The trimmed fixture lists 5 of the 27 departures the real page had.
    assert (preview.product_name, preview.product_code, preview.product_id) == (
        "European Discovery (this region's page lists 5 of 27 departures)", "european-discovery", 19
    )
    assert (preview.locale, preview.locale_name, preview.currency) == ("us", "United States", "USD")
    assert [(item.start_date, item.end_date, item.list_price) for item in preview.departures] == [
        ("2027-06-06", "2027-06-18", Decimal(2795)),
        ("2027-07-18", "2027-07-30", Decimal(2795)),
        ("2027-08-22", "2027-09-03", Decimal(2395)),
    ]
    assert all(item.currency == "USD" and item.status == "ok" for item in preview.departures)


def test_preview_keeps_the_sale_and_the_closed_status(fixtures, monkeypatch):
    monkeypatch.setattr(ttc, "_today", lambda: "2026-12-01")
    client = _site(TRAFALGAR, fixtures)
    preview = TRAFALGAR_ADAPTER.preview(TRAFALGAR_URL, client)
    by_day = {item.start_date: item for item in preview.departures}
    assert (by_day["2026-12-21"].list_price, by_day["2026-12-21"].sale_price) == (Decimal(4995), Decimal(4396))
    assert by_day["2027-02-14"].status == "unavailable" and by_day["2027-02-14"].list_price is None


# --- comparison --------------------------------------------------------------------


def test_contiki_comparison_ranks_regions_in_usd_and_collapses_singapore(fixtures):
    client = _site(CONTIKI, fixtures)
    fetched = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    comparison = build_comparison(fetched, FX)
    usd = {row.locales[0]: row.usd for row in comparison.rows}
    assert usd == {
        "eu": Decimal("2394.44"),
        "za": Decimal("2412.65"),
        "au": Decimal("2443.33"),
        "us": Decimal("2495.00"),
        "uk": Decimal("2500.00"),
        "ca": Decimal("2509.60"),
        "nz": Decimal("2596.88"),
    }
    us = next(row for row in comparison.rows if "us" in row.locales)
    assert us.locales == ["us", "sg"]  # same USD price, observed on both pages
    assert "Singapore" in us.notes
    ca = next(row for row in comparison.rows if row.locales == ["ca"])
    assert (ca.local_price, ca.sale_price) == (Decimal(3485), Decimal(3137))
    assert "sale 3,137 CAD" in ca.promo
    assert comparison.rows[0].locales == ["eu"]
    assert comparison.verdicts == [
        "Cheapest for 2027-04-18: Europe at 2,394.44 USD, saving 100.56 USD (4.03%) "
        "versus the US price of 2,495 USD. https://www.contiki.com/en-eu/tours/european-discovery"
    ]
    assert comparison.operator == "contiki"


def test_trafalgar_comparison_and_an_unavailable_region_is_not_ranked(fixtures):
    client = _site(TRAFALGAR, fixtures, missing={"nz"})
    fetched = TRAFALGAR_ADAPTER.fetch(TRAFALGAR_URL, DateQuery(dates=["2027-03-14"]), client)
    comparison = build_comparison(fetched, FX)
    usd = {row.locales[0]: row.usd for row in comparison.rows}
    assert usd == {
        "eu": Decimal("4277.78"),
        "uk": Decimal("4433.33"),
        "us": Decimal("4595.00"),
        "au": Decimal("4616.67"),
        "za": Decimal("4700.00"),
        "ca": Decimal("4920.00"),
        "nz": None,
    }
    nz = next(row for row in comparison.rows if row.locales == ["nz"])
    assert nz.status == "unavailable" and nz.local_price is None
    assert comparison.rows[-1] is nz
    assert comparison.verdicts[0].startswith("Cheapest for 2027-03-14: Europe at 4,277.78 USD")
    assert comparison.operator == "trafalgar"


# --- review fixes ------------------------------------------------------------------


def test_unterminated_chunk_does_not_hang_the_chunk_regex():
    # Run in a child process: a runaway regex holds the GIL, so a thread could not time it out.
    code = (
        "import time\n"
        "from region_hopper.adapters.ttc import join_rsc_chunks\n"
        "html = 'self.__next_f.push([1,\"' + 'a' * 40 + '\\\\'\n"
        "start = time.monotonic()\n"
        "result = join_rsc_chunks(html)\n"
        "print(repr(result), time.monotonic() - start)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr
    result, elapsed = done.stdout.rsplit(" ", 1)
    assert result == "''"
    assert float(elapsed) < 1


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$$3,485", Decimal(3485)),
        ("$3,485.50", Decimal("3485.50")),
        ("R 87 100,00", Decimal("87100.00")),
        ("R87 100", Decimal(87100)),
        ("€1.234,56", Decimal("1234.56")),
        ("1.234.567", Decimal(1234567)),
        ("£1,234,567", Decimal(1234567)),
        ("12,50", Decimal("12.50")),
        ("2495", Decimal(2495)),
        ("€3.485", None),  # one dot and three digits: thousands or decimals, so no price
        ("3,48,5", None),
        ("1,23,456", None),
        ("from $3,485 to $4,000", None),
        ("TBC", None),
        ("", None),
        (None, None),
    ],
)
def test_display_amount_reads_only_unambiguous_text(text, expected):
    assert ttc._display_amount(text) == expected


def test_display_amount_uses_the_pages_own_format_to_settle_a_separator():
    # The payable amount's display text says how this page writes numbers.
    assert ttc._display_amount("3.485", price="3.137", payable=Decimal(3137)) == Decimal(3485)
    assert ttc._display_amount("3,485", price="3.137", payable=Decimal(3137)) is None
    assert ttc._display_amount("3,485", price="$3,137", payable=Decimal(3137)) == Decimal(3485)


def test_comma_decimal_list_price_is_not_read_as_a_hundredfold_amount():
    block = _block("MULTI_SHARE", 80000, option=2656, old="R 87 100,00", discounted=True, price="R 80 000,00")
    page = parse_page(_page([_dep("2027-04-18", [block])]), CONTIKI)
    found = page.departures["2027-04-18"]
    assert (found.list_price, found.sale_price) == (Decimal("87100.00"), Decimal(80000))


def test_dot_thousands_list_price_without_a_page_format_is_dropped_not_guessed():
    block = _block("MULTI_SHARE", 2000, option=2656, old="€3.485", discounted=True)
    found = parse_page(_page([_dep("2027-04-18", [block])]), CONTIKI).departures["2027-04-18"]
    assert (found.list_price, found.sale_price) == (Decimal(2000), None)


@pytest.mark.parametrize("status", ["Closed", "CLOSED", "Sold Out", "SOLD_OUT", "Full", "Cancelled", "Waitlist", "Unavailable"])
def test_closed_statuses_are_matched_as_whole_words(status):
    page = parse_page(_page([_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)], status=status)]), CONTIKI)
    found = page.departures["2027-04-18"]
    assert found.status == "unavailable" and found.list_price is None


@pytest.mark.parametrize("status", ["Fully Guaranteed", "Available", "Limited Availability", "Soldier Special"])
def test_open_statuses_that_contain_a_closed_word_are_still_open(status):
    page = parse_page(_page([_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)], status=status)]), CONTIKI)
    assert page.departures["2027-04-18"].status == "ok"


def test_blocks_from_another_tour_id_are_not_mixed_into_the_price():
    table = [
        _dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)]),
        _dep("2027-06-06", [_block("MULTI_SHARE", 2795, option=2656), _block("MULTI_SHARE", 1999, option=3001, tour=20)]),
        _dep("2027-07-18", [_block("MULTI_SHARE", 1500, option=3001, tour=20)]),
    ]
    page = parse_page(_page(table), CONTIKI)
    assert page.tour_id == 19
    assert page.departures["2027-04-18"].list_price == Decimal(2495)
    mixed = page.departures["2027-06-06"]
    assert mixed.status == "unavailable" and mixed.list_price is None
    assert "more than one tour id" in mixed.reason and "19" in mixed.reason and "20" in mixed.reason
    other = page.departures["2027-07-18"]
    assert other.status == "unavailable" and other.list_price is None
    assert "tour id 20" in other.reason and "19" in other.reason


def test_missing_currency_makes_the_locale_unavailable_without_a_fallback():
    page = parse_page(_page([_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)])], currency=None), CONTIKI)
    assert page.currency is None
    quote = quote_for(
        brand=CONTIKI, spec=ttc.LOCALE_BY_CODE["uk"], slug="x", departure="2027-04-18", page=page, region_error=None
    )
    assert quote.status == "unavailable"
    assert quote.reason == "currency not published"
    assert quote.list_price is None and quote.payable is None
    assert quote.currency != "GBP"


def test_offers_given_as_a_list_still_publish_the_currency():
    offers = [{"@type": "Offer", "priceCurrency": "gbp", "price": "1.00"}, {"@type": "Offer", "priceCurrency": "GBP"}]
    page = parse_page(_page([_dep("2027-04-18", [_block("MULTI_SHARE", 1875, option=2656)])], offers=offers), CONTIKI)
    assert page.currency == "GBP"
    mixed = [{"priceCurrency": "GBP"}, {"priceCurrency": "EUR"}]
    page = parse_page(_page([_dep("2027-04-18", [_block("MULTI_SHARE", 1875, option=2656)])], offers=mixed), CONTIKI)
    assert page.currency is None


def test_preview_without_a_currency_stops(monkeypatch):
    monkeypatch.setattr(ttc, "_today", lambda: "2027-01-01")
    html = _page([_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)])], currency=None)
    client = PoliteClient(
        client=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=html))),
        delay_seconds=0,
    )
    with pytest.raises(AdapterError, match="currency not published"):
        CONTIKI_ADAPTER.preview(CONTIKI_URL, client)


def test_upcoming_scan_error_and_preview_say_how_many_departures_exist(fixtures, monkeypatch):
    client = _site(TRAFALGAR, fixtures)
    with pytest.raises(AdapterError, match=r"4 of 220 departures"):
        TRAFALGAR_ADAPTER.fetch(TRAFALGAR_URL, DateQuery(start="2028-01-01"), client)
    monkeypatch.setattr(ttc, "_today", lambda: "2026-12-01")
    preview = TRAFALGAR_ADAPTER.preview(TRAFALGAR_URL, client)
    assert preview.product_name == "Best of Italy (this region's page lists 4 of 220 departures)"


def test_a_complete_page_keeps_the_plain_product_name(monkeypatch):
    monkeypatch.setattr(ttc, "_today", lambda: "2027-01-01")
    html = _page([_dep("2027-04-18", [_block("MULTI_SHARE", 2495, option=2656)])])
    client = PoliteClient(
        client=httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=html))),
        delay_seconds=0,
    )
    assert CONTIKI_ADAPTER.preview(CONTIKI_URL, client).product_name == "Synthetic Trip"


@pytest.mark.parametrize("limit", [0, -1])
def test_select_upcoming_with_no_room_returns_no_dates(fixtures, limit):
    page = parse_page(_fixture_html(fixtures, "trafalgar", "us"), TRAFALGAR)
    assert select_upcoming(page.departures, start=None, end=None, limit=limit) == []


def test_redirect_to_another_trip_is_not_read(fixtures):
    client = _site(CONTIKI, fixtures, redirect={"nz": "https://www.contiki.com/en-nz/tours/other-trip"})
    result = CONTIKI_ADAPTER.fetch(CONTIKI_URL, DateQuery(dates=[DAY]), client)
    nz = next(quote for quote in result.quotes if quote.locale == "nz")
    assert nz.status == "unavailable" and nz.list_price is None
    assert "redirected to https://www.contiki.com/en-nz/tours/other-trip" in nz.reason
    assert "european-discovery" in nz.reason


# --- synthetic pages ---------------------------------------------------------------


def _block(room, amount, *, option, prefix="CH", old=None, discounted=False, day="20270418", tour=19, price="$$garbled"):
    return {
        "roomType": room,
        "priceBreakdown": {
            "bookCTAUrl": f"https://bookings.example.test:443/{prefix}/us/{tour}/{option}/{day}?rooms=1xMTS&adults=1",
            "discounted": discounted,
            "discounts": [],
        },
        "price": price,
        "priceNumeric": amount,
        "priceOld": old,
        "_day": day,
    }


def _dep(day, blocks, *, status="Available", book_by_phone=0, start_date=None):
    stamp = day.replace("-", "")
    for block in blocks:
        marker = block.pop("_day")
        url = block["priceBreakdown"]["bookCTAUrl"]
        if url is not None:
            block["priceBreakdown"]["bookCTAUrl"] = url.replace(marker, stamp)
    return {
        "bookByPhone": book_by_phone,
        "availability": status.upper(),
        "status": status,
        "title": "Synthetic Trip",
        "startDate": start_date or day,
        "endDate": day,
        "pricing": blocks,
    }


def _page(table, *, split=400, currency="USD", offers="default"):
    for item in table:
        if item["bookByPhone"] == 0:
            item["bookByPhone"] = {"departureDate": item["startDate"], "optionId": "2656", "tourId": "19"}
    payload = {"totalDepartures": len(table), "departures": table, "departureAggregations": []}
    text = "7f:" + json.dumps(["$", "$L1", None, payload], separators=(",", ":")) + "\n"
    chunks = [text[i : i + split] for i in range(0, len(text), split)]
    scripts = "".join(
        "<script>self.__next_f.push([1,"
        + json.dumps(chunk).replace("&", "\\u0026").replace("<", "\\u003c")
        + "])</script>"
        for chunk in chunks
    )
    if offers == "default":
        offers = {"priceCurrency": currency, "price": "1.00"} if currency else {"price": "1.00"}
    ld = json.dumps({"@type": "Product", "name": "Synthetic Trip", "offers": offers})
    return (
        '<html><head><script id="tour-product-schema" type="application/ld+json">'
        + ld
        + "</script></head><body>"
        + scripts
        + "</body></html>"
    )
