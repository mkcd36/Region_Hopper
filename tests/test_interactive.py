"""Interactive prompts, with scripted answers and a fake departures feed."""

import json
from decimal import Decimal

import httpx

from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.intrepid import departures_from_payload, preview_departures
from region_hopper.cli import main
from region_hopper.http_client import PoliteClient
from region_hopper.interactive import interpret_choice, menu_items, normalize_url, session

URL = "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"
OTHER = "https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262"


class Script:
    def __init__(self, lines: list[str]) -> None:
        self._lines = iter(lines)
        self.output: list[str] = []

    def ask(self, _prompt: str) -> str:
        try:
            return next(self._lines)
        except StopIteration as exc:
            raise EOFError from exc

    def say(self, text: str) -> None:
        self.output.append(text)

    def transcript(self) -> str:
        return "\n".join(self.output)


def _catalog(fixtures):
    payload = json.loads((fixtures / "departures_us.json").read_text())
    return departures_from_payload(payload)


def test_no_arguments_starts_prompts(monkeypatch):
    monkeypatch.setattr("region_hopper.cli.run_interactive", lambda args, preset: 0)
    assert main([]) == 0


def test_interactive_flag_can_carry_a_preset_date(monkeypatch):
    seen: dict = {}

    def fake(args, preset):
        seen["url"] = args.url
        seen["dates"] = None if preset is None else list(preset.dates)
        return 0

    monkeypatch.setattr("region_hopper.cli.run_interactive", fake)
    assert main(["-i", URL, "--date", "2027-05-17"]) == 0
    assert seen["url"] == URL
    assert seen["dates"] == ["2027-05-17"]


def test_url_and_date_stay_on_the_old_path(monkeypatch, capsys):
    def boom(*_args, **_kwargs):
        raise AssertionError("interactive mode should not start")

    def fake_execute(url, query, args):
        assert url == URL
        assert query.dates == ["2027-05-17"]
        assert query.limit == 1
        return 0, "# report", "# report"

    monkeypatch.setattr("region_hopper.cli.run_interactive", boom)
    monkeypatch.setattr("region_hopper.cli.execute", fake_execute)
    assert main([URL, "--date", "2027-05-17"]) == 0
    assert "report" in capsys.readouterr().out


def test_date_without_a_url_is_rejected(capsys):
    assert main(["--date", "2027-05-17"]) == 2
    assert "trip URL" in capsys.readouterr().err


def test_menu_lists_published_us_price_and_skips_hidden_prices(fixtures):
    catalog = _catalog(fixtures)
    shown = menu_items(catalog)
    assert shown[0].start_date == "2027-05-03"
    assert shown[0].list_price == Decimal(9390)
    assert all(item.list_price is not None for item in shown)
    assert "2027-05-07" not in {item.start_date for item in shown}
    may17 = next(item for item in shown if item.start_date == "2027-05-17")
    assert may17.list_price == Decimal(9030)
    assert may17.end_date == "2027-06-09"


def test_unknown_date_suggests_nearest_and_a_range_selects_priced_starts(fixtures):
    catalog = _catalog(fixtures)
    shown = menu_items(catalog)
    missed = interpret_choice("2027-05-18", shown, catalog)
    assert missed.dates is None
    assert "No departure starts on 2027-05-18" in missed.message
    assert "2027-05-17" in missed.message
    picked = interpret_choice("2027-05-17", shown, catalog)
    assert picked.dates == ["2027-05-17"]
    span = interpret_choice("2027-05-01 to 2027-05-18", shown, catalog)
    assert span.dates == ["2027-05-03", "2027-05-10", "2027-05-17"]
    assert normalize_url("www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262") == URL


def test_session_rejects_a_bad_link_then_compares_a_picked_date(fixtures):
    catalog = _catalog(fixtures)
    script = Script(
        [
            "https://example.com/not-a-trip",
            URL,
            "2027-05-18",
            "2027-05-17",
            "3",
        ]
    )
    queries: list[DateQuery] = []

    def load(url: str):
        assert url == URL
        from region_hopper.adapters.intrepid import DeparturePreview

        return DeparturePreview(
            product_name="Central Asia: Five Stans Express",
            product_code="KFSS",
            product_id=174262,
            locale="us",
            locale_name="United States",
            currency="USD",
            departures=catalog,
        )

    def compare(url: str, query: DateQuery):
        queries.append(query)
        return 0, "Cheapest for 2027-05-17: Australia at 6,953.47 USD.\nhttps://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices"

    assert session(load_preview=load, run_comparison=compare, input_fn=script.ask, output_fn=script.say) == 0
    assert queries[0].dates == ["2027-05-17"]
    text = script.transcript()
    assert "isn't a trip page" in text
    assert "9,030 USD" in text
    assert "2027-05-17 to 2027-06-09" in text
    assert "No departure starts on 2027-05-18" in text
    assert "Cheapest for 2027-05-17" in text
    assert "https://www.intrepidtravel.com/au/" in text


def test_session_can_switch_date_then_trip(fixtures):
    catalog = _catalog(fixtures)
    script = Script([URL, "1", "1", "2", "2", OTHER, "1", "3"])
    seen: list[tuple[str, str]] = []

    def load(url: str):
        from region_hopper.adapters.intrepid import DeparturePreview

        return DeparturePreview(
            product_name="Trip",
            product_code="KFSS",
            product_id=174262,
            locale="us" if "/us/" in url else "au",
            locale_name="United States" if "/us/" in url else "Australia",
            currency="USD" if "/us/" in url else "AUD",
            departures=catalog,
        )

    def compare(url: str, query: DateQuery):
        seen.append((url, query.dates[0]))
        return 0, f"Report for {query.dates[0]}"

    assert session(load_preview=load, run_comparison=compare, input_fn=script.ask, output_fn=script.say) == 0
    assert seen == [
        (URL, "2027-05-03"),
        (URL, "2027-05-10"),
        (OTHER, "2027-05-03"),
    ]


def test_preview_uses_the_public_departures_feed(fixtures):
    payload = json.loads((fixtures / "departures_us.json").read_text())
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("available-years-months-and-departures"):
            assert request.url.params["product_code"] == "KFSS"
            assert request.url.params["currency_code"] == "usd"
            assert request.url.params["locale_code"] == "us"
            return httpx.Response(200, json=payload)
        return httpx.Response(200, text=_page())

    client = PoliteClient(client=httpx.Client(transport=httpx.MockTransport(handler)), delay_seconds=0)
    preview = preview_departures(URL, client)
    assert preview.product_code == "KFSS"
    assert preview.currency == "USD"
    assert preview.departures[0].start_date == "2027-05-03"
    assert any(item.start_date == "2027-05-17" and item.list_price == Decimal(9030) for item in preview.departures)
    assert any(path.endswith("available-years-months-and-departures") for path in calls)


def _page() -> str:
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
        {"previousSeasonProductId": 16, "productCode": 1},
        {"currencyCode": 12, "value": 17},
        56,
        False,
        "USD",
        8530,
        "2027-06-04T00:00:00.000Z",
        ["23 breakfasts"],
        167781,
        400,
    ]
    return '<html><script id="__NUXT_DATA__">' + json.dumps(payload) + "</script></html>"
