"""Live smoke test. Skipped unless REGION_HOPPER_LIVE=1.

Prices move. This checks that a real run returns published numbers and does
not fill a failed region. It does not pin the 2026-12-08 reference fares.
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from region_hopper.adapters.intrepid import IntrepidAdapter
from region_hopper.http import PoliteClient
from region_hopper.models import DateQuery

pytestmark = pytest.mark.skipif(
    os.environ.get("REGION_HOPPER_LIVE") != "1",
    reason="set REGION_HOPPER_LIVE=1 to request Intrepid and the FX sources",
)

URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"


def test_live_five_stans_express_may_2027():
    query = DateQuery(start=date(2027, 5, 17), end=date(2027, 5, 17), today=date(2026, 12, 8))
    with PoliteClient() as client:
        report, raw = IntrepidAdapter().run(URL, query, client)
    ok = [row for row in report.rows if row.status == "ok"]
    assert len(ok) >= 5
    us = next(row for row in report.rows if "us" in row.locales)
    assert us.status == "ok"
    assert us.local_price is not None and us.local_price > 0
    assert us.usd is not None
    assert us.currency == "USD"
    for row in report.rows:
        if row.status != "ok":
            assert row.local_price is None
            assert row.usd is None
            assert row.reason
    assert report.verdicts
    assert raw["departures"]
    assert "currency_code" in report.api_behavior
