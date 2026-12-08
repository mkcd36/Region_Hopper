"""Offline parsing of the captured Intrepid page and departure payloads."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from region_hopper.adapters.intrepid import (
    departure_params,
    discover_locales,
    parse_departures,
    parse_trip_page,
    regional_url,
)
from region_hopper.compare import select_dates
from region_hopper.models import DateQuery, TripPage

from tests.conftest import DEPARTURE, FIXTURES, REFERENCE_PRICES, TRIP_URL


def test_trip_page_publishes_identity_deposit_and_locales():
    page = parse_trip_page((FIXTURES / "us.html").read_text(encoding="utf-8"), TRIP_URL)
    assert page.product_code == "KFSS"
    assert page.product_id == 174262
    assert page.name.startswith("Central Asia")
    assert page.duration_days == 24
    assert page.currency == "usd"
    assert page.deposit_amount == Decimal("400")
    assert page.deposit_currency == "usd"
    assert page.deposit_pay_in_full_days == 56
    assert page.deposit_non_refundable is False
    assert page.previous_season_product_id == 167781
    assert set(page.locales) == {
        "en",
        "au",
        "ca",
        "ie",
        "nz",
        "uk",
        "us",
        "ch",
        "za",
        "be",
        "nl",
        "eu",
        "mt",
        "de",
    }
    assert page.inclusions.meals == ("23 breakfasts", "5 lunches", "7 dinners")
    assert page.inclusions.fingerprint


def test_discover_locales_ignores_other_hosts():
    html = '<link rel="alternate" href="https://evil.example/au/trip" hreflang="en-au">'
    assert discover_locales(html) == []


def test_regional_url_swaps_only_the_locale():
    assert regional_url(TRIP_URL, "au") == (
        "https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262"
    )


def test_departure_params_use_the_site_contract():
    product = TripPage(
        url=TRIP_URL,
        locale="us",
        product_code="KFSS",
        product_id=174262,
        previous_season_product_id=167781,
        previous_season_product_url="/uzbekistan/central-asia-five-stans-express-167781",
    )
    params = departure_params(
        product,
        "AUD",
        "au",
        date(2027, 5, 17),
        date(2027, 5, 17),
    )
    assert params["currency_code"] == "aud"
    assert params["locale_code"] == "au"
    assert params["product_code"] == "KFSS"
    assert params["product_id"] == "174262"
    assert params["start_date"] == "2027-05-17"
    assert params["end_date"] == "2027-05-17"
    assert params["order_by"] == "from_date_asc"
    assert params["filter_deals"] == "false"
    assert params["previous_season_product_id"] == "167781"


def test_captured_departure_prices_match_the_reference():
    for locale, (amount, currency) in REFERENCE_PRICES.items():
        payload = json.loads((FIXTURES / f"{locale}.json").read_text())
        quote = parse_departures(payload)[DEPARTURE]
        assert quote.status == "ok"
        assert quote.list_price == amount
        assert quote.currency == currency
        assert quote.sale_price is None
        assert quote.end_date == "2027-06-09"
        assert quote.promo is None


def test_us_single_supplement_is_published():
    payload = json.loads((FIXTURES / "us.json").read_text())
    quote = parse_departures(payload)[DEPARTURE]
    assert quote.single_supplement == Decimal("1190")


def test_sale_price_is_the_lower_discounted_price():
    payload = {
        "departures": {
            "2027-05-17": {
                "startDate": "2027-05-17",
                "endDate": "2027-06-09",
                "totalAvailability": 2,
                "lowestPrice": {"currencyCode": "USD", "price": 9000, "isHighlightPrice": True},
                "styles": [
                    {
                        "styleType": "Original",
                        "rooms": [
                            {
                                "roomOptions": [
                                    {
                                        "roomType": "twin",
                                        "roomOptionPrices": [
                                            {
                                                "ageType": "adult",
                                                "currencyCode": "USD",
                                                "price": 9000,
                                                "discountedPrice": 8000,
                                                "isHighlightPrice": True,
                                            }
                                        ],
                                    }
                                ],
                                "singleSupplementPrice": {"price": 100, "currencyCode": "usd"},
                            }
                        ],
                    }
                ],
            }
        }
    }
    quote = parse_departures(payload)["2027-05-17"]
    assert quote.list_price == Decimal("9000")
    assert quote.sale_price == Decimal("8000")
    assert quote.promo == "sale, highlighted"


def test_hidden_price_is_unavailable():
    payload = {
        "departures": {
            "2027-05-17": {
                "startDate": "2027-05-17",
                "endDate": "2027-06-09",
                "lowestPrice": {"currencyCode": "USD"},
                "styles": [],
            }
        }
    }
    quote = parse_departures(payload)["2027-05-17"]
    assert quote.status == "unavailable"
    assert quote.list_price is None
    assert "not published" in (quote.reason or "")


def test_default_window_is_the_next_four_departures():
    payload = json.loads((FIXTURES / "us.json").read_text())
    available = list(parse_departures(payload))
    chosen = select_dates(
        available,
        DateQuery(limit=4, today=date(2026, 12, 8)),
    )
    assert chosen == ["2027-05-03", "2027-05-07", "2027-05-10", "2027-05-14"]


def test_explicit_date_is_kept_when_the_payload_lacks_it():
    assert select_dates(
        ["2027-05-03"],
        DateQuery(start=date(2027, 5, 17), end=date(2027, 5, 17)),
    ) == ["2027-05-17"]
