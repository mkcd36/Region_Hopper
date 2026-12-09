"""Step-by-step prompts. The comparison itself is the same code as the flags."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from region_hopper.adapters.base import DateQuery
from region_hopper.adapters.base import AdapterError, DeparturePreview, ListedDeparture
from region_hopper.money import format_amount

SHOW_LIMIT = 15
NEAREST = 3
_DATE = r"(\d{4}-\d{2}-\d{2})"
_RANGE_RE = re.compile(rf"^(?:from\s+)?{_DATE}\s*(?:to|\.\.|-)\s*{_DATE}$", re.IGNORECASE)
_ONE_RE = re.compile(rf"^{_DATE}$")
_NUM_RE = re.compile(r"^(\d+)$")
_QUIT = {"q", "quit", "exit"}
_ANOTHER_DATE = {"1", "date", "another", "another date", "same", "same trip"}
_ANOTHER_TRIP = {"2", "trip", "new", "different", "different trip"}
_QUIT_MENU = {"3", "q", "quit", "exit", "done"}

URL_HINT = (
    "Paste a trip link from Intrepid, Exodus, Contiki, Trafalgar or Royal Caribbean, like "
    "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262"
)


@dataclass(frozen=True)
class Choice:
    """A resolved date selection, or a message asking the person to try again."""

    dates: list[str] | None
    message: str = ""


def menu_items(departures: list[ListedDeparture], limit: int = SHOW_LIMIT) -> list[ListedDeparture]:
    """Prefer departures that publish a list price. Fall back to the raw list when none do."""
    priced = [item for item in departures if item.status == "ok" and item.list_price is not None]
    source = priced or list(departures)
    return source[:limit]


def interpret_choice(text: str, shown: list[ListedDeparture], catalog: list[ListedDeparture]) -> Choice:
    """Turn a typed answer into departure start dates, or a message when nothing matches."""
    raw = text.strip()
    lowered = raw.lower()
    if lowered in _QUIT:
        return Choice(dates=None, message="quit")
    if not raw:
        return Choice(dates=None, message="Type a number from the list, a start date like 2027-05-17, or a range.")

    number = _NUM_RE.match(raw)
    if number:
        index = int(number.group(1))
        if index < 1 or index > len(shown):
            return Choice(
                dates=None,
                message=f"The list is numbered 1 to {len(shown)}. Type one of those numbers, or type a date.",
            )
        return Choice(dates=[shown[index - 1].start_date])

    span = _RANGE_RE.match(lowered)
    if span:
        start, end = span.group(1), span.group(2)
        if not _real_date(start) or not _real_date(end):
            return Choice(dates=None, message="Those dates need to be real calendar dates, written YYYY-MM-DD.")
        if start > end:
            return Choice(dates=None, message="The first date is after the second. Try the earlier date first.")
        matched = [
            item.start_date
            for item in catalog
            if item.status == "ok" and item.list_price is not None and start <= item.start_date <= end
        ]
        if not matched:
            return Choice(dates=None, message=_nearby_message(start, shown, catalog, range_end=end))
        return Choice(dates=matched)

    one = _ONE_RE.match(raw)
    if one:
        day = one.group(1)
        if not _real_date(day):
            return Choice(dates=None, message=f"{day} is not a real calendar date. Use YYYY-MM-DD.")
        known = {item.start_date for item in catalog}
        if day in known:
            return Choice(dates=[day])
        return Choice(dates=None, message=_nearby_message(day, shown, catalog))

    return Choice(
        dates=None,
        message="I didn't understand that. Type a list number, a start date (YYYY-MM-DD), or a range (YYYY-MM-DD to YYYY-MM-DD).",
    )


def format_departure_line(item: ListedDeparture, number: int | None = None) -> str:
    when = item.start_date
    if item.end_date:
        when = f"{item.start_date} to {item.end_date}"
    if item.status == "ok" and item.list_price is not None:
        price = f"{format_amount(item.list_price)} {item.currency or ''}".strip()
        if item.sale_price is not None:
            price += f" (sale {format_amount(item.sale_price)} {item.currency or ''})".rstrip()
    else:
        price = "price not published"
    prefix = f"{number}. " if number is not None else "- "
    return f"{prefix}{when} - {price}"


def normalize_url(text: str) -> str:
    cleaned = text.strip()
    if cleaned.lower().startswith("www."):
        return "https://" + cleaned
    return cleaned


def session(
    *,
    load_preview: Callable[[str], DeparturePreview],
    run_comparison: Callable[[str, DateQuery], tuple[int, str]],
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    initial_url: str | None = None,
    initial_query: DateQuery | None = None,
    matches_url: Callable[[str], bool] | None = None,
) -> int:
    """Prompt for a trip and a departure, print the report, then ask what to do next."""
    output_fn("This compares a trip's published price across regions and converts each price to US dollars.")
    output_fn("You can type quit at any prompt to stop.")
    url = initial_url.strip() if initial_url else None
    pending = initial_query

    while True:
        if url is None:
            url = _ask_url(input_fn, output_fn, matches_url)
            if url is None:
                return 0
        try:
            preview = load_preview(url)
        except (AdapterError, OSError, ValueError) as exc:
            output_fn(f"I couldn't load that trip. {exc}")
            output_fn("Check the link and try again, or type quit.")
            url = None
            pending = None
            continue

        shown = menu_items(preview.departures)
        if not shown:
            output_fn("That trip has no upcoming departures in the dates I could load.")
            output_fn("Paste a different link, or type quit.")
            url = None
            pending = None
            continue

        show_menu = True
        while True:
            if pending is None:
                if show_menu:
                    _print_menu(output_fn, preview, shown)
                    show_menu = False
                answer = _read(input_fn, output_fn, "Type a number, a start date, or a range: ")
                if answer is None or answer.strip().lower() in _QUIT:
                    return 0
                choice = interpret_choice(answer, shown, preview.departures)
                if choice.message == "quit":
                    return 0
                if choice.dates is None:
                    output_fn(choice.message)
                    continue
                pending = DateQuery(
                    dates=list(choice.dates),
                    start=choice.dates[0],
                    end=choice.dates[-1],
                    limit=len(choice.dates),
                )

            output_fn("Comparing regions. This takes a moment.")
            _code, text = run_comparison(url, pending)
            pending = None
            output_fn(text)
            nxt = _ask_next(input_fn, output_fn)
            if nxt == "quit":
                return 0
            if nxt == "trip":
                url = None
                break
            show_menu = True


def _ask_url(
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    matches_url: Callable[[str], bool] | None,
) -> str | None:
    from region_hopper.adapters import adapter_for

    while True:
        answer = _read(input_fn, output_fn, "Paste the trip link (or type quit): ")
        if answer is None or answer.strip().lower() in _QUIT:
            return None
        url = normalize_url(answer)
        if not url:
            output_fn("Paste a trip link to begin.")
            continue
        checker = matches_url or (lambda candidate: _supported(candidate, adapter_for))
        if not checker(url):
            output_fn(f"That link isn't a trip page this tool can read. {URL_HINT}")
            continue
        return url


def _supported(url: str, adapter_for: Callable[[str], object]) -> bool:
    try:
        adapter_for(url)
    except ValueError:
        return False
    return True


def _print_menu(output_fn: Callable[[str], None], preview: DeparturePreview, shown: list[ListedDeparture]) -> None:
    name = preview.product_name or preview.product_code
    output_fn("")
    output_fn(f"Upcoming departures for {name} ({preview.product_code}).")
    output_fn(
        f"The price next to each date is the {preview.locale_name} list price ({preview.currency}). "
        "The full comparison still checks every region."
    )
    for index, item in enumerate(shown, start=1):
        output_fn(format_departure_line(item, index))
    hidden = sum(1 for item in preview.departures if item.status == "ok" and item.list_price is not None) - len(shown)
    if hidden > 0:
        output_fn(f"{hidden} later departures are not numbered. Type their start date if you want one of those.")
    output_fn("You can also type a start date (YYYY-MM-DD) or a range (YYYY-MM-DD to YYYY-MM-DD).")


def _ask_next(input_fn: Callable[[str], str], output_fn: Callable[[str], None]) -> str:
    output_fn("")
    output_fn("What next?")
    output_fn("1. Another departure on this same trip")
    output_fn("2. A different trip")
    output_fn("3. Quit")
    while True:
        answer = _read(input_fn, output_fn, "Type 1, 2, or 3: ")
        if answer is None:
            return "quit"
        lowered = answer.strip().lower()
        if lowered in _ANOTHER_DATE:
            return "date"
        if lowered in _ANOTHER_TRIP:
            return "trip"
        if lowered in _QUIT_MENU:
            return "quit"
        output_fn("Type 1 for another date, 2 for a different trip, or 3 to quit.")


def _nearby_message(
    day: str,
    shown: list[ListedDeparture],
    catalog: list[ListedDeparture],
    range_end: str | None = None,
) -> str:
    if not catalog:
        return "I don't have any departures loaded for this trip."
    target = datetime.strptime(day, "%Y-%m-%d")
    nearest = sorted(
        catalog,
        key=lambda item: abs((datetime.strptime(item.start_date, "%Y-%m-%d") - target).days),
    )[:NEAREST]
    numbers = {item.start_date: index for index, item in enumerate(shown, start=1)}
    if range_end:
        intro = f"No published departure starts between {day} and {range_end}."
    else:
        intro = f"No departure starts on {day}."
    lines = [intro, "Nearby departures:"]
    for item in nearest:
        lines.append(format_departure_line(item, numbers.get(item.start_date)))
    lines.append("Type one of those numbers or start dates, or try a different date.")
    return "\n".join(lines)


def _real_date(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _read(input_fn: Callable[[str], str], output_fn: Callable[[str], None], prompt: str) -> str | None:
    try:
        return input_fn(prompt)
    except EOFError:
        output_fn("")
        return None
