import json

import httpx

from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.intrepid import IntrepidAdapter
from region_hopper.http_client import PoliteClient
from region_hopper.nuxt import parse_trip_html

US_URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"


def test_adapter_requests_each_locale_currency_and_keeps_urls():
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("available-years-months-and-departures"):
            params = dict(request.url.params)
            seen.append(params)
            currency = params["currency_code"].upper()
            body = {
                "departures": {
                    "2027-05-17": {
                        "startDate": "2027-05-17",
                        "endDate": "2027-06-09",
                        "totalAvailability": 6,
                        "lowestPrice": {"currencyCode": currency, "price": 1000, "isHighlightPrice": False},
                        "styles": [
                            {
                                "rooms": [
                                    {
                                        "departureId": 2753838,
                                        "singleSupplementPrice": {"price": 10, "currencyCode": currency.lower()},
                                        "isOnRequest": False,
                                    }
                                ]
                            }
                        ],
                    }
                },
                "numberOfPages": 1,
                "currentPage": 1,
            }
            return httpx.Response(200, json=body)
        if request.url.host == "www.intrepidtravel.com":
            locale = request.url.path.strip("/").split("/")[0]
            return httpx.Response(200, text=_page(locale))
        return httpx.Response(404)

    client = PoliteClient(client=httpx.Client(transport=httpx.MockTransport(handler)), delay_seconds=0)
    result = IntrepidAdapter().fetch(US_URL, DateQuery(dates=["2027-05-17"]), client)
    locales = {item["locale_code"] for item in seen}
    assert locales == {
        "us",
        "ca",
        "uk",
        "au",
        "nz",
        "eu",
        "ch",
        "za",
        "ie",
        "be",
        "nl",
        "de",
        "mt",
        "en",
    }
    by_locale = {item["locale_code"]: item for item in seen}
    assert by_locale["au"]["currency_code"] == "aud"
    assert by_locale["us"]["currency_code"] == "usd"
    assert by_locale["eu"]["currency_code"] == "eur"
    assert by_locale["us"]["product_code"] == "KFSS"
    assert by_locale["us"]["product_id"] == "174262"
    assert by_locale["us"]["start_date"] == "2027-05-17"
    assert by_locale["us"]["end_date"] == "2027-05-17"
    assert by_locale["us"]["order_by"] == "from_date_asc"
    assert "previous_season_product_id" in by_locale["us"]
    urls = {quote.locale: quote.url for quote in result.quotes}
    assert urls["au"].startswith("https://www.intrepidtravel.com/au/uzbekistan/")
    assert all(quote.list_price is not None for quote in result.quotes)
    # Identical prices with identical page facts collapse, so EUR locales share a row's notes.
    assert result.product_code == "KFSS"


def test_minimal_page_roundtrip():
    facts = parse_trip_html(_page("us"))
    assert facts.product_code == "KFSS"
    assert facts.deposit_currency == "USD"


def _page(locale: str) -> str:
    currency = {
        "us": "USD",
        "en": "USD",
        "au": "AUD",
        "ca": "CAD",
        "uk": "GBP",
        "nz": "NZD",
        "ch": "CHF",
        "za": "ZAR",
    }.get(locale, "EUR")
    payload = [
        {
            "productCode": 1,
            "productId": 2,
            "tripDisplayName": 3,
            "depositMessaging": 4,
            "fromPriceDiscount": 5,
            "inclusions": 6,
            "importantNotes": 7,
            "departures": 8,
        },
        "KFSS",
        174262,
        "Central Asia: Five Stans Express",
        {"depositFrom": 9, "depositPayInFullDays": 10, "nonRefundableDeposit": 11},
        {"currencyCode": 12, "value": 13, "originalValue": 13, "lowestPriceDate": 14},
        {"meals": 15},
        "<p>Included.</p>",
        {"previousSeasonProductId": 16, "previousSeasonProductUrl": 17, "productCode": 1},
        {"currencyCode": 12, "value": 18},
        56,
        False,
        currency,
        8530,
        "2027-06-04T00:00:00.000Z",
        ["23 breakfasts"],
        167781,
        "/uzbekistan/central-asia-five-stans-express-167781",
        400,
    ]
    return '<html><script id="__NUXT_DATA__">' + json.dumps(payload) + "</script></html>"
