"""Command line: region-hopper <url> [--date] [--from] [--to] [--json] [--out]."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from region_hopper import __version__
from region_hopper.adapters import adapter_for
from region_hopper.errors import RegionHopperError
from region_hopper.http import DEFAULT_DELAY_SECONDS, PoliteClient
from region_hopper.models import DateQuery
from region_hopper.report import render_csv, render_markdown, report_json


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="region-hopper",
        description=(
            "Compare a tour's published regional prices and convert them to USD. "
            "With no date, the next 4 upcoming departures are used."
        ),
    )
    parser.add_argument("url", help="Trip URL, for example an Intrepid /us/.../trip-174262 page")
    parser.add_argument("--date", help="One departure start date, YYYY-MM-DD")
    parser.add_argument("--from", dest="start", help="Earliest departure start date, YYYY-MM-DD")
    parser.add_argument("--to", dest="end", help="Latest departure start date, YYYY-MM-DD")
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Upcoming departures when no date is given (default: 4). Also caps --from/--to.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print the JSON report to stdout. Markdown is still written under --out.",
    )
    parser.add_argument(
        "--out",
        default="out",
        help="Directory for comparison.md, comparison.csv, comparison.json, and raw.json",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Seconds to wait between requests (default: {DEFAULT_DELAY_SECONDS})",
    )
    parser.add_argument("--version", action="version", version=f"region-hopper {__version__}")
    args = parser.parse_args(argv)

    try:
        query = _query_from_args(args)
        adapter = adapter_for(args.url)
        with PoliteClient(delay_seconds=args.delay) as client:
            report, raw = adapter.run(args.url, query, client)
        _write_outputs(Path(args.out), report, raw)
        if args.as_json:
            json.dump(report_json(report), sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            sys.stdout.write(render_markdown(report))
    except RegionHopperError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 1
    return 0


def _query_from_args(args: argparse.Namespace) -> DateQuery:
    if args.limit is not None and args.limit < 1:
        raise RegionHopperError("--limit must be at least 1")
    if args.delay < 0:
        raise RegionHopperError("--delay cannot be negative")
    chosen = _parse_date(args.date, "--date")
    start = _parse_date(args.start, "--from")
    end = _parse_date(args.end, "--to")
    if chosen and (start or end):
        raise RegionHopperError("use either --date or --from/--to, not both")
    if chosen:
        start = end = chosen
    if start and end and start > end:
        raise RegionHopperError("--from is after --to")
    limit = args.limit
    if start is None and end is None and limit is None:
        limit = 4
    return DateQuery(start=start, end=end, limit=limit)


def _parse_date(value: str | None, flag: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RegionHopperError(f"{flag} must be YYYY-MM-DD") from exc


def _write_outputs(directory: Path, report, raw: dict) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "comparison.md").write_text(render_markdown(report), encoding="utf-8")
    (directory / "comparison.csv").write_text(render_csv(report), encoding="utf-8")
    (directory / "comparison.json").write_text(
        json.dumps(report_json(report), indent=2) + "\n", encoding="utf-8"
    )
    (directory / "raw.json").write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {directory.resolve()}", file=sys.stderr)
