from decimal import Decimal

import httpx
import pytest

from region_hopper.adapters import adapter_for
from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.exodus import (
    LOCALES,
    ExodusAdapter,
    ExodusError,
    parse_trip_html,
    parse_trip_url,
    regional_base,
    regional_url,
    select_upcoming,
)
from region_hopper.compare import build_comparison
from region_hopper.fx import FxTable
from region_hopper.http_client import PoliteClient

PATH = "tanzania-holidays/walking/kilimanjaro-climb-lemosho-route/tyr"
OLD_PATH = "africa-holidays/walking-trekking/kilimanjaro-climb-lemosho-route/tyr"
US_URL = f"https://www.exodustravels.com/us/trips/{OLD_PATH}"
DAY = "2027-01-10"

PAGE_FILES = {
    "https://www.exodus.co.uk/trips/": "uk",
    "https://www.exodustravels.com/us/trips/": "us",
    "https://www.exodustravels.com/ca/trips/": "ca",
    "https://www.exodustravels.com/au/trips/": "au",
    "https://www.exodustravels.com/nz/trips/": "nz",
    "https://www.exodustravels.com/trips/": "en",
}
# Fixed table, foreign currency per 1 USD.
FX = FxTable(
    source="test table",
    updated="2026-12-08",
    rates={"USD": Decimal("1"), "GBP": Decimal("0.8"), "CAD": Decimal("1.4")},
)


def html(fixtures, locale: str) -> str:
    return (fixtures / "exodus" / f"{locale}.html").read_text()


def make_client(fixtures, *, overrides=None, seen=None) -> PoliteClient:
    """Serve the trimmed fixtures. ``overrides`` maps a locale to a ready httpx.Response factory."""
    overrides = overrides or {}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        for prefix, locale in PAGE_FILES.items():
            if url.startswith(prefix):
                if locale in overrides:
                    return overrides[locale](request)
                # An old destination path redirects inside the same region, as the live site does.
                if f"/{OLD_PATH}" in url:
                    return httpx.Response(301, headers={"location": url.replace(OLD_PATH, PATH)})
                return httpx.Response(200, text=html(fixtures, locale))
        return httpx.Response(404)

    http = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    return PoliteClient(client=http, delay_seconds=0)


@pytest.mark.parametrize(
    "url, locale",
    [
        (f"https://www.exodus.co.uk/trips/{PATH}", "uk"),
        (f"https://exodus.co.uk/trips/{PATH}/", "uk"),
        (f"https://www.exodustravels.com/us/trips/{PATH}", "us"),
        (f"https://www.exodustravels.com/ca/trips/{PATH}", "ca"),
        (f"https://www.exodustravels.com/au/trips/{PATH}?x=1#dates-prices", "au"),
        (f"https://www.exodustravels.com/nz/trips/{PATH}", "nz"),
        (f"https://www.exodustravels.com/trips/{PATH}", "en"),
    ],
)
def test_all_six_url_forms_parse(url, locale):
    ref = parse_trip_url(url)
    assert ref.locale == locale
    assert ref.path == PATH
    assert ref.code == "TYR"
    assert ExodusAdapter().matches(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262",
        "https://www.exodustravels.com/de/trips/" + PATH,
        "https://www.exodustravels.com/us/holidays/" + PATH,
        "https://www.exodustravels.com/us/trips/",
        "https://example.com/trips/" + PATH,
    ],
)
def test_other_urls_are_rejected(url):
    assert not ExodusAdapter().matches(url)
    with pytest.raises(ExodusError):
        parse_trip_url(url)


def test_registry_routes_exodus_and_intrepid():
    assert adapter_for(US_URL).name == "exodus"
    assert adapter_for("https://www.intrepidtravel.com/us/x/y-174262").name == "intrepid"


def test_regional_url_mapping():
    assert regional_base("uk", PATH) == f"https://www.exodus.co.uk/trips/{PATH}"
    assert regional_base("us", PATH) == f"https://www.exodustravels.com/us/trips/{PATH}"
    assert regional_base("ca", PATH) == f"https://www.exodustravels.com/ca/trips/{PATH}"
    assert regional_base("au", PATH) == f"https://www.exodustravels.com/au/trips/{PATH}"
    assert regional_base("nz", PATH) == f"https://www.exodustravels.com/nz/trips/{PATH}"
    assert regional_base("en", PATH) == f"https://www.exodustravels.com/trips/{PATH}"
    assert regional_url("uk", PATH).endswith("#dates-prices")
    assert [spec.code for spec in LOCALES] == ["us", "uk", "ca", "au", "nz", "en"]
    assert {spec.code: spec.currency for spec in LOCALES} == {
        "us": "USD",
        "uk": "GBP",
        "ca": "CAD",
        "au": "GBP",
        "nz": "GBP",
        "en": "USD",
    }


def test_departure_rows_sale_vs_list(fixtures):
    us = parse_trip_html(html(fixtures, "us"))
    assert us.product_name == "Kilimanjaro Climb - Lemosho Route"
    assert us.post_id == 84166
    assert us.page_flights == "excluded"
    assert [row.start_date for row in us.rows] == [
        "2027-01-10",
        "2027-02-07",
        "2027-07-12",
        "2027-09-26",
        "2028-12-18",
    ]
    sale = us.rows[0]
    assert (sale.has_offer, sale.old_price, sale.price, sale.currency) == (True, Decimal(6231), Decimal(5335), "USD")
    assert sale.end_date == "2027-01-19"
    assert sale.single_supplement == Decimal(659)
    assert sale.deposit is None
    assert sale.flights is None  # sale rows drop the "(excl. flights)" suffix; the page sidebar says it

    plain = us.rows[1]
    assert (plain.has_offer, plain.old_price, plain.price) == (False, None, Decimal(6235))
    assert plain.flights == "excluded"
    assert plain.spaces_left == 4
    assert plain.on_request is True

    assert us.rows[2].deposit == Decimal(1558)
    assert us.rows[2].deposit_currency == "USD"
    assert us.rows[3].spaces_left is None

    uk = parse_trip_html(html(fixtures, "uk"))
    assert (uk.rows[0].old_price, uk.rows[0].price, uk.rows[0].currency) == (Decimal(4020), Decimal(3440), "GBP")
    assert uk.rows[0].single_supplement == Decimal(425)
    assert uk.rows[2].deposit == Decimal(1005)
    assert uk.rows[2].deposit_currency == "GBP"


def test_fetch_one_date_builds_a_quote_per_region_with_one_get_each(fixtures):
    seen: list[str] = []
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures, seen=seen))
    # One page per region. The mock redirects the old path, so each region shows as two requests.
    assert len(seen) == 12
    assert len({url.split('#')[0] for url in seen if PATH in url}) == 6
    assert result.product_code == "TYR"
    assert result.product_id == 84166
    assert result.product_name == "Kilimanjaro Climb - Lemosho Route"
    assert result.source_locale == "us"
    assert result.locales == LOCALES
    assert "#dates-prices" in result.deep_link_note
    assert [quote.locale for quote in result.quotes] == ["us", "uk", "ca", "au", "nz", "en"]
    by_locale = {quote.locale: quote for quote in result.quotes}
    for locale, (currency, list_price, sale_price, supplement) in {
        "us": ("USD", 6231, 5335, 659),
        "uk": ("GBP", 4020, 3440, 425),
        "ca": ("CAD", 7839, 6710, 829),
        "au": ("GBP", 4020, 3440, 425),
        "nz": ("GBP", 4020, 3440, 425),
        "en": ("USD", 6231, 5335, 659),
    }.items():
        quote = by_locale[locale]
        assert quote.status == "ok", (locale, quote.reason)
        assert quote.currency == currency
        assert quote.list_price == Decimal(list_price)
        assert quote.sale_price == Decimal(sale_price)
        assert quote.payable == Decimal(sale_price)
        assert quote.single_supplement == Decimal(supplement)
        assert quote.end_date == "2027-01-19"
        assert quote.page_error is None
        assert quote.inclusions_summary == "flights excluded"
    assert by_locale["us"].url == f"https://www.exodustravels.com/us/trips/{PATH}#dates-prices"
    assert by_locale["uk"].url == f"https://www.exodus.co.uk/trips/{PATH}#dates-prices"
    assert set(result.raw_departures) == set(result.raw_pages) == {"us", "uk", "ca", "au", "nz", "en"}
    assert result.errors == {}


def test_plain_row_quote_carries_list_price_only(fixtures):
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=["2027-02-07"]), make_client(fixtures))
    uk = next(quote for quote in result.quotes if quote.locale == "uk")
    assert (uk.list_price, uk.sale_price, uk.payable) == (Decimal(4020), None, Decimal(4020))
    assert uk.availability == 4
    assert uk.on_request is True
    assert uk.inclusions_summary == "flights excluded"


def test_deposit_is_parsed_only_from_the_published_row(fixtures):
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=["2027-07-12"]), make_client(fixtures))
    by_locale = {quote.locale: quote for quote in result.quotes}
    assert (by_locale["us"].deposit, by_locale["us"].deposit_currency) == (Decimal(1558), "USD")
    assert (by_locale["uk"].deposit, by_locale["uk"].deposit_currency) == (Decimal(1005), "GBP")
    assert (by_locale["ca"].deposit, by_locale["ca"].deposit_currency) == (Decimal(1960), "CAD")
    sale_day = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures))
    assert all(quote.deposit is None for quote in sale_day.quotes)


def test_region_404_is_unavailable_not_a_failure(fixtures):
    client = make_client(fixtures, overrides={"ca": lambda request: httpx.Response(404, text="nope")})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)
    ca = next(quote for quote in result.quotes if quote.locale == "ca")
    assert ca.status == "unavailable"
    assert ca.reason == "trip page HTTP 404"
    assert ca.list_price is None and ca.sale_price is None and ca.payable is None
    assert ca.url == f"https://www.exodustravels.com/ca/trips/{OLD_PATH}#dates-prices"  # the path the person gave
    assert result.errors == {"ca": "trip page HTTP 404"}
    assert "ca" not in result.raw_departures
    assert [quote.status for quote in result.quotes if quote.locale != "ca"] == ["ok"] * 5


def test_region_redirecting_to_another_site_is_unavailable(fixtures):
    elsewhere = httpx.Response(302, headers={"location": "https://www.exodustravels.com/us/trips/" + PATH})
    client = make_client(fixtures, overrides={"nz": lambda request: elsewhere})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)
    nz = next(quote for quote in result.quotes if quote.locale == "nz")
    assert nz.status == "unavailable"
    assert "redirected away from the nz site" in (nz.reason or "")
    assert nz.list_price is None


def test_region_with_no_departure_list_is_unavailable(fixtures):
    client = make_client(fixtures, overrides={"uk": lambda request: httpx.Response(200, text="<html><title>x | Exodus</title></html>")})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)
    uk = next(quote for quote in result.quotes if quote.locale == "uk")
    assert uk.status == "unavailable"
    assert uk.reason == "no departures listed on this region's trip page"


def test_date_missing_from_one_region_is_unavailable_there_only(fixtures):
    stripped = html(fixtures, "au").replace('data-start-date="2027-02-07"', 'data-start-date="2027-02-08"')
    client = make_client(fixtures, overrides={"au": lambda request: httpx.Response(200, text=stripped)})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=["2027-02-07"]), client)
    au = next(quote for quote in result.quotes if quote.locale == "au")
    assert au.status == "unavailable"
    assert "2027-02-07 is not in this region's published list" in (au.reason or "")
    assert au.list_price is None


def test_source_page_failure_stops_the_run(fixtures):
    client = make_client(fixtures, overrides={"us": lambda request: httpx.Response(404)})
    with pytest.raises(ExodusError, match="No prices were requested"):
        ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)


def test_unavailable_row_and_unknown_currency_are_not_priced(fixtures):
    page = html(fixtures, "us").replace(
        'data-start-date="2027-02-07"\n\tdata-end-date="2027-02-16"\n\tdata-availability="true"',
        'data-start-date="2027-02-07"\n\tdata-end-date="2027-02-16"\n\tdata-availability="false"',
    )
    assert page != html(fixtures, "us")
    page = page.replace('data-currency-symbol="USD"', 'data-currency-symbol="$"', 1)
    facts = parse_trip_html(page)
    assert facts.rows[0].currency is None  # "$" is ambiguous, so it is not guessed
    assert facts.rows[1].available is False
    assert select_upcoming(facts.rows, start=None, end=None, limit=10) == ["2027-07-12", "2027-09-26", "2028-12-18"]
    client = make_client(fixtures, overrides={"us": lambda request: httpx.Response(200, text=page)})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY, "2027-02-07"]), client)
    us = {quote.start_date: quote for quote in result.quotes if quote.locale == "us"}
    assert us[DAY].status == "unavailable" and us[DAY].list_price is None
    assert us["2027-02-07"].status == "unavailable" and us["2027-02-07"].list_price is None
    assert "not available" in (us["2027-02-07"].reason or "")


def test_flights_basis_not_stated_is_recorded(fixtures):
    page = html(fixtures, "uk").replace("Excluding Flights", "")
    facts = parse_trip_html(page)
    assert facts.page_flights is None
    client = make_client(fixtures, overrides={"uk": lambda request: httpx.Response(200, text=page)})
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY, "2027-02-07"]), client)
    uk = {quote.start_date: quote for quote in result.quotes if quote.locale == "uk"}
    # The sale row has no "(excl. flights)" suffix and the sidebar line is gone, so the basis is unstated.
    assert uk[DAY].status == "ok"
    assert "do not say whether flights are excluded" in (uk[DAY].page_error or "")
    assert uk[DAY].inclusions_summary == "flights basis not stated on this page"
    # The plain row says it itself.
    assert uk["2027-02-07"].page_error is None
    assert uk["2027-02-07"].inclusions_summary == "flights excluded"
    comparison = build_comparison(result, FX)
    day_row = next(row for row in comparison.rows if row.departure_start == DAY and "uk" in row.locales)
    assert "Inclusions differ from the US page" in day_row.notes
    assert "Page details incomplete" in day_row.notes


def test_date_query_selects_upcoming_priced_departures(fixtures):
    adapter = ExodusAdapter()
    result = adapter.fetch(US_URL, DateQuery(limit=2, start="2027-02-01"), make_client(fixtures))
    assert sorted({quote.start_date for quote in result.quotes}) == ["2027-02-07", "2027-07-12"]
    assert len(result.quotes) == 12

    ranged = adapter.fetch(US_URL, DateQuery(start="2027-03-01", end="2027-12-31", limit=10), make_client(fixtures))
    assert sorted({quote.start_date for quote in ranged.quotes}) == ["2027-07-12", "2027-09-26"]

    explicit = adapter.fetch(US_URL, DateQuery(dates=["2027-09-26", DAY]), make_client(fixtures))
    assert sorted({quote.start_date for quote in explicit.quotes}) == [DAY, "2027-09-26"]


def test_source_url_form_does_not_change_the_comparison(fixtures):
    from_uk = ExodusAdapter().fetch(f"https://www.exodus.co.uk/trips/{PATH}", DateQuery(dates=[DAY]), make_client(fixtures))
    from_us = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures))
    assert from_uk.source_locale == "uk"
    assert {(q.locale, q.payable, q.currency) for q in from_uk.quotes} == {
        (q.locale, q.payable, q.currency) for q in from_us.quotes
    }


def test_preview_lists_source_site_departures(fixtures, monkeypatch):
    import region_hopper.adapters.exodus as module

    class FakeDate(module.date):
        @classmethod
        def today(cls):
            return cls(2027, 2, 1)

    monkeypatch.setattr(module, "date", FakeDate)
    preview = ExodusAdapter().preview(f"https://www.exodus.co.uk/trips/{PATH}", make_client(fixtures))
    assert (preview.product_code, preview.product_id, preview.locale, preview.currency) == ("TYR", 84166, "uk", "GBP")
    assert preview.locale_name == "United Kingdom"
    assert [item.start_date for item in preview.departures] == ["2027-02-07", "2027-07-12", "2027-09-26", "2028-12-18"]
    first = preview.departures[0]
    assert (first.list_price, first.sale_price, first.currency, first.status) == (Decimal(4020), None, "GBP", "ok")


def test_comparison_over_fixtures_picks_the_cheapest_region_in_usd(fixtures):
    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures))
    comparison = build_comparison(result, FX)
    rows = {row.locales[0]: row for row in comparison.rows}
    # us and en share a price list, and so do uk, au and nz; ca stands alone.
    assert set(rows) == {"us", "uk", "ca"}
    assert rows["us"].locales == ["us", "en"]
    assert rows["uk"].locales == ["uk", "au", "nz"]
    assert rows["us"].usd == Decimal("5335.00")
    assert rows["uk"].usd == Decimal("4300.00")  # 3440 GBP / 0.8
    assert rows["ca"].usd == Decimal("4792.86")  # 6710 CAD / 1.4
    assert [row.locales[0] for row in comparison.rows] == ["uk", "ca", "us"]
    assert rows["uk"].local_price == Decimal(4020) and rows["uk"].sale_price == Decimal(3440)
    assert rows["us"].gap_usd == Decimal("0.00")
    assert rows["uk"].gap_usd == Decimal("-1035.00")
    assert comparison.verdicts == [
        f"Cheapest for {DAY}: United Kingdom at 4,300 USD, saving 1,035 USD (19.40%) versus the US price "
        f"of 5,335 USD. {rows['uk'].url}"
    ]
    assert comparison.operator == "exodus"
    assert comparison.deep_link == result.deep_link_note


def _first_row_html(page: str) -> str:
    start = page.index("<li")
    return page[start : page.index("</li>", start) + len("</li>")]


def test_redirect_adding_a_query_string_is_still_the_same_trip(fixtures):
    canonical = f"https://www.exodustravels.com/nz/trips/{PATH}?lang=en#top"

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("lang"):
            return httpx.Response(200, text=html(fixtures, "nz"))
        return httpx.Response(302, headers={"location": canonical})

    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures, overrides={"nz": respond}))
    nz = next(quote for quote in result.quotes if quote.locale == "nz")
    assert nz.status == "ok", nz.reason
    assert nz.payable == Decimal(3440)
    assert nz.url == f"https://www.exodustravels.com/nz/trips/{PATH}?lang=en#dates-prices"


def test_duplicate_start_dates(fixtures):
    page = html(fixtures, "us")
    first = _first_row_html(page)
    sold_out = first.replace('data-availability="true"', 'data-availability="false"')
    assert sold_out != first
    other = first.replace('data-price="5335"', 'data-price="5000"')
    assert other != first
    # An unavailable copy listed first must not hide the priced row.
    prefers_priced = page.replace(first, sold_out + "\n" + first, 1)
    # Two priced rows with the same numbers are one departure.
    same = page.replace(first, first + "\n" + first, 1)
    # Two priced rows with different prices are ambiguous.
    ambiguous = page.replace(first, first + "\n" + other, 1)

    def run(text: str):
        client = make_client(fixtures, overrides={"us": lambda request: httpx.Response(200, text=text)})
        result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), client)
        return next(quote for quote in result.quotes if quote.locale == "us")

    assert run(prefers_priced).payable == Decimal(5335)
    assert run(same).payable == Decimal(5335)
    quote = run(ambiguous)
    assert quote.status == "unavailable"
    assert quote.reason == f"two departures on {DAY} with different prices"
    assert quote.list_price is None and quote.sale_price is None

    rows = parse_trip_html(same).rows
    assert [row.start_date for row in rows].count(DAY) == 2
    assert select_upcoming(rows, start=None, end=None, limit=3) == [DAY, "2027-02-07", "2027-07-12"]


@pytest.mark.parametrize("limit", [0, -1])
def test_select_upcoming_with_no_limit_returns_nothing(fixtures, limit):
    rows = parse_trip_html(html(fixtures, "us")).rows
    assert select_upcoming(rows, start=None, end=None, limit=limit) == []
    assert select_upcoming(rows, start=None, end=None, limit=1) == [DAY]


def test_spreadsheet_links_each_site_to_its_own_url(fixtures, tmp_path):
    from openpyxl import load_workbook

    from region_hopper.xlsx import COL, write_xlsx

    result = ExodusAdapter().fetch(US_URL, DateQuery(dates=[DAY]), make_client(fixtures))
    path = tmp_path / "exodus.xlsx"
    write_xlsx(build_comparison(result, FX), path)
    sheet = load_workbook(path)["Comparison"]
    links = {}
    for row in sheet.iter_rows():
        region = row[COL["Region"] - 1]
        site = row[COL["Regional site"] - 1]
        if site.hyperlink is not None:
            links[region.value] = site.hyperlink.target
    tail = f"/trips/{PATH}#dates-prices"
    assert links == {
        "United States": f"https://www.exodustravels.com/us{tail}",
        "Rest of world": f"https://www.exodustravels.com{tail}",
        "United Kingdom": f"https://www.exodus.co.uk{tail}",
        "Australia": f"https://www.exodustravels.com/au{tail}",
        "New Zealand": f"https://www.exodustravels.com/nz{tail}",
        "Canada": f"https://www.exodustravels.com/ca{tail}",
    }
