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
from region_hopper.report import render_csv, render_json, render_markdown, render_summary
from region_hopper.xlsx import write_xlsx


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
    parser.add_argument(
        "url",
        nargs="?",
        help="Trip page URL, including the region code (for example /us/...). Leave it out to be prompted.",
    )
    parser.add_argument(
        "-i",
        "--interactive",
        action="store_true",
        help="Ask for the trip link and departure in plain prompts. Also starts when you pass no arguments.",
    )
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
        help="Directory for the timestamped report-*.xlsx, report.md, report.csv, result.json, and raw JSON (default: ./region-hopper-out).",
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
    interactive = bool(args.interactive) or (
        args.url is None and not args.date and not args.date_from and not args.date_to
    )
    if args.url is None and not interactive:
        print(
            "Pass a trip URL, or run region-hopper with no arguments for step-by-step prompts.",
            file=sys.stderr,
        )
        return 2
    if interactive:
        try:
            preset = _preset_query(args)
        except UsageError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        args.interactive_session = True
        return run_interactive(args, preset)
    try:
        query = _query_from_args(args)
    except UsageError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    code, _markdown, shown = execute(args.url, query, args)
    if code != 0:
        print(shown, file=sys.stderr)
        return code
    sys.stdout.write(shown)
    return 0


def run_interactive(args: argparse.Namespace, preset: DateQuery | None) -> int:
    from region_hopper.adapters.intrepid import preview_departures
    from region_hopper.interactive import session

    def load_preview(url: str):
        with PoliteClient(delay_seconds=args.delay) as http:
            return preview_departures(url, http)

    def run_comparison(url: str, query: DateQuery) -> tuple[int, str]:
        code, _markdown, shown = execute(url, query, args)
        return code, shown

    return session(
        load_preview=load_preview,
        run_comparison=run_comparison,
        input_fn=input,
        output_fn=print,
        initial_url=args.url,
        initial_query=preset,
    )


def execute(url: str, query: DateQuery, args: argparse.Namespace) -> tuple[int, str, str]:
    """Run one comparison. Returns (code, markdown, text for the terminal or error)."""
    out = Path(args.out)
    try:
        adapter = adapter_for(url)
    except ValueError as exc:
        return 2, "", str(exc)
    try:
        with PoliteClient(delay_seconds=args.delay) as http:
            try:
                fetched = adapter.fetch(url, query, http)
            except IntrepidError as exc:
                return 1, "", str(exc)
            currencies = {quote.currency.upper() for quote in fetched.quotes if quote.currency}
            currencies.update(
                quote.deposit_currency.upper() for quote in fetched.quotes if quote.deposit_currency
            )
            try:
                fx = load_fx(http.client, currencies)
            except FxError as exc:
                _save_raw(out, fetched, fx=None)
                message = (
                    f"{exc}\nLocal prices were fetched but are not converted. Raw JSON is still saved."
                )
                return 1, "", message
        comparison = build_comparison(fetched, fx)
        xlsx_path = _save(out, comparison, fetched, fx)
    except Exception as exc:
        return 1, "", f"region-hopper failed: {exc}"
    markdown = render_markdown(comparison)
    if args.json and not getattr(args, "interactive_session", False):
        shown = render_json(comparison)
    else:
        shown = render_summary(comparison, str(out), xlsx_path)
    return 0, markdown, shown


def _preset_query(args: argparse.Namespace) -> DateQuery | None:
    if not args.date and not args.date_from and not args.date_to:
        return None
    return _query_from_args(args)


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


def _save(out: Path, comparison, fetched, fx) -> Path | None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(render_markdown(comparison), encoding="utf-8")
    (out / "report.csv").write_text(render_csv(comparison), encoding="utf-8")
    (out / "result.json").write_text(render_json(comparison), encoding="utf-8")
    _save_raw(out, fetched, fx)
    path = out / xlsx_name(comparison.product_code)
    try:
        write_xlsx(comparison, path)
    except OSError as exc:
        print(f"Could not write {path}: {exc}", file=sys.stderr)
        return None
    return path


def xlsx_name(product_code: str, now: datetime | None = None) -> str:
    """Timestamped so each run keeps its own workbook, e.g. report-EEPJ-2026-12-08_193215.xlsx."""
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    code = "".join(ch for ch in product_code if ch.isalnum()) or "trip"
    return f"report-{code}-{stamp}.xlsx"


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
