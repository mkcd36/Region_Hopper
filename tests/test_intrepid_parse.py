import json
from decimal import Decimal

import pytest

from region_hopper.adapters.intrepid import (
    parse_departure,
    parse_trip_url,
    quote_for,
    regional_url,
    select_upcoming,
)
from region_hopper.adapters.intrepid import LocaleSpec
from region_hopper.nuxt import parse_trip_html

US_URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"


def test_parse_trip_url():
    ref = parse_trip_url(US_URL)
    assert ref.locale == "us"
    assert ref.product_id == 174262
    assert ref.slug == "uzbekistan/central-asia-five-stans-express-174262"
    assert ref.currency_segment is None
    regional = regional_url("au", ref.slug)
    assert regional == (
        "https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices"
    )


def test_currency_path_is_not_a_separate_product():
    ref = parse_trip_url(
        "https://www.intrepidtravel.com/us/aud/uzbekistan/central-asia-five-stans-express-174262"
    )
    assert ref.locale == "us"
    assert ref.currency_segment == "aud"
    assert ref.product_id == 174262


def test_unknown_host_is_rejected():
    with pytest.raises(Exception):
        parse_trip_url("https://example.com/us/uzbekistan/central-asia-five-stans-express-174262")


def test_may_17_list_price_matches_reference(fixtures):
    payload = json.loads((fixtures / "departures_us.json").read_text())
    parsed = parse_departure(payload["departures"]["2027-05-17"], fallback_date="2027-05-17")
    assert parsed["status"] == "ok"
    assert parsed["list_price"] == Decimal(9030)
    assert parsed["sale_price"] is None
    assert parsed["currency"] == "USD"
    assert parsed["end_date"] == "2027-06-09"
    assert parsed["departure_id"] == 2753838
    assert parsed["single_supplement"] == Decimal(1190)


def test_sold_out_room_price_is_not_promoted(fixtures):
    payload = json.loads((fixtures / "departures_us.json").read_text())
    raw = payload["departures"]["2027-05-07"]
    parsed = parse_departure(raw, fallback_date="2027-05-07")
    assert parsed["status"] == "unavailable"
    assert parsed["list_price"] is None
    assert parsed["sale_price"] is None
    assert "availability 0" in parsed["reason"]
    # The buried room amount must not become the compared price.
    assert parsed["list_price"] != Decimal(9270)


def test_sale_price_is_kept_separate():
    parsed = parse_departure(
        {
            "startDate": "2027-05-17",
            "endDate": "2027-06-09",
            "totalAvailability": 4,
            "lowestPrice": {
                "currencyCode": "USD",
                "price": 9000,
                "discountedPrice": 8000,
                "isHighlightPrice": True,
            },
            "styles": [],
        },
        fallback_date="2027-05-17",
    )
    assert parsed["list_price"] == Decimal(9000)
    assert parsed["sale_price"] == Decimal(8000)
    assert parsed["highlight"] is True


def test_select_upcoming_skips_dates_without_a_list_price(fixtures):
    payload = json.loads((fixtures / "departures_us.json").read_text())
    chosen = select_upcoming(payload, start="2027-05-01", end="2027-06-30", limit=5)
    assert chosen[0] == "2027-05-03"
    assert "2027-05-07" not in chosen
    assert len(chosen) == 5


def test_nuxt_page_facts_from_minimal_html():
    html = _html()
    facts = parse_trip_html(html)
    assert facts.error is None
    assert facts.product_code == "KFSS"
    assert facts.product_id == 174262
    assert facts.deposit == Decimal(400)
    assert facts.deposit_currency == "USD"
    assert facts.deposit_pay_in_full_days == 56
    assert facts.deposit_non_refundable is False
    assert facts.from_price == Decimal(8530)
    assert facts.from_price_date == "2027-06-04"
    assert facts.previous_season_product_id == 167781
    assert facts.inclusions_summary is not None
    assert "breakfasts" in facts.inclusions_summary


def test_quote_carries_regional_url():
    quote = quote_for(
        spec=LocaleSpec("au", "Australia", "AUD"),
        slug="uzbekistan/central-asia-five-stans-express-174262",
        departure="2027-05-17",
        payload={"departures": {}},
        facts=parse_trip_html("<html></html>"),
        region_error=None,
        page_error=None,
    )
    assert quote.status == "unavailable"
    assert quote.url.startswith("https://www.intrepidtravel.com/au/")
    assert "174262" in quote.url


def _html() -> str:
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
        {
            "currencyCode": 12,
            "value": 13,
            "originalValue": 13,
            "lowestPriceDate": 14,
        },
        {"meals": 15, "accommodations": 16},
        "<p>Prices include GST.</p>",
        {"productCode": 1, "productId": 2, "previousSeasonProductId": 17},
        {"currencyCode": 12, "value": 18},
        56,
        False,
        "USD",
        8530,
        "2027-06-04T00:00:00.000Z",
        ["23 breakfasts"],
        ["Hotel (17 nights)"],
        167781,
        400,
    ]
    return '<html><script id="__NUXT_DATA__">' + json.dumps(payload) + "</script></html>"
