"""Command line. ``region-hopper <url> [--date] [--from] [--to] [--json] [--out]``."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from region_hopper import __version__
from region_hopper.adapters import adapter_for
from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.intrepid import IntrepidError
from region_hopper.compare import build_comparison
from region_hopper.fx import FxError, load_fx
from region_hopper.http_client import PoliteClient
from region_hopper.report import render_csv, render_json, render_markdown


class UsageError(Exception):
    pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="region-hopper",
        description=(
            "Compare one tour's published price across a operator's regional websites "
            "and convert each price to USD. Intrepid Travel is the supported operator."
        ),
    )
    parser.add_argument("url", help="Trip page URL, including the region code (for example /us/...).")
    parser.add_argument("--date", help="One departure start date, YYYY-MM-DD.")
    parser.add_argument("--from", dest="date_from", help="First departure date to include, YYYY-MM-DD.")
    parser.add_argument("--to", dest="date_to", help="Last departure date to include, YYYY-MM-DD.")
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="How many upcoming priced departures to take when no date is given (default 5).",
    )
    parser.add_argument("--json", action="store_true", help="Print the JSON result instead of the markdown table.")
    parser.add_argument(
        "--out",
        default="region-hopper-out",
        help="Directory for report.md, report.csv, result.json, and raw JSON (default: ./region-hopper-out).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Seconds to wait between HTTP requests (default 0.5).",
    )
    parser.add_argument("--version", action="version", version=f"region-hopper {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        query = _query_from_args(args)
        adapter = adapter_for(args.url)
    except (UsageError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    out = Path(args.out)
    try:
        with PoliteClient(delay_seconds=args.delay) as http:
            try:
                fetched = adapter.fetch(args.url, query, http)
            except IntrepidError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            currencies = {quote.currency.upper() for quote in fetched.quotes if quote.currency}
            currencies.update(
                quote.deposit_currency.upper()
                for quote in fetched.quotes
                if quote.deposit_currency
            )
            try:
                fx = load_fx(http.client, currencies)
            except FxError as exc:
                print(str(exc), file=sys.stderr)
                print("Local prices were fetched but are not converted. Raw JSON is still saved.", file=sys.stderr)
                _save_raw(out, fetched, fx=None)
                return 1
        comparison = build_comparison(fetched, fx)
        _save(out, comparison, fetched, fx)
    except Exception as exc:
        print(f"region-hopper failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        sys.stdout.write(render_json(comparison))
    else:
        sys.stdout.write(render_markdown(comparison))
    return 0


def _query_from_args(args: argparse.Namespace) -> DateQuery:
    if args.date and (args.date_from or args.date_to):
        raise UsageError("Pass either --date or --from/--to, not both.")
    if args.limit < 1:
        raise UsageError("--limit must be at least 1.")
    if args.date:
        _check_date(args.date, "--date")
        return DateQuery(dates=[args.date], start=args.date, end=args.date, limit=1)
    start = args.date_from
    end = args.date_to
    if start:
        _check_date(start, "--from")
    if end:
        _check_date(end, "--to")
    if start and end and start > end:
        raise UsageError("--from is after --to.")
    return DateQuery(dates=[], start=start, end=end, limit=args.limit)


def _check_date(value: str, flag: str) -> None:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise UsageError(f"{flag} must be YYYY-MM-DD.") from exc


def _save(out: Path, comparison, fetched, fx) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(render_markdown(comparison), encoding="utf-8")
    (out / "report.csv").write_text(render_csv(comparison), encoding="utf-8")
    (out / "result.json").write_text(render_json(comparison), encoding="utf-8")
    _save_raw(out, fetched, fx)


def _save_raw(out: Path, fetched, fx) -> None:
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    for locale, payload in fetched.raw_departures.items():
        _write_json(raw / f"departures-{locale}.json", payload)
    for locale, payload in fetched.raw_pages.items():
        _write_json(raw / f"page-{locale}.json", payload)
    if fetched.errors:
        _write_json(raw / "errors.json", fetched.errors)
    if fx is not None:
        if fx.primary_payload is not None:
            _write_json(raw / "fx-primary.json", fx.primary_payload)
        if fx.crosscheck_payload is not None:
            _write_json(raw / "fx-crosscheck.json", fx.crosscheck_payload)


def _write_json(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
