"""FX conversion and the USD gap against the captured 2026-12-08 rates."""

from __future__ import annotations

import json
from decimal import Decimal

from region_hopper.fx import gap, nearest_dollar, parse_er_api, parse_frankfurter, to_usd

from tests.conftest import FIXTURES


def test_er_api_fixture_is_usd_base():
    payload = json.loads((FIXTURES / "er-api.json").read_text(), parse_float=Decimal)
    timestamp, rates = parse_er_api(payload)
    assert timestamp.startswith("Tue, 08 Dec 2026")
    assert rates["USD"] == Decimal("1")
    assert rates["AUD"] == Decimal("1.518667")


def test_frankfurter_fixture_is_usd_base():
    payload = json.loads((FIXTURES / "frankfurter.json").read_text(), parse_float=Decimal)
    day, rates = parse_frankfurter(payload)
    assert day == "2026-12-08"
    assert rates["EUR"] == Decimal("0.922")


def test_aud_reference_conversion_matches_published_gap(fx_table):
    usd = to_usd(Decimal("10560"), "AUD", fx_table.rates)
    diff, pct = gap(usd, Decimal("9030.00"))
    assert usd == Decimal("6953.47")
    assert nearest_dollar(usd) == Decimal("6953")
    assert diff == Decimal("-2076.53")
    assert pct == Decimal("-23.0")


def test_usd_amount_is_not_rescaled(fx_table):
    assert to_usd(Decimal("9030"), "USD", fx_table.rates) == Decimal("9030.00")


def test_missing_rate_is_an_error(fx_table):
    from region_hopper.fx import MissingRate
    import pytest

    with pytest.raises(MissingRate):
        to_usd(Decimal("10"), "XXX", fx_table.rates)
