"""Live smoke. Skipped unless REGION_HOPPER_LIVE=1.

This hits Intrepid's public trip page and departures endpoint plus the two FX
providers. It checks shape (a URL and a published price per region), not a
frozen fare, because prices move.
"""

import os

import pytest

from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.intrepid import IntrepidAdapter
from region_hopper.compare import build_comparison
from region_hopper.fx import load_fx
from region_hopper.http_client import PoliteClient

URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"


@pytest.mark.live
def test_five_stans_live_shape():
    if os.environ.get("REGION_HOPPER_LIVE") != "1":
        pytest.skip("live smoke; set REGION_HOPPER_LIVE=1 to request Intrepid and FX providers")
    with PoliteClient(delay_seconds=0.5) as http:
        fetched = IntrepidAdapter().fetch(URL, DateQuery(dates=["2027-05-17"]), http)
        currencies = {quote.currency.upper() for quote in fetched.quotes if quote.currency}
        fx = load_fx(http.client, currencies)
    comparison = build_comparison(fetched, fx)
    assert fetched.product_code == "KFSS"
    assert comparison.rows
    for row in comparison.rows:
        assert row.url.startswith("https://www.intrepidtravel.com/")
        assert "174262" in row.url
        assert row.departure_start == "2027-05-17"
    priced = [row for row in comparison.rows if row.usd is not None]
    assert priced, "expected at least one published price"
    assert any("us" in row.locales for row in comparison.rows)
    assert comparison.fx_source
    assert comparison.verdicts
