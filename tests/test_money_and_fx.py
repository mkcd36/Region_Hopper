import json
from decimal import Decimal

import pytest

from region_hopper.fx import crosscheck_warnings, parse_er_api, parse_frankfurter
from region_hopper.money import MoneyError, gap_vs_base, to_usd

pytest.importorskip("region_hopper")


def test_aud_reference_conversion(fixtures):
    rates, updated = parse_er_api(json.loads((fixtures / "fx_erapi.json").read_text()))
    assert "2026" in updated
    usd = to_usd(Decimal(10560), "AUD", rates)
    assert usd == Decimal("6953.47")
    diff, pct = gap_vs_base(usd, Decimal(9030))
    assert diff == Decimal("-2076.53")
    assert pct == Decimal("-23.00")


def test_missing_rate_is_not_estimated():
    with pytest.raises(MoneyError):
        to_usd(Decimal(10), "AUD", {"USD": Decimal(1)})


def test_gap_is_blank_when_either_side_is_missing():
    assert gap_vs_base(None, Decimal(10)) == (None, None)
    assert gap_vs_base(Decimal(10), None) == (None, None)


def test_frankfurter_fixture_parses(fixtures):
    rates, updated = parse_frankfurter(json.loads((fixtures / "fx_frankfurter.json").read_text()))
    assert updated == "2026-12-08"
    assert rates["EUR"] == Decimal("0.922")
    assert rates["USD"] == Decimal(1)


def test_sample_fx_tables_agree_within_one_percent(fixtures):
    primary, _ = parse_er_api(json.loads((fixtures / "fx_erapi.json").read_text()))
    other, _ = parse_frankfurter(json.loads((fixtures / "fx_frankfurter.json").read_text()))
    notes = crosscheck_warnings(primary, other, {"AUD", "NZD", "GBP", "EUR", "CHF", "ZAR", "CAD"})
    assert notes == []


def test_crosscheck_warns_above_one_percent():
    notes = crosscheck_warnings(
        {"AUD": Decimal("1.00"), "USD": Decimal(1)},
        {"AUD": Decimal("1.02"), "USD": Decimal(1)},
        {"AUD"},
    )
    assert len(notes) == 1
    assert "AUD" in notes[0]
    assert "primary" in notes[0]
