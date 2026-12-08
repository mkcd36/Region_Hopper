"""Fixture paths for the 2026-12-08 Intrepid capture of trip 174262 (KFSS)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "intrepid"
TRIP_URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"
DEPARTURE = "2027-05-17"

# Published local prices for DEPARTURE in the captured responses.
REFERENCE_PRICES = {
    "us": (Decimal("9030"), "USD"),
    "ca": (Decimal("10860"), "CAD"),
    "uk": (Decimal("5745"), "GBP"),
    "au": (Decimal("10560"), "AUD"),
    "nz": (Decimal("13190"), "NZD"),
    "eu": (Decimal("6650"), "EUR"),
    "ch": (Decimal("6085"), "CHF"),
    "za": (Decimal("128360"), "ZAR"),
}


@pytest.fixture
def fx_table():
    from region_hopper.fx import parse_er_api, parse_frankfurter
    from region_hopper.models import FxTable

    primary = json.loads((FIXTURES / "er-api.json").read_text(), parse_float=Decimal)
    cross = json.loads((FIXTURES / "frankfurter.json").read_text(), parse_float=Decimal)
    timestamp, rates = parse_er_api(primary)
    cross_date, cross_rates = parse_frankfurter(cross)
    return FxTable(
        source="open.er-api.com",
        source_timestamp=timestamp,
        base="USD",
        rates=rates,
        cross_check_source="Frankfurter (ECB)",
        cross_check_date=cross_date,
        cross_check_rates=cross_rates,
    )
