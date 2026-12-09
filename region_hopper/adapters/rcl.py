"""Royal Caribbean regional cruise prices.

The site's search page loads prices from one public GraphQL endpoint:

    POST https://www.royalcaribbean.com/cruises/graph?country={AUS}&currency={AUD}

Verified 2026-12-08 (owner-approved market rule, same day):

* The market is selected the way the site's own regional URL does it: the query
  string ``country`` / ``currency`` on the price endpoint (the site redirects
  ``/aus/en/cruises`` to ``/aus/en/cruises?country=AUS&currency=AUD``) plus the
  headers its page JS sends for that URL market (``Brand``, ``Country``,
  ``Currency``, ``Language``, ``Office``, ``Content-Type``, ``Accept``,
  ``Apollographql-Client-Name``). The values come from each market's
  server-rendered ``locale`` config (``countryCode``, ``currencyCode``,
  ``officeCode``), never from the caller's location. Without the query string the
  response is the US / USD one whatever the headers say.
* No VPN, no IP header, no location cookie, no login, nothing under ``/booking/``
  or ``/room-selection/`` (robots.txt disallows both). Cookies the server sets
  are dropped after every call so nothing carries from one market to the next.
* Markets: the English-language sites whose itinerary page returned their own
  locale config on 2026-12-08: ``usa`` (site root), ``aus``, ``gbr``, ``sgp``.
  ``can/en`` and ``nzl/en`` return 200 but their locale config is the US one, so
  they are not markets of their own and are not requested.
* The query is the site's ``CruisesSearchResults`` query trimmed to the fields
  this tool reads. ``filters`` uses the site's own serialiser
  (``key:value|key:value``, keys sorted): ``nights:4~4|ship:SR``. The site has no
  itinerary-code filter; the code is matched in the response. Each result is a
  group (ship + nights + port); its ``sailings`` carry every sailing with
  ``stateroomClassPricing`` per class. The sailing's own ``itinerary.code`` can
  differ from the group's package code (SR04X058 group holds SR04X059 sailings),
  so a group "owns" a package code when its master code, any sailing code, or its
  link says so. A date filter would rewrite the group's code, so none is used.
* Gated discount fields (``originalAmount``, ``discountAmount``,
  ``isPromotionApplied``) are only returned when the site's client flag
  ``enableNewCasinoExperience`` is true. That flag is not the default page
  behaviour, so it is not sent and ``sale_price`` stays empty.

Comparability, enforced here:

* Same sailing: sail date plus the sailing id (``SR04X059_2027-02-07``). A market
  that publishes that date under a different id is unavailable, not compared.
* Same stateroom class in every market for the whole run (see ``choose_class``).
* One price basis: taxes and fees included. A sailing with
  ``taxesAndFeesIncluded: false`` gets its published ``taxesAndFees`` amount
  added and the row says so. If that amount is missing the row is unavailable.
* Prices are per person, double occupancy.

``product_id`` is a CRC-32 of the package code: Royal Caribbean codes are
alphanumeric and the site publishes no integer id, so this is a stable stand-in.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlsplit

import httpx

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
from region_hopper.money import MoneyError, format_amount, to_decimal

HOST = "https://www.royalcaribbean.com"
GRAPH_PATH = "/cruises/graph"
OPERATION = "CruisesSearchResults"
CLIENT_NAME = "rcg-cruise-search-client"
PAGE_SIZE = 30
PAGE_CAP = 4
BASIS = "per person, double occupancy, taxes and fees included"
# Lowest tier first: the tie-break when several classes are priced in every market.
CLASS_ORDER = ("INTERIOR", "OUTSIDE", "BALCONY", "DELUXE")

# Trimmed from the site's own CruisesSearchResults query. Only fields it already uses.
QUERY = """query CruisesSearchResults($filters: String, $qualifiers: String, $pagination: CruiseSearchPagination) {
  cruiseSearch(filters: $filters, qualifiers: $qualifiers, pagination: $pagination) {
    results {
      total
      cruises {
        id
        productViewLink
        masterSailing { itinerary { code name sailingNights totalNights ship { code name } } }
        sailings {
          id
          itinerary { code }
          sailDate
          startDate
          endDate
          taxesAndFees { value }
          taxesAndFeesIncluded
          stateroomClassPricing {
            price { value currency { code } }
            stateroomClass { id content { code } }
          }
        }
      }
    }
  }
}"""


@dataclass(frozen=True)
class Market:
    """One regional site. Values are that market's server-rendered ``locale`` config."""

    code: str  # short locale code shared across operators (us, uk, au, sg)
    name: str
    currency: str  # currencyCode
    country: str  # countryCode
    office: str  # officeCode
    prefix: str  # path prefix of the regional site ("" for the root)
    language: str = "en"


# Order is the display preference. ``us`` must be the US market.
MARKETS: tuple[Market, ...] = (
    Market("us", "United States", "USD", "USA", "MIA", ""),
    Market("uk", "United Kingdom", "GBP", "GBR", "LON", "/gbr/en"),
    Market("au", "Australia", "AUD", "AUS", "AUS", "/aus/en"),
    Market("sg", "Singapore", "SGD", "SGP", "SGP", "/sgp/en"),
)
MARKET_BY_CODE = {market.code: market for market in MARKETS}
MARKET_BY_PREFIX = {market.prefix: market for market in MARKETS}
LOCALES: tuple[LocaleSpec, ...] = tuple(LocaleSpec(m.code, m.name, m.currency) for m in MARKETS)

DEEP_LINK_NOTE = (
    "Link opens that market's itinerary page with sailDate and packageCode set, the "
    "same parameters the site's own search results use; the person picks the stateroom "
    "there. Prices are per person, double occupancy, taxes and fees included, for one "
    "stateroom class named in the title."
)

_URL_RE = re.compile(
    r"^https?://(?:www\.)?royalcaribbean\.com"
    r"(?P<prefix>/[a-z]{3}/[a-z]{2})?"
    r"/itinerary/(?P<slug>[^/?#]+)/?(?:\?(?P<query>[^#]*))?(?:#.*)?$",
    re.IGNORECASE,
)
# Ship (2 letters), nights (1 or 2 digits: SR04X058, WN4BH355), then the route.
_CODE_RE = re.compile(r"[A-Z]{2}\d{1,2}[A-Z][A-Z0-9]+")
_CODE_NIGHTS_RE = re.compile(r"[A-Z]{2}(\d{1,2})")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class RclError(AdapterError):
    """The itinerary URL or the source market could not be read. No price is implied."""


@dataclass(frozen=True)
class ItineraryRef:
    market: str
    slug: str
    code: str
    ship: str
    nights: int | None
    sail_date: str | None
    source_url: str

    @property
    def product_id(self) -> int:
        return zlib.crc32(self.code.encode("ascii")) & 0x7FFFFFFF


@dataclass(frozen=True)
class Price:
    value: Decimal
    currency: str


@dataclass(frozen=True)
class Sailing:
    id: str
    code: str
    sail_date: str
    end_date: str | None
    taxes: Decimal | None
    taxes_included: bool | None
    prices: dict[str, Price]  # stateroom class id -> published price


@dataclass(frozen=True)
class Group:
    id: str
    code: str  # master itinerary code
    name: str | None
    ship_name: str | None
    nights: int | None
    link_code: str | None
    sailings: tuple[Sailing, ...]

    def owns(self, code: str) -> bool:
        return code in {self.code, self.link_code} or any(item.code == code for item in self.sailings)


class RclAdapter:
    name = "royal-caribbean"

    def matches(self, url: str) -> bool:
        return _URL_RE.match(url.strip()) is not None

    def preview(self, url: str, client: PoliteClient) -> DeparturePreview:
        ref = parse_url(url)
        source = MARKET_BY_CODE[ref.market]
        payload, error = _load_market(client, source, build_filters(ref))
        if error or payload is None:
            raise RclError(f"{source.name} price request failed ({error}). No prices reported.")
        group = _owning_group(payload, ref.code, source)
        today = date.today().isoformat()
        listed: list[ListedDeparture] = []
        for sailing in group.sailings:
            if sailing.sail_date < today:
                continue
            amounts = [_amount(sailing, cls) for cls in sailing.prices]
            priced = [amount for amount in amounts if amount is not None]
            lowest = min(priced) if priced else None
            listed.append(
                ListedDeparture(
                    start_date=sailing.sail_date,
                    end_date=sailing.end_date or _end_from_nights(sailing.sail_date, group.nights),
                    list_price=lowest,
                    sale_price=None,
                    currency=source.currency if lowest is not None else None,
                    status="ok" if lowest is not None else "unavailable",
                )
            )
        listed.sort(key=lambda item: item.start_date)
        title = _title(group, ref.code)
        return DeparturePreview(
            product_name=f"{title} (menu price: lowest stateroom class, taxes and fees included)",
            product_code=ref.code,
            product_id=ref.product_id,
            locale=source.code,
            locale_name=source.name,
            currency=source.currency,
            departures=listed,
        )

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult:
        ref = parse_url(url)
        source = MARKET_BY_CODE[ref.market]
        filters = build_filters(ref)
        raw: dict[str, object] = {}
        errors: dict[str, str] = {}
        groups: dict[str, Group] = {}

        payload, error = _load_market(client, source, filters)
        if error or payload is None:
            raise RclError(f"{source.name} price request failed ({error}). No prices reported.")
        raw[source.code] = payload
        source_group = _owning_group(payload, ref.code, source)
        groups[source.code] = source_group

        if query.dates:
            dates = sorted(set(query.dates))
        else:
            dates = select_upcoming(
                source_group.sailings,
                start=query.start or date.today().isoformat(),
                end=query.end,
                limit=query.limit,
            )
            if not dates:
                raise RclError(
                    f"{source.name} lists no sailing of {ref.code} with a published price in that window. "
                    "No prices reported."
                )

        for market in MARKETS:
            if market.code == source.code:
                continue
            body, problem = _load_market(client, market, filters)
            if problem or body is None:
                errors[market.code] = f"price request failed: {problem}"
                continue
            raw[market.code] = body
            found = find_group(body, ref.code)
            if found is None:
                errors[market.code] = f"{ref.code} is not in this market's published list"
            else:
                groups[market.code] = found

        by_market = {code: {item.sail_date: item for item in group.sailings} for code, group in groups.items()}
        chosen = choose_class(by_market, dates)
        quotes: list[LocalQuote] = []
        for market in MARKETS:
            for day in dates:
                quotes.append(
                    quote_for(
                        market=market,
                        ref=ref,
                        day=day,
                        sailing=by_market.get(market.code, {}).get(day),
                        stateroom_class=chosen,
                        source_sailing=by_market.get(source.code, {}).get(day),
                        source_name=source.name,
                        market_error=errors.get(market.code),
                    )
                )

        title = _title(source_group, ref.code)
        name = f"{title} | {chosen} stateroom, {BASIS}" if chosen else f"{title} | no stateroom class priced"
        pages: dict[str, object] = {}
        for market in MARKETS:
            pages[market.code] = {
                "market": _market_dict(market),
                "request_url": _graph_url(market),
                "filters": filters,
                "stateroom_class": chosen,
                "group_id": groups[market.code].id if market.code in groups else None,
                "error": errors.get(market.code),
            }
        return FetchResult(
            operator=self.name,
            product_code=ref.code,
            product_id=ref.product_id,
            product_name=name,
            source_url=ref.source_url,
            source_locale=source.code,
            quotes=quotes,
            raw_departures=raw,
            raw_pages=pages,
            errors=errors,
            locales=LOCALES,
            deep_link_note=DEEP_LINK_NOTE,
            link_selects_departure=True,
        )


def parse_url(url: str) -> ItineraryRef:
    text = url.strip()
    match = _URL_RE.match(text)
    if not match:
        raise RclError(
            "URL is not a Royal Caribbean itinerary page. Expected "
            "https://www.royalcaribbean.com/[aus/en/]itinerary/...-{code}?sailDate=...&packageCode={code}"
        )
    prefix = (match.group("prefix") or "").lower()
    market = MARKET_BY_PREFIX.get(prefix)
    if market is None:
        known = ", ".join(m.prefix or "/" for m in MARKETS)
        raise RclError(f"market {prefix!r} is not one of the English-language sites this tool reads ({known})")
    slug = match.group("slug")
    params = parse_qs(match.group("query") or "")
    code = (params.get("packageCode") or [""])[0].strip().upper()
    if not code:
        tail = _CODE_RE.search(slug.rsplit("-", 1)[-1].upper())
        code = tail.group(0) if tail else ""
    if not _CODE_RE.fullmatch(code):
        raise RclError("could not read a package code (like SR04X058) from the URL. Add ?packageCode=...")
    sail_date = (params.get("sailDate") or [""])[0].strip() or None
    if sail_date is not None and not _DATE_RE.match(sail_date):
        raise RclError(f"sailDate {sail_date!r} is not YYYY-MM-DD")
    nights_match = re.match(r"(\d+)-night", slug, re.IGNORECASE)
    nights = int(nights_match.group(1)) if nights_match else int(_CODE_NIGHTS_RE.match(code).group(1))
    return ItineraryRef(
        market=market.code,
        slug=slug,
        code=code,
        ship=code[:2],
        nights=nights or None,
        sail_date=sail_date,
        source_url=text,
    )


def market_page_url(market: Market, ref: ItineraryRef, day: str) -> str:
    return f"{HOST}{market.prefix}/itinerary/{ref.slug}?sailDate={day}&packageCode={ref.code}"


def _graph_url(market: Market) -> str:
    return f"{HOST}{GRAPH_PATH}?country={market.country}&currency={market.currency}"


def market_headers(market: Market) -> dict[str, str]:
    """The headers the site's page JS sends for that URL market. Nothing about the caller."""
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Apollographql-Client-Name": CLIENT_NAME,
        "Brand": "R",
        "Country": market.country,
        "Currency": market.currency,
        "Language": market.language,
        "Office": market.office,
    }


def build_filters(ref: ItineraryRef) -> str:
    """The site's serialiser: ``key:value`` pairs, keys sorted, joined with ``|``."""
    parts = {"ship": ref.ship}
    if ref.nights:
        parts["nights"] = f"{ref.nights}~{ref.nights}"
    return "|".join(f"{key}:{parts[key]}" for key in sorted(parts))


def request_body(filters: str, skip: int = 0) -> dict:
    return {
        "operationName": OPERATION,
        "variables": {"filters": filters, "qualifiers": "", "pagination": {"count": PAGE_SIZE, "skip": skip}},
        "query": QUERY,
    }


def _results(body: object) -> dict | None:
    node: object = body
    for key in ("data", "cruiseSearch", "results"):
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) and isinstance(node.get("cruises"), list) else None


def _load_market(client: PoliteClient, market: Market, filters: str) -> tuple[dict | None, str | None]:
    """All result pages for one market as one payload (``cruises`` merged). No guessing on failure."""
    merged: dict | None = None
    skip = 0
    for _ in range(PAGE_CAP):
        try:
            response = _post(client, _graph_url(market), market_headers(market), request_body(filters, skip))
        except httpx.HTTPError as exc:
            return merged, f"request failed: {exc}"
        if response.status_code >= 400:
            return merged, f"HTTP {response.status_code}: {response.text[:200].replace(chr(10), ' ')}"
        try:
            body = response.json()
        except ValueError:
            return merged, "response was not JSON"
        results = _results(body)
        if results is None:
            detail = body.get("errors") if isinstance(body, dict) else None
            return merged, f"no cruiseSearch results in response{f' ({detail})' if detail else ''}"
        if merged is None:
            merged = body
        else:
            (_results(merged) or {})["cruises"].extend(results["cruises"])
        got = len((_results(merged) or {})["cruises"])
        total = results.get("total")
        if not results["cruises"] or not isinstance(total, int) or got >= total:
            break
        skip = got
    return merged, None


def _post(client: PoliteClient, url: str, headers: dict[str, str], body: dict) -> httpx.Response:
    # shortcut: PoliteClient has GET only; reuse its private delay here. Promote to a public
    # PoliteClient.post() when http_client.py may be edited.
    client._wait()
    try:
        response = client.client.post(url, headers=headers, json=body)
    except httpx.TransportError:
        client._wait()
        response = client.client.post(url, headers=headers, json=body)
    if response.status_code >= 500:
        client._wait()
        response = client.client.post(url, headers=headers, json=body)
    # Whatever the server set (bot-management cookies) must not carry into the next market.
    client.client.cookies.clear()
    return response


def parse_groups(payload: dict | None) -> list[Group]:
    results = _results(payload)
    groups: list[Group] = []
    for raw in (results or {}).get("cruises", []):
        if not isinstance(raw, dict):
            continue
        itinerary = (raw.get("masterSailing") or {}).get("itinerary") or {}
        ship = itinerary.get("ship") or {}
        link = raw.get("productViewLink") if isinstance(raw.get("productViewLink"), str) else ""
        link_code = (parse_qs(urlsplit(link).query).get("packageCode") or [None])[0]
        nights = itinerary.get("sailingNights")
        groups.append(
            Group(
                id=str(raw.get("id") or ""),
                code=str(itinerary.get("code") or ""),
                name=itinerary.get("name") if isinstance(itinerary.get("name"), str) else None,
                ship_name=ship.get("name") if isinstance(ship.get("name"), str) else None,
                nights=nights if isinstance(nights, int) else None,
                link_code=link_code,
                sailings=tuple(_parse_sailing(item) for item in raw.get("sailings") or [] if isinstance(item, dict)),
            )
        )
    return groups


def _parse_sailing(raw: dict) -> Sailing:
    prices: dict[str, Price] = {}
    for entry in raw.get("stateroomClassPricing") or []:
        if not isinstance(entry, dict):
            continue
        class_id = (entry.get("stateroomClass") or {}).get("id")
        price = entry.get("price") or {}
        value = _number(price.get("value"))
        currency = str((price.get("currency") or {}).get("code") or "").upper()
        if isinstance(class_id, str) and value is not None and currency:
            prices[class_id.upper()] = Price(value, currency)
    flag = raw.get("taxesAndFeesIncluded")
    end = raw.get("endDate")
    return Sailing(
        id=str(raw.get("id") or ""),
        code=str((raw.get("itinerary") or {}).get("code") or ""),
        sail_date=str(raw.get("sailDate") or "")[:10],
        end_date=end[:10] if isinstance(end, str) and end else None,
        taxes=_number((raw.get("taxesAndFees") or {}).get("value")),
        taxes_included=flag if isinstance(flag, bool) else None,
        prices=prices,
    )


def _number(value: object) -> Decimal | None:
    try:
        return to_decimal(value)
    except (MoneyError, InvalidOperation):
        return None


def find_group(payload: dict | None, code: str) -> Group | None:
    owners = [group for group in parse_groups(payload) if group.owns(code)]
    return owners[0] if owners else None


def _owning_group(payload: dict, code: str, market: Market) -> Group:
    group = find_group(payload, code)
    if group is None:
        raise RclError(f"{code} is not in the {market.name} site's published list. No prices reported.")
    return group


def select_upcoming(sailings: tuple[Sailing, ...], *, start: str | None, end: str | None, limit: int) -> list[str]:
    """Next sailings that publish a price in some stateroom class, sold-out dates skipped."""
    chosen: list[str] = []
    for sailing in sorted(sailings, key=lambda item: item.sail_date):
        if start and sailing.sail_date < start:
            continue
        if end and sailing.sail_date > end:
            continue
        if any(_amount(sailing, cls) is not None for cls in sailing.prices):
            chosen.append(sailing.sail_date)
        if len(chosen) >= limit:
            break
    return chosen


def _amount(sailing: Sailing, stateroom_class: str) -> Decimal | None:
    """Published price on the taxes-and-fees-included basis, or None when that cannot be shown."""
    price = sailing.prices.get(stateroom_class)
    if price is None:
        return None
    if sailing.taxes_included is True:
        return price.value
    if sailing.taxes_included is False and sailing.taxes is not None:
        return price.value + sailing.taxes
    return None


def choose_class(by_market: dict[str, dict[str, Sailing]], dates: list[str]) -> str | None:
    """One stateroom class for the whole run, whichever market the URL came from.

    The class priced in the most (market, sailing) pairs wins, so a class every
    compared market prices beats any other. Ties go to the lowest tier in
    ``CLASS_ORDER`` (interior first), not to a price: a price ranking would need
    FX and would change with the market the person pasted.
    """
    pairs = [sailing for days in by_market.values() for day, sailing in days.items() if day in dates]
    classes = {cls for sailing in pairs for cls in sailing.prices}
    if not classes:
        return None

    def key(cls: str) -> tuple:
        coverage = sum(1 for sailing in pairs if _amount(sailing, cls) is not None)
        order = CLASS_ORDER.index(cls) if cls in CLASS_ORDER else len(CLASS_ORDER)
        return (-coverage, order, cls)

    return min(classes, key=key)


def quote_for(
    *,
    market: Market,
    ref: ItineraryRef,
    day: str,
    sailing: Sailing | None,
    stateroom_class: str | None,
    source_sailing: Sailing | None,
    source_name: str,
    market_error: str | None,
) -> LocalQuote:
    def unavailable(reason: str, end: str | None = None) -> LocalQuote:
        return LocalQuote(
            locale=market.code,
            region_name=market.name,
            currency=market.currency,
            url=market_page_url(market, ref, day),
            start_date=day,
            end_date=end,
            status="unavailable",
            reason=reason,
        )

    if market_error:
        return unavailable(market_error)
    if sailing is None:
        return unavailable(f"no sailing of {ref.code} on {day} in this market's published list")
    end = sailing.end_date
    if source_sailing is not None and sailing.id != source_sailing.id:
        return unavailable(
            f"published here as {sailing.id}, but as {source_sailing.id} on the {source_name} site; "
            "different sailing, not compared",
            end,
        )
    if stateroom_class is None:
        return unavailable("no stateroom class price is published for this sailing", end)
    price = sailing.prices.get(stateroom_class)
    if price is None:
        return unavailable(f"stateroom class {stateroom_class} is not priced here, so it cannot be compared", end)
    if price.currency != market.currency:
        return unavailable(
            f"asked for the {market.currency} market but the response is priced in {price.currency}; not used", end
        )
    amount = _amount(sailing, stateroom_class)
    if amount is None:
        if sailing.taxes_included is None:
            return unavailable("taxesAndFeesIncluded is not published, so the price basis is unknown", end)
        return unavailable(
            "price excludes taxes and fees and no taxes and fees amount is published; not comparable", end
        )
    if sailing.taxes_included:
        taxes = f" ({format_amount(sailing.taxes)} {price.currency})" if sailing.taxes is not None else ""
        basis = f"published price includes taxes and fees{taxes}"
    else:
        basis = (
            f"published price {format_amount(price.value)} excludes taxes and fees; added the published "
            f"{format_amount(sailing.taxes)} {price.currency}"
        )
    return LocalQuote(
        locale=market.code,
        region_name=market.name,
        currency=market.currency,
        url=market_page_url(market, ref, day),
        start_date=day,
        end_date=end or _end_from_nights(day, ref.nights),
        status="ok",
        list_price=amount,
        inclusions_fingerprint=f"{stateroom_class}|{'included' if sailing.taxes_included else 'added'}",
        inclusions_summary=f"{stateroom_class} stateroom, {BASIS}; {basis}",
    )


def _end_from_nights(day: str, nights: int | None) -> str | None:
    if not nights:
        return None
    return (datetime.strptime(day, "%Y-%m-%d").date() + timedelta(days=nights)).isoformat()


def _title(group: Group, code: str) -> str:
    nights = f", {group.nights} nights" if group.nights else ""
    ship = f" on {group.ship_name}" if group.ship_name else ""
    return f"{group.name or code}{ship}{nights} ({code})"


def _market_dict(market: Market) -> dict:
    return {
        "code": market.code,
        "country": market.country,
        "currency": market.currency,
        "office": market.office,
        "language": market.language,
        "path": market.prefix or "/",
    }
