"""Royal Caribbean adapter. Offline: every request goes to an httpx MockTransport."""

import copy
import json
from decimal import Decimal

import httpx
import pytest

from region_hopper.adapters import adapter_for
from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.rcl import (
    DEEP_LINK_NOTE,
    LOCALES,
    MARKET_BY_CODE,
    MARKETS,
    RclAdapter,
    RclError,
    Sailing,
    Price,
    build_filters,
    choose_class,
    find_group,
    market_headers,
    parse_groups,
    parse_url,
    quote_for,
    request_body,
    select_upcoming,
)
from region_hopper.compare import build_comparison
from region_hopper.fx import FxTable
from region_hopper.http_client import PoliteClient

SLUG = "4-night-catalina-ensenada-cruise-from-san-diego-on-serenade-SR04X058"
QS = "?sailDate=2027-02-07&packageCode=SR04X058"
US_URL = f"https://www.royalcaribbean.com/itinerary/{SLUG}{QS}"
AU_URL = f"https://www.royalcaribbean.com/aus/en/itinerary/{SLUG}{QS}"
UK_URL = f"https://www.royalcaribbean.com/gbr/en/itinerary/{SLUG}{QS}"
SG_URL = f"https://www.royalcaribbean.com/sgp/en/itinerary/{SLUG}{QS}"
DAY = "2027-02-07"
COUNTRY_TO_LOCALE = {"USA": "us", "GBR": "uk", "AUS": "au", "SGP": "sg"}
FORBIDDEN_HEADERS = {
    "x-forwarded-for",
    "x-forwarded-host",
    "x-real-ip",
    "forwarded",
    "true-client-ip",
    "cf-connecting-ip",
    "client-ip",
    "cookie",
    "authorization",
}


def load(fixtures, locale):
    return json.loads((fixtures / "rcl" / f"{locale}.json").read_text())


def make_client(handler):
    return PoliteClient(client=httpx.Client(transport=httpx.MockTransport(handler)), delay_seconds=0)


def fixture_handler(fixtures, seen=None, overrides=None):
    """Answer each market's POST with its fixture. ``overrides`` maps locale -> payload or Response."""
    overrides = overrides or {}

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        locale = COUNTRY_TO_LOCALE[request.url.params["country"]]
        override = overrides.get(locale)
        if isinstance(override, httpx.Response):
            return override
        return httpx.Response(200, json=override if override is not None else load(fixtures, locale))

    return handler


def fx_table():
    return FxTable(
        source="fixture rates",
        updated="2026-12-08",
        rates={
            "USD": Decimal(1),
            "GBP": Decimal("0.8"),
            "AUD": Decimal("1.5"),
            "SGD": Decimal("1.3"),
        },
    )


def fetch(fixtures, url=US_URL, query=None, **kwargs):
    seen: list[httpx.Request] = []
    client = make_client(fixture_handler(fixtures, seen, **kwargs))
    result = RclAdapter().fetch(url, query or DateQuery(dates=[DAY]), client)
    return result, seen


def by_locale(result, day=DAY):
    return {quote.locale: quote for quote in result.quotes if quote.start_date == day}


# --- URL parsing -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "market"),
    [(US_URL, "us"), (AU_URL, "au"), (UK_URL, "uk"), (SG_URL, "sg")],
)
def test_parse_url_all_market_forms(url, market):
    ref = parse_url(url)
    assert ref.market == market
    assert ref.code == "SR04X058"
    assert ref.ship == "SR"
    assert ref.nights == 4
    assert ref.sail_date == DAY
    assert ref.slug == SLUG
    assert ref.product_id == 2063299276
    assert RclAdapter().matches(url)


def test_package_code_falls_back_to_the_slug_and_nights_to_the_code():
    ref = parse_url("https://www.royalcaribbean.com/itinerary/catalina-cruise-SR04X058")
    assert ref.code == "SR04X058"
    assert ref.nights == 4
    assert ref.sail_date is None


def test_url_that_is_not_an_itinerary_is_rejected():
    assert not RclAdapter().matches("https://www.royalcaribbean.com/cruises")
    assert not RclAdapter().matches("https://www.intrepidtravel.com/us/x-1")
    with pytest.raises(RclError):
        parse_url("https://www.royalcaribbean.com/cruises")


def test_market_outside_the_english_list_is_rejected():
    with pytest.raises(RclError, match="not one of the English-language sites"):
        parse_url(f"https://www.royalcaribbean.com/deu/de/itinerary/{SLUG}{QS}")


def test_bad_sail_date_and_missing_code_are_rejected():
    with pytest.raises(RclError, match="sailDate"):
        parse_url(f"https://www.royalcaribbean.com/itinerary/{SLUG}?sailDate=07-02-2027&packageCode=SR04X058")
    with pytest.raises(RclError, match="package code"):
        parse_url("https://www.royalcaribbean.com/itinerary/some-cruise")


def test_registry_routes_royal_caribbean_urls():
    assert adapter_for(AU_URL).name == "royal-caribbean"
    assert adapter_for("https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262").name == "intrepid"


# --- market selection --------------------------------------------------------------------------


def test_locales_use_the_shared_short_codes_and_us_is_first():
    assert [spec.code for spec in LOCALES] == ["us", "uk", "au", "sg"]
    assert LOCALES[0].currency == "USD"
    assert MARKET_BY_CODE["us"].country == "USA"


def test_market_headers_come_from_the_market_config_only():
    headers = market_headers(MARKET_BY_CODE["au"])
    assert headers == {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Apollographql-Client-Name": "rcg-cruise-search-client",
        "Brand": "R",
        "Country": "AUS",
        "Currency": "AUD",
        "Language": "en",
        "Office": "AUS",
    }
    assert market_headers(MARKET_BY_CODE["uk"])["Office"] == "LON"
    assert market_headers(MARKET_BY_CODE["us"])["Office"] == "MIA"


def test_filters_use_the_sites_serialiser():
    assert build_filters(parse_url(US_URL)) == "nights:4~4|ship:SR"
    body = request_body("nights:4~4|ship:SR")
    assert body["operationName"] == "CruisesSearchResults"
    assert body["variables"]["filters"] == "nights:4~4|ship:SR"
    assert "stateroomClassPricing" in body["query"]
    # The gated discount fields are not requested.
    assert "originalAmount" not in body["query"]


def test_each_market_is_requested_with_its_own_query_string_and_no_location_signals(fixtures):
    result, seen = fetch(fixtures, SG_URL)
    assert [request.method for request in seen] == ["POST"] * 4
    asked = {(r.url.params["country"], r.url.params["currency"]) for r in seen}
    assert asked == {("USA", "USD"), ("GBR", "GBP"), ("AUS", "AUD"), ("SGP", "SGD")}
    for request in seen:
        assert request.url.host == "www.royalcaribbean.com"
        assert request.url.path == "/cruises/graph"
        sent = {key.lower() for key in request.headers}
        assert not (sent & FORBIDDEN_HEADERS)
        market = MARKET_BY_CODE[COUNTRY_TO_LOCALE[request.url.params["country"]]]
        for key, value in market_headers(market).items():
            assert request.headers[key] == value
        assert json.loads(request.content)["variables"]["filters"] == "nights:4~4|ship:SR"
    assert result.source_locale == "sg"


def test_server_cookies_do_not_carry_to_the_next_market(fixtures):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        locale = COUNTRY_TO_LOCALE[request.url.params["country"]]
        return httpx.Response(200, json=load(fixtures, locale), headers={"Set-Cookie": "bot-mgmt=abc; Path=/"})

    client = make_client(handler)
    RclAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)
    assert len(seen) == 4
    assert all("cookie" not in request.headers for request in seen)
    assert len(client.client.cookies) == 0


# --- response parsing ----------------------------------------------------------------------------


def test_parse_groups_reads_sailings_classes_and_taxes(fixtures):
    groups = parse_groups(load(fixtures, "us"))
    assert len(groups) == 1
    group = groups[0]
    assert group.code == "SR04X058"
    assert group.name == "Catalina & Ensenada Cruise"
    assert group.ship_name == "Serenade of the Seas"
    assert group.nights == 4
    assert [s.sail_date for s in group.sailings] == [DAY, "2027-02-14", "2027-03-07"]
    first = group.sailings[0]
    assert first.id == "SR04X059_2027-02-07"
    assert first.code == "SR04X059"
    assert first.end_date == "2027-02-11"
    assert first.taxes == Decimal("175.76")
    assert first.taxes_included is True
    assert first.prices["INTERIOR"] == Price(Decimal("198.76"), "USD")
    assert set(first.prices) == {"INTERIOR", "OUTSIDE", "BALCONY", "DELUXE"}


def test_group_owns_its_master_code_and_its_sailing_codes(fixtures):
    payload = load(fixtures, "us")
    assert find_group(payload, "SR04X058") is not None
    # A date-specific link carries the sailing's own code.
    assert find_group(payload, "SR04X059") is not None
    assert find_group(payload, "SR04X060") is not None
    assert find_group(payload, "SR99X999") is None


def test_garbage_payload_parses_to_nothing():
    assert parse_groups(None) == []
    assert parse_groups({"data": None}) == []
    assert find_group({"errors": [{"message": "boom"}]}, "SR04X058") is None


# --- same sailing, same class -----------------------------------------------------------------


def test_same_sailing_and_same_class_are_compared_everywhere(fixtures):
    result, _ = fetch(fixtures)
    quotes = by_locale(result)
    assert set(quotes) == {"us", "uk", "au", "sg"}
    assert all(quote.status == "ok" for quote in quotes.values())
    assert quotes["us"].list_price == Decimal("198.76")
    assert quotes["uk"].list_price == Decimal("266.5")
    assert quotes["au"].list_price == Decimal("660.85")
    assert {quote.currency for quote in quotes.values()} == {"USD", "GBP", "AUD", "SGD"}
    assert all(quote.inclusions_fingerprint.startswith("INTERIOR|") for quote in quotes.values())
    assert all("INTERIOR stateroom" in quote.inclusions_summary for quote in quotes.values())
    assert "INTERIOR stateroom" in result.product_name
    assert "per person, double occupancy" in result.product_name
    assert result.deep_link_note == DEEP_LINK_NOTE


def test_quote_shape_dates_and_urls(fixtures):
    result, _ = fetch(fixtures)
    quotes = by_locale(result)
    assert result.operator == "royal-caribbean"
    assert result.product_code == "SR04X058"
    assert result.product_id == 2063299276
    assert result.locales == LOCALES
    assert quotes["us"].start_date == DAY
    assert quotes["us"].end_date == "2027-02-11"
    assert quotes["us"].sale_price is None
    assert quotes["us"].url == f"https://www.royalcaribbean.com/itinerary/{SLUG}{QS}"
    assert quotes["au"].url == AU_URL
    assert quotes["uk"].url == UK_URL
    assert quotes["sg"].url == SG_URL
    assert set(result.raw_departures) == {"us", "uk", "au", "sg"}
    assert result.raw_pages["au"]["request_url"].endswith("/cruises/graph?country=AUS&currency=AUD")


def sailing(
    sailing_id="SR04X059_2027-02-07", prices=None, taxes="100", included=True, day="2027-02-07", currency="USD"
):
    prices = {"INTERIOR": "200"} if prices is None else prices
    return Sailing(
        id=sailing_id,
        code=sailing_id.split("_")[0],
        sail_date=day,
        end_date=None,
        taxes=Decimal(taxes) if taxes is not None else None,
        taxes_included=included,
        prices={cls: Price(Decimal(value), currency) for cls, value in prices.items()},
    )


def test_class_is_the_lowest_tier_that_every_market_prices():
    both = {"INTERIOR": "300", "OUTSIDE": "250", "BALCONY": "400"}
    by_market = {"us": {DAY: sailing(prices=both)}, "au": {DAY: sailing(prices=both)}}
    # Not the lowest number (OUTSIDE): the choice must not depend on a currency or on the URL's market.
    assert choose_class(by_market, [DAY]) == "INTERIOR"


def test_class_missing_in_one_market_loses_to_a_class_everyone_prices():
    by_market = {
        "us": {DAY: sailing(prices={"INTERIOR": "300", "OUTSIDE": "250"})},
        "au": {DAY: sailing(prices={"OUTSIDE": "400"})},
    }
    assert choose_class(by_market, [DAY]) == "OUTSIDE"


def test_class_choice_ignores_sailings_outside_the_selected_dates():
    other = sailing(prices={"OUTSIDE": "1"}, day="2027-03-07")
    by_market = {"us": {DAY: sailing(prices={"INTERIOR": "300"}), "2027-03-07": other}}
    assert choose_class(by_market, [DAY]) == "INTERIOR"


def test_class_ties_fall_back_to_the_usual_class_order_and_none_when_nothing_is_priced():
    by_market = {"us": {DAY: sailing(prices={"BALCONY": "300", "INTERIOR": "300"})}}
    assert choose_class(by_market, [DAY]) == "INTERIOR"
    assert choose_class({"us": {DAY: sailing(prices={})}}, [DAY]) is None


def test_class_unpriced_in_a_market_is_unavailable_not_swapped():
    ref = parse_url(US_URL)
    market = MARKET_BY_CODE["au"]
    quote = quote_for(
        market=market,
        ref=ref,
        day=DAY,
        sailing=sailing(prices={"OUTSIDE": "250"}),
        stateroom_class="INTERIOR",
        source_sailing=None,
        source_name="United States",
        market_error=None,
    )
    assert quote.status == "unavailable"
    assert quote.list_price is None
    assert "INTERIOR" in quote.reason


def test_same_date_under_a_different_sailing_id_is_not_compared(fixtures):
    other = load(fixtures, "uk")
    other["data"]["cruiseSearch"]["results"]["cruises"][0]["sailings"][0]["id"] = "SR04X061_2027-02-07"
    result, _ = fetch(fixtures, overrides={"uk": other})
    uk = by_locale(result)["uk"]
    assert uk.status == "unavailable"
    assert uk.list_price is None
    assert "SR04X061_2027-02-07" in uk.reason and "SR04X059_2027-02-07" in uk.reason
    assert by_locale(result)["us"].status == "ok"


def test_market_priced_in_the_wrong_currency_is_not_used(fixtures):
    wrong = copy.deepcopy(load(fixtures, "au"))
    for entry in wrong["data"]["cruiseSearch"]["results"]["cruises"][0]["sailings"][0]["stateroomClassPricing"]:
        entry["price"]["currency"]["code"] = "USD"
    result, _ = fetch(fixtures, overrides={"au": wrong})
    au = by_locale(result)["au"]
    assert au.status == "unavailable"
    assert "priced in USD" in au.reason


# --- taxes basis -----------------------------------------------------------------------------


def test_tax_exclusive_market_gets_the_published_taxes_added_and_says_so(fixtures):
    result, _ = fetch(fixtures)
    sg = by_locale(result)["sg"]
    assert sg.status == "ok"
    assert sg.list_price == Decimal("414.00")  # 184.50 published + 229.50 published taxes and fees
    assert "excludes taxes and fees" in sg.inclusions_summary
    assert "added the published 229.50 SGD" in sg.inclusions_summary
    assert sg.inclusions_fingerprint == "INTERIOR|added"
    assert by_locale(result)["us"].inclusions_fingerprint == "INTERIOR|included"
    assert "includes taxes and fees (175.76 USD)" in by_locale(result)["us"].inclusions_summary


def test_taxes_flag_difference_shows_in_the_comparison_notes(fixtures):
    result, _ = fetch(fixtures)
    comparison = build_comparison(result, fx_table())
    rows = {row.locales[0]: row for row in comparison.rows}
    assert "Inclusions differ from the US page" in rows["sg"].notes
    assert "added the published 229.50 SGD" in rows["sg"].notes
    assert "Inclusions differ" not in rows["au"].notes


def test_tax_exclusive_price_without_a_taxes_amount_is_unavailable():
    ref = parse_url(US_URL)
    kwargs = dict(
        market=MARKET_BY_CODE["sg"],
        ref=ref,
        day=DAY,
        stateroom_class="INTERIOR",
        source_sailing=None,
        source_name="United States",
        market_error=None,
    )
    missing = quote_for(sailing=sailing(taxes=None, included=False, currency="SGD"), **kwargs)
    assert missing.status == "unavailable" and missing.list_price is None
    assert "no taxes and fees amount" in missing.reason
    unknown = quote_for(sailing=sailing(included=None, currency="SGD"), **kwargs)
    assert unknown.status == "unavailable" and unknown.list_price is None
    assert "basis is unknown" in unknown.reason


def test_tax_inclusive_price_is_not_double_counted():
    quote = quote_for(
        market=MARKET_BY_CODE["us"],
        ref=parse_url(US_URL),
        day=DAY,
        sailing=sailing(prices={"INTERIOR": "198.76"}, taxes="175.76", included=True),
        stateroom_class="INTERIOR",
        source_sailing=None,
        source_name="United States",
        market_error=None,
    )
    assert quote.list_price == Decimal("198.76")


# --- unavailable markets ------------------------------------------------------------------------


def test_market_that_errors_is_an_unavailable_row_not_a_crash(fixtures):
    result, _ = fetch(fixtures, overrides={"uk": httpx.Response(403, text="Access Denied")})
    uk = by_locale(result)["uk"]
    assert uk.status == "unavailable"
    assert "HTTP 403" in uk.reason
    assert "uk" in result.errors
    assert by_locale(result)["us"].status == "ok"
    comparison = build_comparison(result, fx_table())
    assert {row.locales[0] for row in comparison.rows} == {"us", "uk", "au", "sg"}
    assert next(row for row in comparison.rows if row.locales[0] == "uk").usd is None


def test_market_without_the_itinerary_is_unavailable(fixtures):
    empty = {"data": {"cruiseSearch": {"results": {"total": 0, "cruises": []}}}}
    result, _ = fetch(fixtures, overrides={"sg": empty})
    sg = by_locale(result)["sg"]
    assert sg.status == "unavailable"
    assert "not in this market's published list" in sg.reason


def test_date_the_market_does_not_list_is_unavailable(fixtures):
    result, _ = fetch(fixtures, query=DateQuery(dates=[DAY, "2027-02-21"]))
    quotes = by_locale(result, "2027-02-21")
    assert all(quote.status == "unavailable" for quote in quotes.values())
    assert "2027-02-21" in quotes["us"].reason


def test_source_market_failure_stops_the_run(fixtures):
    client = make_client(fixture_handler(fixtures, overrides={"us": httpx.Response(500, text="down")}))
    with pytest.raises(RclError, match="United States price request failed"):
        RclAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)


def test_package_code_missing_from_the_source_market_stops_the_run(fixtures):
    url = f"https://www.royalcaribbean.com/itinerary/{SLUG}?sailDate={DAY}&packageCode=SR04X999"
    with pytest.raises(RclError, match="SR04X999 is not in the United States"):
        RclAdapter().fetch(url, DateQuery(dates=[DAY]), make_client(fixture_handler(fixtures)))


def test_graphql_error_body_is_an_error_not_a_price(fixtures):
    bad = httpx.Response(200, json={"errors": [{"message": "bad filter"}]})
    result, _ = fetch(fixtures, overrides={"au": bad})
    au = by_locale(result)["au"]
    assert au.status == "unavailable"
    assert "no cruiseSearch results" in au.reason


# --- date selection ------------------------------------------------------------------------------


def test_select_upcoming_honours_window_limit_and_skips_sold_out():
    sold_out = Sailing("SR04X058_2027-02-14", "SR04X058", "2027-02-14", None, None, True, {})
    sailings = (
        sailing(day="2027-02-07"),
        sold_out,
        sailing("SR04X060_2027-03-07", day="2027-03-07"),
        sailing("SR04X058_2027-03-14", day="2027-03-14"),
    )
    assert select_upcoming(sailings, start=None, end=None, limit=5) == ["2027-02-07", "2027-03-07", "2027-03-14"]
    assert select_upcoming(sailings, start="2027-02-08", end=None, limit=5) == ["2027-03-07", "2027-03-14"]
    assert select_upcoming(sailings, start=None, end="2027-03-07", limit=5) == ["2027-02-07", "2027-03-07"]
    assert select_upcoming(sailings, start=None, end=None, limit=1) == ["2027-02-07"]


def test_fetch_without_dates_takes_the_next_priced_sailings_in_range(fixtures):
    result, _ = fetch(fixtures, query=DateQuery(start="2027-01-01", limit=2))
    assert sorted({quote.start_date for quote in result.quotes}) == [DAY, "2027-02-14"]
    result, _ = fetch(fixtures, query=DateQuery(start="2027-02-10", end="2027-03-31", limit=5))
    assert sorted({quote.start_date for quote in result.quotes}) == ["2027-02-14", "2027-03-07"]


def test_fetch_with_no_sailing_in_the_window_says_so(fixtures):
    with pytest.raises(RclError, match="no sailing"):
        RclAdapter().fetch(US_URL, DateQuery(start="2030-01-01"), make_client(fixture_handler(fixtures)))


def test_explicit_dates_are_used_as_given(fixtures):
    result, _ = fetch(fixtures, query=DateQuery(dates=["2027-03-07", DAY]))
    assert sorted({quote.start_date for quote in result.quotes}) == [DAY, "2027-03-07"]
    assert len(result.quotes) == 8


# --- preview -------------------------------------------------------------------------------------


def test_preview_lists_the_source_markets_sailings_with_the_lowest_price(fixtures):
    client = make_client(fixture_handler(fixtures))
    preview = RclAdapter().preview(AU_URL, client)
    assert preview.locale == "au"
    assert preview.currency == "AUD"
    assert preview.product_code == "SR04X058"
    assert preview.product_id == 2063299276
    assert "Serenade of the Seas" in preview.product_name
    days = {item.start_date: item for item in preview.departures}
    assert list(days) == [DAY, "2027-02-14", "2027-03-07"]
    # Lowest published class price in the source market, taxes included.
    assert days[DAY].list_price == Decimal("581.85")
    assert days[DAY].end_date == "2027-02-11"
    assert days[DAY].currency == "AUD"
    assert days[DAY].status == "ok"
    assert days[DAY].sale_price is None


def test_preview_with_tax_exclusive_source_adds_taxes(fixtures):
    preview = RclAdapter().preview(SG_URL, make_client(fixture_handler(fixtures)))
    first = preview.departures[0]
    assert first.list_price == Decimal("184.5") + Decimal("229.5")
    assert first.currency == "SGD"


def test_preview_stops_when_the_source_market_fails(fixtures):
    client = make_client(fixture_handler(fixtures, overrides={"au": httpx.Response(500, text="down")}))
    with pytest.raises(RclError):
        RclAdapter().preview(AU_URL, client)


# --- comparison over fixtures ---------------------------------------------------------------------


def test_build_comparison_with_a_fixed_fx_table(fixtures):
    result, _ = fetch(fixtures)
    comparison = build_comparison(result, fx_table())
    rows = {row.locales[0]: row for row in comparison.rows}
    assert rows["us"].usd == Decimal("198.76")
    assert rows["uk"].usd == Decimal("333.13")  # 266.50 GBP / 0.8
    assert rows["au"].usd == Decimal("440.57")  # 660.85 AUD / 1.5
    assert rows["sg"].usd == Decimal("318.46")  # 414.00 SGD / 1.3
    assert rows["us"].gap_usd == Decimal("0.00")
    assert rows["au"].gap_usd == Decimal("241.81")
    assert rows["au"].url == AU_URL
    assert rows["us"].departure_end == "2027-02-11"
    assert [row.locales[0] for row in comparison.rows] == ["us", "sg", "uk", "au"]
    assert comparison.verdicts == [
        f"Cheapest for {DAY}: United States at 198.76 USD, same as the US price. {US_URL}"
    ]
    assert comparison.product_code == "SR04X058"
    assert "INTERIOR stateroom" in comparison.product_name
    assert comparison.deep_link == DEEP_LINK_NOTE


def test_comparison_from_a_regional_url_still_finds_the_us_baseline(fixtures):
    result, _ = fetch(fixtures, AU_URL)
    assert result.source_locale == "au"
    comparison = build_comparison(result, fx_table())
    rows = {row.locales[0]: row for row in comparison.rows}
    assert rows["us"].usd == Decimal("198.76")
    assert rows["au"].gap_usd == Decimal("241.81")


def test_markets_list_matches_the_locales():
    assert [market.code for market in MARKETS] == [spec.code for spec in LOCALES]


def test_rows_do_not_claim_the_link_misses_the_sailing(fixtures):
    result, _ = fetch(fixtures)
    comparison = build_comparison(result, fx_table())
    assert comparison.rows
    assert all("does not preselect" not in row.notes for row in comparison.rows)


def test_package_code_with_a_one_digit_night_count_is_read():
    url = (
        "https://www.royalcaribbean.com/itinerary/4-night-perfect-day-cococay-bahamas-cruise-from-miami-on-wonder-WN4BH355"
        "?sailDate=2027-01-11&packageCode=WN4BH355&groupId=WN04MIA-1040267344&country=USA"
    )
    ref = parse_url(url)
    assert (ref.code, ref.ship, ref.nights, ref.sail_date) == ("WN4BH355", "WN", 4, "2027-01-11")
    assert parse_url("https://www.royalcaribbean.com/itinerary/bahamas-cruise-WN4BH355").nights == 4
