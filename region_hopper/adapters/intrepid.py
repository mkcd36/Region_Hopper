"""Intrepid Travel regional prices.

The trip page is server-rendered Nuxt. Departures and list prices are loaded
from a public JSON endpoint the page itself calls:

    GET /api/product/available-years-months-and-departures

Verified 2026-12-08 against product 174262 (KFSS):

* The price follows ``currency_code``. ``locale_code=us`` with ``currency_code=aud``
  returns the Australia AUD amount; ``locale_code=au`` with ``currency_code=usd``
  returns the US USD amount. ``en`` matches ``us`` at USD. ``ie`` matches ``eu``
  at EUR. This tool still requests each published locale in that locale's own
  currency, then collapses locales whose published numbers match.
* ``product_code`` is required. It is not in the URL; it is read from the page.
* Omitting ``product_code`` returns HTTP 400. Previous-season ids are optional.
* ``end_date`` is inclusive.
* There is no query parameter that preselects a departure. ``startDate``,
  ``departureDate``, and ``departure`` leave the HTML unchanged. An optional
  ``/{locale}/{currency}/`` path segment redirects back to ``/{locale}/``.
  The page does have ``id="dates-and-prices"``. Links use that anchor and the
  departure date is named in the row.
* When ``totalAvailability`` is 0 the payload omits ``lowestPrice`` but may
  still include a room-option amount. That buried amount is not the list price
  and is not reported as one. The raw JSON is saved unchanged.
* The headline ``fromPriceDiscount`` date is not the same departure in every
  region (US 2027-06-04, AU 2027-08-11, CH 2027-06-09 on the day this was checked).

Locales and currencies were read from the site's locale config on 2026-12-08
(14 codes). Regions that share a currency often share a price list; that is
observed per run, not assumed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from region_hopper.adapters.base import DateQuery, FetchResult
from region_hopper.http_client import PoliteClient
from region_hopper.models import LocalQuote
from region_hopper.money import to_decimal
from region_hopper.nuxt import PageFacts, parse_trip_html

HOST = "https://www.intrepidtravel.com"
DEPARTURES_PATH = "/api/product/available-years-months-and-departures"
DATES_ANCHOR = "dates-and-prices"
# Checked live on 2026-12-08. None of these preselect a departure.
DEEP_LINK_NOTE = (
    "Link opens the regional trip page at #dates-and-prices and does not preselect "
    "the departure. Checked 2026-12-08: startDate, departureDate, departure id, and "
    "the optional /{currency}/ path (that path redirects to the locale URL). "
    "Pick the departure date in the dates list. The headline from-price is often a different date."
)

_URL_RE = re.compile(
    r"^https?://(?:www\.)?intrepidtravel\.com/"
    r"(?P<locale>[a-z]{2})/"
    r"(?:(?P<currency>aud|cad|chf|eur|gbp|nzd|usd|zar)/)?"
    r"(?P<slug>[^?#]+?)/?$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LocaleSpec:
    code: str
    name: str
    currency: str


# Order is the display preference when choosing a representative for a shared price list.
LOCALES: tuple[LocaleSpec, ...] = (
    LocaleSpec("us", "United States", "USD"),
    LocaleSpec("ca", "Canada", "CAD"),
    LocaleSpec("uk", "United Kingdom", "GBP"),
    LocaleSpec("au", "Australia", "AUD"),
    LocaleSpec("nz", "New Zealand", "NZD"),
    LocaleSpec("eu", "Europe", "EUR"),
    LocaleSpec("ch", "Switzerland", "CHF"),
    LocaleSpec("za", "South Africa", "ZAR"),
    LocaleSpec("ie", "Ireland", "EUR"),
    LocaleSpec("be", "Belgium", "EUR"),
    LocaleSpec("nl", "Netherlands", "EUR"),
    LocaleSpec("de", "Germany", "EUR"),
    LocaleSpec("mt", "Malta", "EUR"),
    LocaleSpec("en", "Global (en)", "USD"),
)
LOCALE_BY_CODE = {item.code: item for item in LOCALES}


class IntrepidError(Exception):
    """The trip URL or the product identity could not be read. No price is implied."""


@dataclass(frozen=True)
class TripRef:
    locale: str
    slug: str
    product_id: int
    source_url: str
    currency_segment: str | None


@dataclass(frozen=True)
class ListedDeparture:
    """One published departure on the site the user opened. Prices are that site's currency."""

    start_date: str
    end_date: str | None
    list_price: Decimal | None
    sale_price: Decimal | None
    currency: str | None
    status: str


@dataclass(frozen=True)
class DeparturePreview:
    product_name: str | None
    product_code: str
    product_id: int
    locale: str
    locale_name: str
    currency: str
    departures: list[ListedDeparture]


class IntrepidAdapter:
    name = "intrepid"

    def matches(self, url: str) -> bool:
        return _URL_RE.match(url.strip()) is not None

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult:
        if query.dates:
            query.dates = sorted(query.dates)
        ref = parse_trip_url(url)
        source_facts, source_html_error = _load_page(client, ref.locale, ref.slug)
        if source_facts.product_code is None:
            detail = source_facts.error or source_html_error or "product code missing"
            raise IntrepidError(
                f"could not read the Intrepid product code from {regional_url(ref.locale, ref.slug)} ({detail}). "
                "No prices were requested."
            )
        if source_facts.product_id is not None and source_facts.product_id != ref.product_id:
            raise IntrepidError(
                f"page product id {source_facts.product_id} does not match URL id {ref.product_id}. "
                "No prices reported."
            )

        raw_pages: dict[str, object] = {ref.locale: _facts_dict(source_facts)}
        page_facts: dict[str, PageFacts] = {ref.locale: source_facts}
        page_errors: dict[str, str] = {}
        if source_html_error:
            page_errors[ref.locale] = source_html_error

        if query.dates:
            window_start = query.dates[0]
            window_end: str | None = query.dates[-1]
        else:
            window_start = query.start or _today()
            window_end = query.end
        spine_payload, spine_error = _load_departures(
            client,
            product_code=source_facts.product_code,
            product_id=ref.product_id,
            facts=source_facts,
            locale=ref.locale,
            currency=LOCALE_BY_CODE[ref.locale].currency,
            start=window_start,
            end=window_end,
            page_cap=6 if not query.dates else 4,
        )
        raw: dict[str, object] = {}
        errors: dict[str, str] = {}
        if spine_error:
            errors[ref.locale] = spine_error
        else:
            raw[ref.locale] = spine_payload

        if query.dates:
            spine_dates = list(query.dates)
        else:
            spine_dates = select_upcoming(
                spine_payload or {}, start=window_start, end=window_end, limit=query.limit
            )
            if not spine_dates and spine_error:
                raise IntrepidError(
                    f"{ref.locale} departures failed ({spine_error}) and no departure date was given. "
                    "No prices reported."
                )
            if spine_dates:
                window_start = min(spine_dates)
                window_end = max(spine_dates)

        for spec in LOCALES:
            if spec.code == ref.locale:
                continue
            payload, error = _load_departures(
                client,
                product_code=source_facts.product_code,
                product_id=ref.product_id,
                facts=source_facts,
                locale=spec.code,
                currency=spec.currency,
                start=window_start,
                end=window_end,
                page_cap=4,
            )
            if error:
                errors[spec.code] = error
            else:
                raw[spec.code] = payload
            facts, page_error = _load_page(client, spec.code, ref.slug)
            page_facts[spec.code] = facts
            raw_pages[spec.code] = _facts_dict(facts)
            if page_error:
                page_errors[spec.code] = page_error

        # Source page facts were loaded first; other locales above. If the source
        # page failed partially we already recorded it.
        quotes: list[LocalQuote] = []
        for spec in LOCALES:
            facts = page_facts.get(spec.code) or PageFacts(error=page_errors.get(spec.code))
            payload = raw.get(spec.code)
            region_error = errors.get(spec.code)
            for departure in spine_dates:
                quotes.append(
                    quote_for(
                        spec=spec,
                        slug=ref.slug,
                        departure=departure,
                        payload=payload if isinstance(payload, dict) else None,
                        facts=facts,
                        region_error=region_error,
                        page_error=page_errors.get(spec.code),
                    )
                )

        return FetchResult(
            operator=self.name,
            product_code=source_facts.product_code,
            product_id=ref.product_id,
            product_name=source_facts.product_name,
            source_url=ref.source_url,
            source_locale=ref.locale,
            quotes=quotes,
            raw_departures=raw,
            raw_pages=raw_pages,
            errors=errors,
        )


def parse_trip_url(url: str) -> TripRef:
    match = _URL_RE.match(url.strip())
    if not match:
        raise IntrepidError(
            "URL is not an Intrepid trip page. Expected https://www.intrepidtravel.com/{locale}/...-{productId}"
        )
    locale = match.group("locale").lower()
    if locale not in LOCALE_BY_CODE:
        known = ", ".join(item.code for item in LOCALES)
        raise IntrepidError(f"locale {locale!r} is not in Intrepid's published list ({known})")
    slug = match.group("slug").strip("/")
    product_text = slug.split("/")[-1].rsplit("-", 1)[-1]
    if not product_text.isdigit():
        raise IntrepidError(f"could not read a numeric product id from /{slug}")
    return TripRef(
        locale=locale,
        slug=slug,
        product_id=int(product_text),
        source_url=url.strip(),
        currency_segment=(match.group("currency") or "").lower() or None,
    )


def regional_url(locale: str, slug: str) -> str:
    return f"{HOST}/{locale}/{slug}#{DATES_ANCHOR}"


def departures_from_payload(payload: dict | None) -> list[ListedDeparture]:
    """List departures exactly as the payload publishes them. Missing list prices stay missing."""
    if not isinstance(payload, dict):
        return []
    raw = payload.get("departures")
    if not isinstance(raw, dict):
        return []
    listed: list[ListedDeparture] = []
    for day in sorted(raw):
        parsed = parse_departure(raw[day], fallback_date=day)
        listed.append(
            ListedDeparture(
                start_date=parsed["start_date"],
                end_date=parsed.get("end_date"),
                list_price=parsed.get("list_price"),
                sale_price=parsed.get("sale_price"),
                currency=parsed.get("currency"),
                status=parsed["status"],
            )
        )
    return listed


def preview_departures(url: str, client: PoliteClient, *, page_cap: int = 4) -> DeparturePreview:
    """Load the source page and that locale's upcoming departures. Does not fetch other regions."""
    ref = parse_trip_url(url)
    facts, page_error = _load_page(client, ref.locale, ref.slug)
    if facts.product_code is None:
        detail = facts.error or page_error or "product code missing"
        raise IntrepidError(
            f"could not read the trip from {regional_url(ref.locale, ref.slug)} ({detail})."
        )
    payload, error = _load_departures(
        client,
        product_code=facts.product_code,
        product_id=ref.product_id,
        facts=facts,
        locale=ref.locale,
        currency=LOCALE_BY_CODE[ref.locale].currency,
        start=_today(),
        end=None,
        page_cap=page_cap,
    )
    if error and not payload:
        raise IntrepidError(error)
    today = _today()
    departures = [item for item in departures_from_payload(payload) if item.start_date >= today]
    spec = LOCALE_BY_CODE[ref.locale]
    return DeparturePreview(
        product_name=facts.product_name,
        product_code=facts.product_code,
        product_id=ref.product_id,
        locale=ref.locale,
        locale_name=spec.name,
        currency=spec.currency,
        departures=departures,
    )


def select_upcoming(payload: dict, *, start: str | None, end: str | None, limit: int) -> list[str]:
    """Next published-price departures. Sold-out dates with no list price are skipped."""
    departures = payload.get("departures") if isinstance(payload, dict) else None
    if not isinstance(departures, dict):
        return []
    chosen: list[str] = []
    for day in sorted(departures):
        if start and day < start:
            continue
        if end and day > end:
            continue
        parsed = parse_departure(departures[day], fallback_date=day)
        if parsed["status"] == "ok":
            chosen.append(day)
        if len(chosen) >= limit:
            break
    return chosen


def parse_departure(raw: object, *, fallback_date: str) -> dict:
    """Pull the list price. Never substitutes a room-option price for a missing lowestPrice."""
    if not isinstance(raw, dict):
        return {"status": "unavailable", "reason": "departure payload is not an object", "start_date": fallback_date}
    start = raw.get("startDate") if isinstance(raw.get("startDate"), str) else fallback_date
    end = raw.get("endDate") if isinstance(raw.get("endDate"), str) else None
    availability = raw.get("totalAvailability") if isinstance(raw.get("totalAvailability"), int) else None
    lowest = raw.get("lowestPrice") if isinstance(raw.get("lowestPrice"), dict) else None
    room = _first_room(raw)
    result: dict = {
        "status": "unavailable",
        "reason": None,
        "start_date": start,
        "end_date": end,
        "list_price": None,
        "sale_price": None,
        "currency": None,
        "highlight": False,
        "single_supplement": None,
        "availability": availability,
        "on_request": bool(room.get("isOnRequest")) if room else False,
        "compulsory_single": bool(raw.get("singleTravellerCompulsorySingleSup")),
        "departure_id": room.get("departureId") if room and isinstance(room.get("departureId"), int) else None,
    }
    if room:
        supplement = room.get("singleSupplementPrice")
        if isinstance(supplement, dict):
            result["single_supplement"] = to_decimal(supplement.get("price"))
    if lowest is None or to_decimal(lowest.get("price")) is None:
        if availability == 0:
            result["reason"] = "no list price published (lowestPrice omitted, availability 0)"
        else:
            result["reason"] = "no list price published (lowestPrice omitted)"
        return result
    result["status"] = "ok"
    result["list_price"] = to_decimal(lowest.get("price"))
    result["currency"] = str(lowest.get("currencyCode") or "").upper() or None
    result["highlight"] = bool(lowest.get("isHighlightPrice"))
    discounted = to_decimal(lowest.get("discountedPrice"))
    if discounted is not None and discounted != result["list_price"]:
        result["sale_price"] = discounted
    return result


def quote_for(
    *,
    spec: LocaleSpec,
    slug: str,
    departure: str,
    payload: dict | None,
    facts: PageFacts,
    region_error: str | None,
    page_error: str | None,
) -> LocalQuote:
    url = regional_url(spec.code, slug)
    base = dict(
        locale=spec.code,
        region_name=spec.name,
        currency=spec.currency,
        url=url,
        start_date=departure,
        end_date=None,
        deposit=_as_decimal(facts.deposit),
        deposit_currency=facts.deposit_currency,
        deposit_pay_in_full_days=facts.deposit_pay_in_full_days,
        deposit_non_refundable=facts.deposit_non_refundable,
        from_price=_as_decimal(facts.from_price),
        from_price_currency=facts.from_price_currency,
        from_price_date=facts.from_price_date,
        inclusions_fingerprint=facts.inclusions_fingerprint,
        notes_fingerprint=facts.notes_fingerprint,
        inclusions_summary=facts.inclusions_summary,
        important_notes_text=facts.important_notes_text,
        page_error=page_error or facts.error,
    )
    if region_error:
        return LocalQuote(status="unavailable", reason=region_error, **base)
    if payload is None:
        return LocalQuote(status="unavailable", reason="no departures payload", **base)
    departures = payload.get("departures")
    if not isinstance(departures, dict) or departure not in departures:
        return LocalQuote(
            status="unavailable",
            reason=f"departure {departure} is not in this region's published list",
            **base,
        )
    parsed = parse_departure(departures[departure], fallback_date=departure)
    currency = parsed["currency"] or spec.currency
    return LocalQuote(
        status=parsed["status"],
        reason=parsed["reason"],
        end_date=parsed["end_date"],
        list_price=parsed["list_price"],
        sale_price=parsed["sale_price"],
        highlight=parsed["highlight"],
        single_supplement=parsed["single_supplement"],
        availability=parsed["availability"],
        on_request=parsed["on_request"],
        compulsory_single=parsed["compulsory_single"],
        departure_id=parsed["departure_id"],
        currency=currency,
        **{key: value for key, value in base.items() if key not in {"currency", "end_date"}},
    )


def _load_page(client: PoliteClient, locale: str, slug: str) -> tuple[PageFacts, str | None]:
    url = f"{HOST}/{locale}/{slug}"
    try:
        response = client.get(url, accept="text/html")
    except Exception as exc:  # httpx errors are exceptional transport failures
        return PageFacts(error=f"trip page request failed: {exc}"), str(exc)
    if response.status_code >= 400:
        reason = f"trip page HTTP {response.status_code}"
        return PageFacts(error=reason), reason
    facts = parse_trip_html(response.text)
    return facts, facts.error


def _load_departures(
    client: PoliteClient,
    *,
    product_code: str,
    product_id: int,
    facts: PageFacts,
    locale: str,
    currency: str,
    start: str,
    end: str | None,
    page_cap: int,
) -> tuple[dict | None, str | None]:
    merged: dict | None = None
    page = 1
    while page <= page_cap:
        params: dict[str, str | int] = {
            "product_code": product_code,
            "product_id": product_id,
            "currency_code": currency.lower(),
            "locale_code": locale,
            "start_date": start,
            "order_by": "from_date_asc",
            "filter_deals": "false",
            "page_number": page,
            "page_size": 40,
        }
        if end:
            params["end_date"] = end
        if facts.previous_season_product_id is not None:
            params["previous_season_product_id"] = facts.previous_season_product_id
        if facts.previous_season_product_url:
            params["previous_season_product_url"] = facts.previous_season_product_url
        if facts.next_season_product_id is not None:
            params["next_season_product_id"] = facts.next_season_product_id
        if facts.next_season_product_url:
            params["next_season_product_url"] = facts.next_season_product_url
        try:
            response = client.get(HOST + DEPARTURES_PATH, params=params, accept="application/json")
        except Exception as exc:
            return merged, f"departures request failed: {exc}"
        if response.status_code >= 400:
            snippet = response.text[:240].replace("\n", " ")
            reason = f"departures HTTP {response.status_code}: {snippet}"
            if merged is None:
                return None, reason
            break
        try:
            body = response.json()
        except ValueError:
            if merged is None:
                return None, "departures response was not JSON"
            break
        if not isinstance(body, dict):
            return merged, "departures response was not an object"
        if merged is None:
            merged = body
        else:
            existing = merged.get("departures")
            extra = body.get("departures")
            if isinstance(existing, dict) and isinstance(extra, dict):
                existing.update(extra)
            merged["numberOfPages"] = body.get("numberOfPages")
            merged["currentPage"] = body.get("currentPage")
        pages = body.get("numberOfPages") or 1
        if not isinstance(pages, int) or page >= pages:
            break
        page += 1
    return merged, None


def _first_room(raw: dict) -> dict | None:
    styles = raw.get("styles")
    if not isinstance(styles, list):
        return None
    for style in styles:
        if not isinstance(style, dict):
            continue
        rooms = style.get("rooms")
        if isinstance(rooms, list) and rooms and isinstance(rooms[0], dict):
            return rooms[0]
    return None


def _facts_dict(facts: PageFacts) -> dict:
    return {
        "product_code": facts.product_code,
        "product_id": facts.product_id,
        "product_name": facts.product_name,
        "currency": facts.currency,
        "country_code": facts.country_code,
        "deposit": _plain(facts.deposit),
        "deposit_currency": facts.deposit_currency,
        "deposit_pay_in_full_days": facts.deposit_pay_in_full_days,
        "deposit_non_refundable": facts.deposit_non_refundable,
        "from_price": _plain(facts.from_price),
        "from_price_original": _plain(facts.from_price_original),
        "from_price_currency": facts.from_price_currency,
        "from_price_date": facts.from_price_date,
        "inclusions_fingerprint": facts.inclusions_fingerprint,
        "notes_fingerprint": facts.notes_fingerprint,
        "inclusions_summary": facts.inclusions_summary,
        "previous_season_product_id": facts.previous_season_product_id,
        "previous_season_product_url": facts.previous_season_product_url,
        "error": facts.error,
    }


def _plain(value: object) -> str | None:
    if isinstance(value, Decimal):
        return format(value, "f")
    return None


def _as_decimal(value: object) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def _today() -> str:
    return date.today().isoformat()
