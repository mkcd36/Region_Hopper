"""Contiki and Trafalgar regional prices (The Travel Corporation brands, one platform).

Both sites are the same Next.js App Router application. A trip page is

    https://www.{brand}.com/{site-locale}/tours/{slug}

and the page itself carries every price it shows. There is no JSON endpoint here:
robots.txt disallows ``/api/*``, so this adapter makes one GET per locale to the trip
page and nothing else. It never requests ``bookings.contiki.com`` or a ``bookCTAUrl``.

How the page is read (verified 2026-12-08 on contiki.com ``european-discovery`` and
trafalgar.com ``best-of-italy``):

* The data sits in React Server Component chunks, ``self.__next_f.push([1,"..."])``.
  Each chunk is a JavaScript string literal. They are decoded and joined in order
  (``join_rsc_chunks``).
* The dates and prices table is one object ``{"totalDepartures":N,"departures":[...]}``.
  Each departure has ``startDate``, ``endDate``, ``status``, ``availability``,
  ``bookByPhone`` (null on some locales) and a ``pricing`` list, one block per room type.
* A pricing block has ``priceNumeric`` (the amount payable, already the sale price when
  the departure is discounted), ``priceOld`` (the list price as display text such as
  ``"$$3,485"``, null when not discounted) and ``priceBreakdown.bookCTAUrl``
  (``https://bookings.<brand>.com:443/{CH|TT}/{market}/{tourId}/{optionId}/{YYYYMMDD}?rooms=...``).
  The ``price`` display string is garbled (``"$$2,395"``) and is never used.
* The departure is keyed by the date in ``bookCTAUrl`` (``startDate`` when the URL is
  missing). ``tourId`` in the same URL is the product id.
* Currency comes from the JSON-LD ``tour-product-schema`` block (``priceCurrency``).

Which price is compared (a documented rule, not a guess):

* One room type per brand, the base per-person room: ``MULTI_SHARE`` (``rooms=1xMTS``)
  for Contiki, ``TWIN`` (``rooms=1xTWN``) for Trafalgar, which publishes no multi-share
  room. Other room types (single, triple) and single supplements are not compared.
* A departure can carry more than one block for the base room (the platform lists
  options such as 2656 and 2657 for the same date). The lowest ``priceNumeric`` among
  the open blocks wins. The raw record keeps the option id that was chosen.
* Only the departures in the table object are read. ``departureAggregations`` also
  holds other trip variants (for example the Paris-start 18-22 itinerary) and is ignored.
* A ``Closed`` (or sold-out, full, cancelled) departure is unavailable even though the
  page still carries an amount for it. That amount is not reported as a price.

Limits seen on 2026-12-08:

* The Trafalgar page serves the first 10 of 220 departures. Contiki served all 27 of 27.
  A date beyond what the page serves is unavailable with that count in the reason. The
  rest of the list loads through the site's own API, which this tool does not call.
* ``en-sg`` (Singapore) is priced in USD and matches ``en-us``. The comparison collapses
  it into the US row, so the tool does not assume it; it is observed per run.
* Locales that do not exist on either site (``en-ie``, ``en-in``) return 404 and are not
  in the list.

Never invented: a price the page does not state is unavailable with the reason.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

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

# Region Hopper code -> the locale segment in the site's URL. Both brands publish these
# eight (checked 2026-12-08). Order is the display preference: US first for the baseline.
LOCALES: tuple[LocaleSpec, ...] = (
    LocaleSpec("us", "United States", "USD"),
    LocaleSpec("uk", "United Kingdom", "GBP"),
    LocaleSpec("ca", "Canada", "CAD"),
    LocaleSpec("au", "Australia", "AUD"),
    LocaleSpec("nz", "New Zealand", "NZD"),
    LocaleSpec("eu", "Europe", "EUR"),
    LocaleSpec("za", "South Africa", "ZAR"),
    LocaleSpec("sg", "Singapore", "USD"),
)
LOCALE_BY_CODE = {item.code: item for item in LOCALES}
SITE_LOCALE = {
    "us": "en-us",
    "uk": "en-gb",
    "ca": "en-ca",
    "au": "en-au",
    "nz": "en-nz",
    "eu": "en-eu",
    "za": "en-za",
    "sg": "en-sg",
}
CODE_BY_SITE_LOCALE = {value: key for key, value in SITE_LOCALE.items()}

# Statuses (lower case, "_" and "-" as spaces) where the page lists an amount but the
# departure cannot be booked. Whole words and phrases only: "Fully Guaranteed" is open.
_CLOSED_RE = re.compile(
    r"\b(?:closed|cancell?ed|unavailable|not available|sold|sold ?out|full|wait ?list(?:ed)?)\b"
)

# The chunk body is unrolled (normal*(special normal*)*) so an unterminated chunk fails in
# linear time instead of backtracking through nested quantifiers.
_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"([^"\\]*(?:\\.[^"\\]*)*)"\]\)')
_DEPARTURES_RE = re.compile(r'"totalDepartures":(\d+),"departures":\[')
_LD_RE = re.compile(r'<script[^>]*\bid="tour-product-schema"[^>]*>(.*?)</script>', re.S)
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


class TtcError(AdapterError):
    """The trip URL or the source page could not be read. No price is implied."""


@dataclass(frozen=True)
class Brand:
    name: str
    display: str
    domain: str
    booking_prefix: str
    base_room: str
    base_room_label: str

    @property
    def host(self) -> str:
        return f"https://www.{self.domain}"


CONTIKI = Brand("contiki", "Contiki", "contiki.com", "CH", "MULTI_SHARE", "multi-share room")
TRAFALGAR = Brand("trafalgar", "Trafalgar", "trafalgar.com", "TT", "TWIN", "twin room")


@dataclass(frozen=True)
class TripRef:
    locale: str
    site_locale: str
    slug: str
    source_url: str


@dataclass(frozen=True)
class PageDeparture:
    start_date: str
    end_date: str | None
    status: str
    reason: str | None
    list_price: Decimal | None
    sale_price: Decimal | None
    tour_id: int | None
    option_id: int | None
    room_type: str | None
    duration_days: int | None


@dataclass
class PageData:
    product_name: str | None = None
    currency: str | None = None
    tour_id: int | None = None
    departures: dict[str, PageDeparture] | None = None
    total: int | None = None
    error: str | None = None


def trip_url(brand: Brand, locale: str, slug: str) -> str:
    return f"{brand.host}/{SITE_LOCALE[locale]}/tours/{slug}"


def parse_trip_url(url: str, brand: Brand) -> TripRef:
    text = url.strip()
    domain = re.escape(brand.domain)
    if not re.match(rf"^https?://(?:www\.)?{domain}/", text, re.IGNORECASE):
        raise TtcError(f"URL is not a {brand.display} page. Expected {brand.host}/{{locale}}/tours/{{slug}}")
    match = re.match(
        rf"^https?://(?:www\.)?{domain}/(?P<site>[a-z]{{2}}-[a-z]{{2}})/tours/(?P<slug>[a-z0-9][a-z0-9-]*)/?(?:[?#].*)?$",
        text,
        re.IGNORECASE,
    )
    if not match:
        raise TtcError(
            f"URL is not a {brand.display} trip page. Expected {brand.host}/{{locale}}/tours/{{slug}} "
            "with nothing after the trip name."
        )
    site = match.group("site").lower()
    code = CODE_BY_SITE_LOCALE.get(site)
    if code is None:
        known = ", ".join(SITE_LOCALE.values())
        raise TtcError(f"locale {site!r} is not in {brand.display}'s published list ({known})")
    slug = match.group("slug").lower()
    return TripRef(locale=code, site_locale=site, slug=slug, source_url=text)


def join_rsc_chunks(html: str) -> str:
    """Decode every ``self.__next_f.push([1,"..."])`` chunk (a JS string literal) and join them."""
    parts: list[str] = []
    for match in _PUSH_RE.finditer(html):
        try:
            parts.append(json.loads('"' + match.group(1) + '"'))
        except ValueError:
            continue  # a chunk that does not decode is skipped, never patched up
    return "".join(parts)


def parse_page(html: str, brand: Brand) -> PageData:
    """Read the departures table, product name, currency and product id from a trip page."""
    text = join_rsc_chunks(html)
    match = _DEPARTURES_RE.search(text)
    if not match:
        return PageData(error="trip page has no departures table (the page layout may have changed)")
    try:
        raw, _ = json.JSONDecoder().raw_decode(text, match.end() - 1)
    except ValueError:
        return PageData(error="departures table on the trip page could not be decoded")
    if not isinstance(raw, list):
        return PageData(error="departures table on the trip page is not a list")
    name, currency = _product_facts(html)
    pick: dict[str, list[PageDeparture]] = {}
    tour_id: int | None = None
    for item in raw:
        if not isinstance(item, dict):
            continue
        for parsed in _departure_candidates(item, brand):
            pick.setdefault(parsed.start_date, []).append(parsed)
            if tour_id is None and parsed.tour_id is not None:
                tour_id = parsed.tour_id
            if name is None and isinstance(item.get("title"), str):
                name = item["title"]
    # The page's product is the first tour id in the table. A date whose blocks name another
    # tour id, or several, mixes variants, so it is not priced.
    departures = {day: _choose_for_tour(items, tour_id) for day, items in pick.items()}
    return PageData(
        product_name=name,
        currency=currency,
        tour_id=tour_id,
        departures=dict(sorted(departures.items())),
        total=int(match.group(1)),
    )


def _product_facts(html: str) -> tuple[str | None, str | None]:
    match = _LD_RE.search(html)
    if not match:
        return None, None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    name = data.get("name") if isinstance(data.get("name"), str) else None
    offers = data.get("offers")
    offers = offers if isinstance(offers, list) else [offers]
    found = {
        offer["priceCurrency"].strip().upper()
        for offer in offers
        if isinstance(offer, dict) and isinstance(offer.get("priceCurrency"), str)
    }
    found.discard("")
    # Offers that disagree on the currency leave it unpublished rather than picking one.
    return name, found.pop() if len(found) == 1 else None


def _departure_candidates(item: dict, brand: Brand) -> list[PageDeparture]:
    """One candidate per pricing block of the brand's base room. A departure with none yields
    a single unavailable record so the date is known but never priced."""
    blocks = [
        block
        for block in (item.get("pricing") or [])
        if isinstance(block, dict) and block.get("roomType") == brand.base_room
    ]
    closed = _closed_reason(item)
    end = item.get("endDate") if isinstance(item.get("endDate"), str) and _DAY_RE.match(item["endDate"]) else None
    duration = item.get("durationInDays") if isinstance(item.get("durationInDays"), int) else None
    start_fallback = item.get("startDate") if isinstance(item.get("startDate"), str) else None
    if start_fallback is not None:
        start_fallback = start_fallback[:10] if _DAY_RE.match(start_fallback) else None
    cta_re = re.compile(
        rf"/{brand.booking_prefix}/[A-Za-z-]+/(?P<tour>\d+)/(?P<option>\d+)/(?P<day>\d{{8}})(?:\?|$)"
    )
    out: list[PageDeparture] = []
    for block in blocks:
        breakdown = block.get("priceBreakdown") if isinstance(block.get("priceBreakdown"), dict) else {}
        cta = cta_re.search(str(breakdown.get("bookCTAUrl") or ""))
        if cta:
            day = cta.group("day")
            start = f"{day[:4]}-{day[4:6]}-{day[6:]}"
            tour_id, option_id = int(cta.group("tour")), int(cta.group("option"))
        else:
            start, tour_id, option_id = start_fallback, None, None
        if start is None:
            continue
        payable = _amount(block.get("priceNumeric"))
        if closed or payable is None:
            reason = closed or f"no {brand.base_room_label} price published for this departure"
            out.append(
                PageDeparture(start, end, "unavailable", reason, None, None, tour_id, option_id, brand.base_room, duration)
            )
            continue
        old = _display_amount(block.get("priceOld"), price=block.get("price"), payable=payable)
        if old is not None and old > payable:
            list_price, sale_price = old, payable
        else:
            list_price, sale_price = payable, None
        out.append(PageDeparture(start, end, "ok", None, list_price, sale_price, tour_id, option_id, brand.base_room, duration))
    if not out and start_fallback is not None:
        reason = closed or f"no {brand.base_room_label} price published for this departure"
        out.append(PageDeparture(start_fallback, end, "unavailable", reason, None, None, None, None, None, duration))
    return out


def _choose_for_tour(items: list[PageDeparture], tour_id: int | None) -> PageDeparture:
    ids = sorted({item.tour_id for item in items if item.tour_id is not None})
    if len(ids) > 1 or (ids and tour_id is not None and ids != [tour_id]):
        if len(ids) > 1:
            reason = f"this date lists more than one tour id ({', '.join(map(str, ids))}); not compared"
        else:
            reason = f"this date is listed under tour id {ids[0]}, not this page's tour id {tour_id}; not compared"
        first = items[0]
        return PageDeparture(
            first.start_date, first.end_date, "unavailable", reason, None, None, None, None, None, first.duration_days
        )
    return _choose(items)


def _choose(items: list[PageDeparture]) -> PageDeparture:
    """Duplicate rule: the lowest payable among open blocks; with none open, the first record."""
    open_items = [item for item in items if item.status == "ok"]
    if open_items:
        return min(open_items, key=lambda item: item.sale_price if item.sale_price is not None else item.list_price)
    return items[0]


def _closed_reason(item: dict) -> str | None:
    for key in ("availability", "status"):
        value = item.get(key)
        if isinstance(value, str):
            lowered = re.sub(r"[_-]+", " ", value.lower())
            if _CLOSED_RE.search(lowered):
                return f"departure is {value.lower()} on this site; the page publishes no bookable price"
    return None


def _amount(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = Decimal(str(value))
    return amount if amount > 0 else None


_NUMBER_TOKEN_RE = re.compile(r"\d+(?:[ .,]\d+)*")
_GROUP_RE = re.compile(r"\d{1,3}(?:G\d{3})*")
# (grouping separator, decimal separator). Spaces always group.
_CONVENTIONS = ((",", "."), (".", ","))


def _read_number(token: str, grouping: str, decimal: str) -> Decimal | None:
    """Read digits with the given separator roles, or None when the text does not fit them.
    The decimal part is one or two digits; groups are three digits."""
    text = token.replace(" ", "")
    whole, sep, fraction = text.partition(decimal)
    if sep and not re.fullmatch(r"\d{1,2}", fraction):
        return None
    if grouping in whole:
        if not _GROUP_RE.fullmatch(whole.replace(grouping, "G")):
            return None
        whole = whole.replace(grouping, "")
    if not whole.isdigit():
        return None
    return Decimal(f"{whole}.{fraction}" if sep else whole)


def _single_token(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    tokens = _NUMBER_TOKEN_RE.findall(re.sub(r"[  ']", " ", text))
    return tokens[0] if len(tokens) == 1 else None


def _page_convention(price: object, payable: Decimal | None) -> tuple[str, str] | None:
    """The separator roles this page uses, read from the payable amount's own display text:
    the one convention under which ``price`` reproduces ``priceNumeric``. None when unclear."""
    token = _single_token(price)
    if token is None or payable is None:
        return None
    fits = [conv for conv in _CONVENTIONS if _read_number(token, *conv) == payable]
    return fits[0] if len(fits) == 1 else None


def _display_amount(value: object, *, price: object = None, payable: Decimal | None = None) -> Decimal | None:
    """Read ``priceOld`` display text such as ``"$$3,485"`` or ``"R 87 100,00"``.

    The page's own format (from ``price`` against ``payable``) settles the separators when it
    can. Without it the text must be unambiguous: a comma before exactly three digits is
    taken as a thousands separator (the sites format as en-US), a single dot before exactly
    three digits (``"€3.485"``) could be thousands or decimals, so it is None. Anything else
    unreadable is None. A list price is never guessed.
    """
    token = _single_token(value)
    if token is None:
        return None
    convention = _page_convention(price, payable)
    if convention is not None:
        return _read_number(token, *convention)
    en = _read_number(token, *_CONVENTIONS[0])
    eu = _read_number(token, *_CONVENTIONS[1])
    if en is not None and eu is not None:
        return en if en == eu else None
    if en is not None:
        return en
    if eu is not None and not re.fullmatch(r"\d{1,3}\.\d{3}", token.replace(" ", "")):
        return eu
    return None


def select_upcoming(
    departures: dict[str, PageDeparture], *, start: str | None, end: str | None, limit: int
) -> list[str]:
    """Next priced departures on the source page. Closed or unpriced dates are skipped."""
    chosen: list[str] = []
    if limit <= 0:
        return chosen
    for day in sorted(departures):
        if start and day < start:
            continue
        if end and day > end:
            continue
        if departures[day].status == "ok":
            chosen.append(day)
        if len(chosen) >= limit:
            break
    return chosen


def listed_departures(page: PageData) -> list[ListedDeparture]:
    return [
        ListedDeparture(
            start_date=item.start_date,
            end_date=item.end_date,
            list_price=item.list_price,
            sale_price=item.sale_price,
            currency=page.currency,
            status=item.status,
        )
        for item in (page.departures or {}).values()
    ]


def listing_scope(page: PageData) -> str:
    """How much of the trip the page lists, e.g. ``"4 of 220 departures"``."""
    count = len(page.departures or {})
    if page.total is not None and page.total > count:
        return f"{count} of {page.total} departures"
    return f"{count} departures"


def quote_for(
    *,
    brand: Brand,
    spec: LocaleSpec,
    slug: str,
    departure: str,
    page: PageData | None,
    region_error: str | None,
) -> LocalQuote:
    base = dict(
        locale=spec.code,
        region_name=spec.name,
        url=trip_url(brand, spec.code, slug),
        start_date=departure,
    )
    if region_error or page is None or page.departures is None:
        # Nothing was read from the page, so the locale's listed currency is only a label.
        return LocalQuote(
            status="unavailable",
            reason=region_error or (page.error if page else None) or "no trip page",
            currency=spec.currency,
            end_date=None,
            **base,
        )
    if not page.currency:
        # No fallback to the locale's expected currency: an amount without a published
        # currency cannot be converted honestly.
        return LocalQuote(status="unavailable", reason="currency not published", currency="", end_date=None, **base)
    found = page.departures.get(departure)
    if found is None:
        return LocalQuote(
            status="unavailable",
            reason=f"departure {departure} is not among the {listing_scope(page)} this region's page lists",
            currency=page.currency,
            end_date=None,
            **base,
        )
    return LocalQuote(
        status=found.status,
        reason=found.reason,
        currency=page.currency,
        end_date=found.end_date,
        list_price=found.list_price,
        sale_price=found.sale_price,
        **base,
    )


class TtcAdapter:
    """One class, two registered instances: Contiki and Trafalgar."""

    def __init__(self, brand: Brand) -> None:
        self.brand = brand
        self.name = brand.name

    def matches(self, url: str) -> bool:
        return re.match(rf"^https?://(?:www\.)?{re.escape(self.brand.domain)}/", url.strip(), re.IGNORECASE) is not None

    def deep_link_note(self) -> str:
        return (
            f"Link opens the regional {self.brand.display} trip page and does not preselect the departure; "
            "pick the date in the dates list. Each price is the "
            f"{self.brand.base_room_label} amount the page lists for that departure (no single supplement "
            "or other room types). The sale price is used when the page shows one."
        )

    def preview(self, url: str, client: PoliteClient) -> DeparturePreview:
        ref = parse_trip_url(url, self.brand)
        page = self._load(client, ref.locale, ref.slug)
        if page.error or page.departures is None:
            raise TtcError(f"could not read {trip_url(self.brand, ref.locale, ref.slug)} ({page.error})")
        if page.tour_id is None:
            raise TtcError(f"could not read the {self.brand.display} product id from {ref.source_url}")
        if not page.currency:
            raise TtcError(f"currency not published on {trip_url(self.brand, ref.locale, ref.slug)}; no prices shown")
        today = _today()
        spec = LOCALE_BY_CODE[ref.locale]
        name = page.product_name
        if page.total is not None and page.total > len(page.departures):
            # Say how much of the trip the menu shows (e.g. 10 of 220 on Trafalgar).
            name = f"{name or ref.slug} (this region's page lists {listing_scope(page)})"
        return DeparturePreview(
            product_name=name,
            product_code=ref.slug,
            product_id=page.tour_id,
            locale=ref.locale,
            locale_name=spec.name,
            currency=page.currency,
            departures=[item for item in listed_departures(page) if item.start_date >= today],
        )

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult:
        if query.dates:
            query.dates = sorted(query.dates)
        ref = parse_trip_url(url, self.brand)
        source = self._load(client, ref.locale, ref.slug)
        if source.error or source.departures is None:
            raise TtcError(
                f"could not read {trip_url(self.brand, ref.locale, ref.slug)} ({source.error}). No prices were requested."
            )
        if source.tour_id is None:
            raise TtcError(
                f"could not read the {self.brand.display} product id from {ref.source_url}. No prices reported."
            )
        if query.dates:
            dates = list(query.dates)
        else:
            start = query.start or _today()
            dates = select_upcoming(source.departures, start=start, end=query.end, limit=query.limit)
            if not dates:
                window = f"from {start}" + (f" to {query.end}" if query.end else "")
                raise TtcError(
                    f"no priced departure {window} on the {ref.locale} page "
                    f"({listing_scope(source)} listed). No prices reported."
                )

        pages: dict[str, PageData] = {ref.locale: source}
        errors: dict[str, str] = {}
        for spec in LOCALES:
            if spec.code == ref.locale:
                continue
            page = self._load(client, spec.code, ref.slug)
            if page.error:
                errors[spec.code] = page.error
            elif page.tour_id is not None and page.tour_id != source.tour_id:
                errors[spec.code] = (
                    f"page product id {page.tour_id} does not match the source page's {source.tour_id}"
                )
            pages[spec.code] = page

        quotes = [
            quote_for(
                brand=self.brand,
                spec=spec,
                slug=ref.slug,
                departure=day,
                page=pages.get(spec.code),
                region_error=errors.get(spec.code),
            )
            for spec in LOCALES
            for day in dates
        ]
        raw_departures = {
            code: _raw_departures(page) for code, page in pages.items() if page.departures is not None and code not in errors
        }
        raw_pages = {
            code: {
                "url": trip_url(self.brand, code, ref.slug),
                "product_name": page.product_name,
                "product_id": page.tour_id,
                "currency": page.currency,
                "departures_listed": None if page.departures is None else len(page.departures),
                "departures_total": page.total,
                "base_room": self.brand.base_room,
                "error": errors.get(code) or page.error,
            }
            for code, page in pages.items()
        }
        return FetchResult(
            operator=self.name,
            product_code=ref.slug,
            product_id=source.tour_id,
            product_name=source.product_name,
            source_url=ref.source_url,
            source_locale=ref.locale,
            quotes=quotes,
            raw_departures=raw_departures,
            raw_pages=raw_pages,
            errors=errors,
            locales=LOCALES,
            deep_link_note=self.deep_link_note(),
        )

    def _load(self, client: PoliteClient, locale: str, slug: str) -> PageData:
        url = trip_url(self.brand, locale, slug)
        try:
            response = client.get(url, accept="text/html")
        except Exception as exc:  # httpx errors are exceptional transport failures
            return PageData(error=f"trip page request failed: {exc}")
        if response.status_code >= 400:
            return PageData(error=f"trip page HTTP {response.status_code} ({url})")
        expected = f"/{SITE_LOCALE[locale]}/tours/{slug}"
        if response.url.path.lower().rstrip("/") != expected:
            # A redirect to another region or trip would show that page's price under this one's name.
            return PageData(
                error=f"trip page redirected to {response.url} instead of {url}, so {locale} was not read"
            )
        return parse_page(response.text, self.brand)


def _today() -> str:
    return date.today().isoformat()


def _raw_departures(page: PageData) -> dict:
    return {
        "currency": page.currency,
        "total_departures": page.total,
        "departures": {
            day: {
                "start_date": item.start_date,
                "end_date": item.end_date,
                "status": item.status,
                "reason": item.reason,
                "room_type": item.room_type,
                "tour_id": item.tour_id,
                "option_id": item.option_id,
                "list_price": None if item.list_price is None else format(item.list_price, "f"),
                "sale_price": None if item.sale_price is None else format(item.sale_price, "f"),
            }
            for day, item in (page.departures or {}).items()
        },
    }


CONTIKI_ADAPTER = TtcAdapter(CONTIKI)
TRAFALGAR_ADAPTER = TtcAdapter(TRAFALGAR)
