"""Exodus Travels regional prices.

Exodus runs one WordPress site per region. Each trip page lists every departure
in the server-rendered HTML as ``<li class="departure-v2" data-...>``, so one GET
per regional page is enough. No API, cookie, or header is involved.

Verified 2026-12-08 on Kilimanjaro Climb - Lemosho Route (code TYR):

* Regional sites (same trip path on each)::

      uk  https://www.exodus.co.uk/trips/{path}                 GBP
      us  https://www.exodustravels.com/us/trips/{path}         USD
      ca  https://www.exodustravels.com/ca/trips/{path}         CAD
      au  https://www.exodustravels.com/au/trips/{path}         GBP (same list as UK)
      nz  https://www.exodustravels.com/nz/trips/{path}         GBP (same list as UK)
      en  https://www.exodustravels.com/trips/{path}            USD (rest of world)

  The path is ``{destination}-holidays/{activity}/{slug}/{code}``. An old path
  (``africa-holidays/walking-trekking/...``) redirects to the current one inside
  the same region; that is fine. A redirect to another region, a 404, or a page
  with no departure list makes that region's quotes ``unavailable``.
* ``data-price`` is the payable price. When ``data-has-offer`` is ``true``,
  ``data-old-price`` is the list price and ``data-price`` the sale price.
* ``data-currency-symbol`` is ``USD``, ``CAD`` or ``£``. The quote currency is
  read from the row, not assumed from the region.
* The single supplement and the deposit are row text. They are parsed only when
  the wording matches a known pattern; otherwise they stay ``None``.
* Rows say ``(excl. flights)``. Sale rows drop that suffix, but the trip sidebar
  says "Excluding Flights". When neither says so, the quote carries a note.
* ``<section id="dates-prices">`` is the dates block; the link scrolls there and
  does not select a departure.
* ``product_id`` is the WordPress post id from the ``postid-N`` body class
  (84166 for TYR on every region). If it is missing a stable CRC32 of the trip
  code is used instead, so the id is the same on every run.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urlsplit

from region_hopper.adapters.base import (
    AdapterError,
    DateQuery,
    DeparturePreview,
    FetchResult,
    ListedDeparture,
    LocaleSpec,
)
from region_hopper.http_client import PoliteClient
from region_hopper.models import LocalQuote

UK_HOST = "exodus.co.uk"
COM_HOST = "exodustravels.com"
DATES_ANCHOR = "dates-prices"
DEEP_LINK_NOTE = (
    "Link opens the regional Exodus trip page at #dates-prices. It does not preselect "
    "the departure. Pick the departure date in the Dates & prices list."
)

# Order is the display preference (and the US baseline comes first).
LOCALES: tuple[LocaleSpec, ...] = (
    LocaleSpec("us", "United States", "USD"),
    LocaleSpec("uk", "United Kingdom", "GBP"),
    LocaleSpec("ca", "Canada", "CAD"),
    LocaleSpec("au", "Australia", "GBP"),
    LocaleSpec("nz", "New Zealand", "GBP"),
    LocaleSpec("en", "Rest of world", "USD"),
)
LOCALE_BY_CODE = {item.code: item for item in LOCALES}
_COM_PREFIXES = {"us", "ca", "au", "nz"}

_CURRENCY_TOKENS = {
    "£": "GBP",
    "GBP": "GBP",
    "USD": "USD",
    "CAD": "CAD",
    "AUD": "AUD",
    "NZD": "NZD",
    "EUR": "EUR",
    "€": "EUR",
}
_TOKEN = r"(£|€|[A-Z]{3})"
_AMOUNT = r"(\d[\d,]*(?:\.\d+)?)"
_SUPPLEMENT_RE = re.compile(rf"Single Supplement\s*\+\s*{_TOKEN}\s*{_AMOUNT}")
_DEPOSIT_RES = (
    re.compile(rf"Book today from just\s+{_TOKEN}\s*{_AMOUNT}"),
    re.compile(rf"Book with\s+{_TOKEN}\s*{_AMOUNT}\s+deposit"),
    re.compile(rf"{_TOKEN}\s*{_AMOUNT}\s+deposit"),
)
_SPACES_RE = re.compile(r"Only\s+(\d+)\s+spaces?\s+left", re.IGNORECASE)
_ROW_FLIGHTS_RE = re.compile(r"\((excl|incl)\.?\s+flights\)", re.IGNORECASE)
_PAGE_FLIGHTS_RE = re.compile(r"\b(Excluding|Including)\s+Flights\b", re.IGNORECASE)
_POSTID_RE = re.compile(r"\bpostid-(\d+)\b")
_CODE_RE = re.compile(r"^[A-Za-z0-9]{2,8}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ExodusError(AdapterError):
    """The trip URL or the product identity could not be read. No price is implied."""


@dataclass(frozen=True)
class TripRef:
    locale: str
    path: str  # e.g. africa-holidays/walking-trekking/kilimanjaro-climb-lemosho-route/tyr
    code: str  # e.g. TYR
    source_url: str


@dataclass
class Row:
    """One departure row exactly as the page publishes it."""

    start_date: str
    end_date: str | None
    available: bool
    has_offer: bool
    price: Decimal | None
    old_price: Decimal | None
    currency: str | None
    departure_code: str | None
    single_supplement: Decimal | None
    single_supplement_currency: str | None
    deposit: Decimal | None
    deposit_currency: str | None
    spaces_left: int | None
    on_request: bool
    flights: str | None  # "excluded", "included", or None when the row does not say
    text: str

    def list_price_key(self) -> tuple:
        return (self.price, self.old_price if self.has_offer else None, self.currency)


@dataclass
class PageFacts:
    final_url: str = ""
    product_name: str | None = None
    post_id: int | None = None
    page_flights: str | None = None
    rows: list[Row] = field(default_factory=list)
    error: str | None = None


class ExodusAdapter:
    name = "exodus"

    def matches(self, url: str) -> bool:
        try:
            parse_trip_url(url)
        except ExodusError:
            return False
        return True

    def preview(self, url: str, client: PoliteClient) -> DeparturePreview:
        ref = parse_trip_url(url)
        facts = _load_page(client, ref.locale, ref.path, ref.code)
        if facts.error:
            raise ExodusError(f"could not read the trip from {regional_url(ref.locale, ref.path)} ({facts.error}).")
        today = date.today().isoformat()
        departures = [
            ListedDeparture(
                start_date=row.start_date,
                end_date=row.end_date,
                list_price=_list_price(row) if _priced(row) else None,
                sale_price=_sale_price(row) if _priced(row) else None,
                currency=row.currency,
                status="ok" if _priced(row) else "unavailable",
            )
            for row in facts.rows
            if row.start_date >= today
        ]
        spec = LOCALE_BY_CODE[ref.locale]
        return DeparturePreview(
            product_name=facts.product_name,
            product_code=ref.code,
            product_id=_product_id(facts, ref.code),
            locale=ref.locale,
            locale_name=spec.name,
            currency=spec.currency,
            departures=departures,
        )

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult:
        ref = parse_trip_url(url)
        pages: dict[str, PageFacts] = {ref.locale: _load_page(client, ref.locale, ref.path, ref.code)}
        source = pages[ref.locale]
        if source.error:
            raise ExodusError(
                f"could not read the Exodus trip from {regional_url(ref.locale, ref.path)} ({source.error}). "
                "No prices were requested."
            )
        for spec in LOCALES:
            if spec.code not in pages:
                pages[spec.code] = _load_page(client, spec.code, ref.path, ref.code)

        if query.dates:
            dates = sorted(query.dates)
        else:
            dates = select_upcoming(source.rows, start=query.start or date.today().isoformat(), end=query.end, limit=query.limit)

        quotes = [
            quote_for(spec=spec, ref=ref, departure=day, facts=pages[spec.code])
            for spec in LOCALES
            for day in dates
        ]
        return FetchResult(
            operator=self.name,
            product_code=ref.code,
            product_id=_product_id(source, ref.code),
            product_name=source.product_name,
            source_url=ref.source_url,
            source_locale=ref.locale,
            quotes=quotes,
            raw_departures={code: _raw_rows(facts) for code, facts in pages.items() if not facts.error},
            raw_pages={code: _facts_dict(facts) for code, facts in pages.items()},
            errors={code: facts.error for code, facts in pages.items() if facts.error},
            locales=LOCALES,
            deep_link_note=DEEP_LINK_NOTE,
        )


def parse_trip_url(url: str) -> TripRef:
    """Accept any of the six regional forms. Returns the source locale and the shared trip path."""
    text = url.strip()
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    segments = [segment for segment in parts.path.split("/") if segment]
    if parts.scheme not in {"http", "https"} or host not in {UK_HOST, COM_HOST}:
        raise ExodusError(_BAD_URL)
    locale = "uk"
    if host == COM_HOST:
        locale = "en"
        if segments and segments[0].lower() in _COM_PREFIXES:
            locale = segments.pop(0).lower()
    if not segments or segments[0].lower() != "trips":
        raise ExodusError(_BAD_URL)
    trip = segments[1:]
    if len(trip) < 2 or not _CODE_RE.match(trip[-1]):
        raise ExodusError(
            "URL does not end in an Exodus trip code. Expected .../trips/{destination}-holidays/{activity}/{trip}/{code}"
        )
    return TripRef(locale=locale, path="/".join(trip), code=trip[-1].upper(), source_url=text)


_BAD_URL = (
    "URL is not an Exodus trip page. Expected https://www.exodus.co.uk/trips/... or "
    "https://www.exodustravels.com/[us|ca|au|nz/]trips/..."
)


def regional_base(locale: str, path: str) -> str:
    if locale == "uk":
        return f"https://www.{UK_HOST}/trips/{path}"
    if locale == "en":
        return f"https://www.{COM_HOST}/trips/{path}"
    return f"https://www.{COM_HOST}/{locale}/trips/{path}"


def regional_url(locale: str, path: str) -> str:
    return f"{regional_base(locale, path)}#{DATES_ANCHOR}"


def select_upcoming(rows: list[Row], *, start: str | None, end: str | None, limit: int) -> list[str]:
    """Next priced departures, one entry per start date. Unpriced or unavailable rows are skipped."""
    chosen: list[str] = []
    if limit <= 0:
        return chosen
    for row in sorted(rows, key=lambda item: item.start_date):
        if start and row.start_date < start:
            continue
        if end and row.start_date > end:
            continue
        if _priced(row) and row.start_date not in chosen:
            chosen.append(row.start_date)
            if len(chosen) >= limit:
                break
    return chosen


def quote_for(*, spec: LocaleSpec, ref: TripRef, departure: str, facts: PageFacts) -> LocalQuote:
    base = dict(
        locale=spec.code,
        region_name=spec.name,
        start_date=departure,
        end_date=None,
        page_error=None,
    )
    if facts.error:
        url = regional_url(spec.code, ref.path)
        return LocalQuote(currency=spec.currency, url=url, status="unavailable", reason=facts.error, **base)
    url = _row_url(facts, spec.code, ref.path)
    same_day = [item for item in facts.rows if item.start_date == departure]
    priced_rows = [item for item in same_day if _priced(item)]
    row = priced_rows[0] if priced_rows else (same_day[0] if same_day else None)
    if len({(item.list_price_key()) for item in priced_rows}) > 1:
        return LocalQuote(
            currency=priced_rows[0].currency or spec.currency,
            url=url,
            status="unavailable",
            reason=f"two departures on {departure} with different prices",
            **base,
        )
    if row is None:
        return LocalQuote(
            currency=spec.currency,
            url=url,
            status="unavailable",
            reason=f"departure {departure} is not in this region's published list",
            **{**base},
        )
    base["end_date"] = row.end_date
    if not row.available:
        reason = "departure is marked not available (no booking price published)"
        return LocalQuote(currency=row.currency or spec.currency, url=url, status="unavailable", reason=reason, **base)
    if not _priced(row):
        reason = "no price published for this departure (missing or unreadable data-price/currency)"
        return LocalQuote(currency=row.currency or spec.currency, url=url, status="unavailable", reason=reason, **base)

    flights = row.flights or facts.page_flights
    flights_text = {"excluded": "flights excluded", "included": "flights included"}.get(
        flights or "", "flights basis not stated on this page"
    )
    base["page_error"] = (
        None
        if flights is not None
        else "the row and page do not say whether flights are excluded, so the price may not match other regions"
    )
    deposit_currency = row.deposit_currency if row.deposit is not None else None
    return LocalQuote(
        currency=row.currency or spec.currency,
        url=url,
        status="ok",
        reason=None,
        list_price=_list_price(row),
        sale_price=_sale_price(row),
        single_supplement=row.single_supplement if row.single_supplement_currency == row.currency else None,
        availability=row.spaces_left,
        on_request=row.on_request,
        deposit=row.deposit,
        deposit_currency=deposit_currency,
        inclusions_fingerprint=flights or "unstated",
        inclusions_summary=flights_text,
        **base,
    )


def _row_url(facts: PageFacts, locale: str, path: str) -> str:
    """The page address that answered (so a renamed path still links), else the requested one."""
    final = facts.final_url
    if final and _region_of(final) == locale:
        return f"{final.split('#', 1)[0]}#{DATES_ANCHOR}"
    return regional_url(locale, path)


def _priced(row: Row) -> bool:
    return row.available and row.price is not None and row.price > 0 and row.currency is not None


def _list_price(row: Row) -> Decimal | None:
    if row.has_offer and row.old_price is not None and row.price is not None and row.old_price != row.price:
        return row.old_price
    return row.price


def _sale_price(row: Row) -> Decimal | None:
    if row.has_offer and row.old_price is not None and row.price is not None and row.old_price != row.price:
        return row.price
    return None


def _product_id(facts: PageFacts, code: str) -> int:
    if facts.post_id is not None:
        return facts.post_id
    return zlib.crc32(code.encode("utf-8"))


def _region_of(url: str) -> str | None:
    try:
        return parse_trip_url(url).locale
    except ExodusError:
        return None


def _load_page(client: PoliteClient, locale: str, path: str, code: str) -> PageFacts:
    url = regional_base(locale, path)
    try:
        response = client.get(url, accept="text/html")
    except Exception as exc:  # httpx transport failures are exceptional
        return PageFacts(error=f"trip page request failed: {exc}")
    final = str(response.url)
    if response.status_code >= 400:
        return PageFacts(final_url=final, error=f"trip page HTTP {response.status_code}")
    landed = _region_of(final)
    if landed != locale:
        return PageFacts(
            final_url=final,
            error=f"trip page redirected away from the {locale} site to {final}; not compared",
        )
    if not urlsplit(final).path.rstrip("/").lower().endswith("/" + code.lower()):
        return PageFacts(
            final_url=final,
            error=f"trip page redirected to a different trip ({final}); not compared",
        )
    facts = parse_trip_html(response.text)
    facts.final_url = final
    if not facts.rows and not facts.error:
        facts.error = "no departures listed on this region's trip page"
    return facts


def parse_trip_html(html: str) -> PageFacts:
    """Read the name, post id, and every departure row from a trip page. No network."""
    parser = _TripParser()
    parser.feed(html)
    parser.close()
    facts = PageFacts(product_name=parser.product_name())
    match = _POSTID_RE.search(parser.body_class)
    facts.post_id = int(match.group(1)) if match else None
    page_flights = _PAGE_FLIGHTS_RE.search(" ".join(parser.page_text))
    if page_flights:
        facts.page_flights = "excluded" if page_flights.group(1).lower() == "excluding" else "included"
    facts.rows = [row for row in (_row_from(attrs, text) for attrs, text in parser.rows) if row is not None]
    return facts


def _row_from(attrs: dict[str, str], text: str) -> Row | None:
    start = attrs.get("data-start-date", "")
    if not _DATE_RE.match(start):
        return None
    end = attrs.get("data-end-date")
    currency = _CURRENCY_TOKENS.get(attrs.get("data-currency-symbol", "").strip())
    supplement = _SUPPLEMENT_RE.search(text)
    deposit = None
    for pattern in _DEPOSIT_RES:
        deposit = pattern.search(text)
        if deposit:
            break
    flights_match = _ROW_FLIGHTS_RE.search(text)
    spaces = _SPACES_RE.search(text)
    return Row(
        start_date=start,
        end_date=end if end and _DATE_RE.match(end) else None,
        available=attrs.get("data-availability", "").lower() == "true",
        has_offer=attrs.get("data-has-offer", "").lower() == "true",
        price=_amount(attrs.get("data-price")),
        old_price=_amount(attrs.get("data-old-price")),
        currency=currency,
        departure_code=attrs.get("data-departure-code") or None,
        single_supplement=_amount(supplement.group(2)) if supplement else None,
        single_supplement_currency=_CURRENCY_TOKENS.get(supplement.group(1)) if supplement else None,
        deposit=_amount(deposit.group(2)) if deposit else None,
        deposit_currency=_CURRENCY_TOKENS.get(deposit.group(1)) if deposit else None,
        spaces_left=int(spaces.group(1)) if spaces else None,
        on_request="(on request)" in text.lower(),
        flights=(
            None
            if not flights_match
            else ("excluded" if flights_match.group(1).lower() == "excl" else "included")
        ),
        text=text,
    )


def _amount(value: str | None) -> Decimal | None:
    if value is None:
        return None
    cleaned = value.strip().replace(",", "")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


class _TripParser(HTMLParser):
    """Collects the h1, <title>, body class, and the text of each ``li.departure-v2``."""

    _SKIP = {"svg", "template", "script", "style", "tp-tooltip-content"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.h1 = ""
        self.body_class = ""
        self.page_text: list[str] = []
        self.rows: list[tuple[dict[str, str], str]] = []
        self._in_title = False
        self._in_h1 = False
        self._skip = 0
        self._li_depth = 0
        self._attrs: dict[str, str] = {}
        self._chunks: list[str] = []

    def product_name(self) -> str | None:
        name = " ".join(self.h1.split())
        if name:
            return name
        title = " ".join(self.title.split())
        return title.split(" | ")[0].strip() or None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "body":
            self.body_class = values.get("class", "")
        elif tag == "title":
            self._in_title = True
        elif tag == "h1" and not self.h1:
            self._in_h1 = True
        if tag in self._SKIP:
            self._skip += 1
        if tag == "li":
            if self._li_depth:
                self._li_depth += 1
            elif "departure-v2" in values.get("class", "").split():
                self._li_depth = 1
                self._attrs = values
                self._chunks = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "h1":
            self._in_h1 = False
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        if tag == "li" and self._li_depth:
            self._li_depth -= 1
            if self._li_depth == 0:
                self.rows.append((self._attrs, " ".join(" ".join(self._chunks).split())))

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_h1:
            self.h1 += data
        if self._skip:
            return
        if self._li_depth:
            self._chunks.append(data)
        elif data.strip():
            self.page_text.append(data.strip())


def _raw_rows(facts: PageFacts) -> list[dict]:
    return [
        {
            "start_date": row.start_date,
            "end_date": row.end_date,
            "available": row.available,
            "has_offer": row.has_offer,
            "price": _plain(row.price),
            "old_price": _plain(row.old_price),
            "currency": row.currency,
            "departure_code": row.departure_code,
            "single_supplement": _plain(row.single_supplement),
            "deposit": _plain(row.deposit),
            "text": row.text,
        }
        for row in facts.rows
    ]


def _facts_dict(facts: PageFacts) -> dict:
    return {
        "final_url": facts.final_url,
        "product_name": facts.product_name,
        "post_id": facts.post_id,
        "page_flights": facts.page_flights,
        "departure_rows": len(facts.rows),
        "error": facts.error,
    }


def _plain(value: Decimal | None) -> str | None:
    return format(value, "f") if isinstance(value, Decimal) else None
