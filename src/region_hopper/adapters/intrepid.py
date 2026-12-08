"""Intrepid Travel adapter.

The trip page is a Nuxt app. Departures are loaded from the public JSON
endpoint the page itself calls:

    GET /api/product/available-years-months-and-departures

Observed on 2026-12-08 (and re-checked on each run):

- `currency_code` is required and must be a lowercase member of
  aud, cad, chf, eur, gbp, nzd, usd, zar. Uppercase is a 400.
- The price list follows `currency_code`. `locale_code` does not change it:
  locale us + aud returned the Australia price, and locale au + usd returned
  the US price. This adapter repeats one such cross-check every run.
- Regions that share a currency (USD: us and en; EUR: eu, ie, be, nl, de, mt)
  therefore share a price list. The summary collapses them and names the others.
- `start_date` and `end_date` filter departure start dates and are inclusive.
- A sale is `discountedPrice` when it is a positive number below `price`.
  `isHighlightPrice` marks a highlighted deal even without a second number.
- The deposit is not in that payload. It is `depositMessaging` on each
  regional trip page.

Nothing in this module estimates a fare. A failed page or a hidden price
becomes an unavailable row.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

from region_hopper.adapters.base import TextClient
from region_hopper.compare import build_report, select_dates
from region_hopper.errors import RegionHopperError
from region_hopper.fx import load_fx
from region_hopper.models import (
    ComparisonReport,
    DateQuery,
    DepartureQuote,
    Inclusions,
    TripPage,
)

HOST = "www.intrepidtravel.com"
API_URL = f"https://{HOST}/api/product/available-years-months-and-departures"
CURRENCY_CODES = ("aud", "cad", "chf", "eur", "gbp", "nzd", "usd", "zar")
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "EmptyRef"}
_NUXT_RE = re.compile(r'id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S)
_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_TAX_RE = re.compile(r"\b(GST|VAT|sales tax|taxes)\b", re.I)

API_BEHAVIOR_PREFIX = (
    "Intrepid prices this trip from GET /api/product/available-years-months-and-departures. "
    "currency_code has to be one of aud, cad, chf, eur, gbp, nzd, usd, zar. "
    "The page also sends locale_code, product_code, product_id, start_date, "
    "optional end_date, order_by=from_date_asc, filter_deals=false, page_number, and page_size. "
)


class IntrepidAdapter:
    name = "intrepid"

    def matches(self, url: str) -> bool:
        try:
            return urlsplit(normalize_url(url)).hostname == HOST
        except RegionHopperError:
            return False

    def run(
        self,
        url: str,
        query: DateQuery,
        client: TextClient,
    ) -> tuple[ComparisonReport, dict]:
        url = assert_trip_url(url)
        today = query.today or datetime.now(timezone.utc).date()
        query = DateQuery(start=query.start, end=query.end, limit=query.limit, today=today)
        _log(f"trip page {url}")
        seed = _load_page(client, url)
        if seed.error or not seed.product_code or seed.product_id is None:
            raise RegionHopperError(seed.error or "trip page did not publish a product code and id")
        url_id = product_id_from_url(url)
        if url_id is not None and url_id != seed.product_id:
            raise RegionHopperError(
                f"page product id {seed.product_id} does not match the URL id {url_id}"
            )

        locales = list(dict.fromkeys([seed.locale, *seed.locales]))
        pages: dict[str, TripPage] = {seed.locale: seed}
        for locale in locales:
            if locale in pages:
                continue
            loc_url = regional_url(url, locale)
            _log(f"region page {locale} {loc_url}")
            page = _load_page(client, loc_url)
            if page.product_id is not None and page.product_id != seed.product_id:
                page.error = f"regional page is product {page.product_id}, not {seed.product_id}"
            pages[locale] = page

        archive: dict = {
            "source_url": url,
            "product_code": seed.product_code,
            "product_id": seed.product_id,
            "pages": {locale: _page_record(page) for locale, page in pages.items()},
            "departures": {},
            "probe": None,
            "requests": client.transcript,
        }

        window_start, window_end = _discovery_window(query)
        discover_locale, discover_currency = _baseline_locale(pages)
        if discover_locale is None:
            raise RegionHopperError("no regional page published a currency, so no price was requested")

        _log(f"departures {discover_currency} via locale {discover_locale}")
        baseline_quotes, baseline_raw, baseline_error = _fetch_departures(
            client, seed, discover_currency, discover_locale, window_start, window_end, stop_after=_stop_after(query)
        )
        archive["departures"][f"{discover_currency}:{discover_locale}"] = baseline_raw
        if baseline_error and not baseline_quotes and query.start is None:
            raise RegionHopperError(baseline_error)

        available = sorted(baseline_quotes)
        selected = select_dates(available, query)
        if query.start and query.end and query.start == query.end and not selected:
            selected = [query.start.isoformat()]

        currencies = _currencies(pages)
        quotes_by_currency: dict[str, dict[str, DepartureQuote]] = {}
        currency_errors: dict[str, str] = {}
        if not baseline_error:
            quotes_by_currency[discover_currency] = baseline_quotes
        else:
            currency_errors[discover_currency] = baseline_error

        fetch_start, fetch_end = _selected_bounds(selected, query)
        for currency, locale in currencies.items():
            if currency == discover_currency and not baseline_error:
                continue
            if currency == discover_currency and baseline_error:
                continue
            _log(f"departures {currency} via locale {locale}")
            quotes, raw, error = _fetch_departures(
                client, seed, currency, locale, fetch_start, fetch_end, stop_after=None
            )
            archive["departures"][f"{currency}:{locale}"] = raw
            if error:
                currency_errors[currency] = error
            else:
                quotes_by_currency[currency] = quotes

        probe_note, locale_changes_price = _probe_currency_vs_locale(
            client, seed, pages, quotes_by_currency, selected, fetch_start, fetch_end, archive
        )
        if locale_changes_price:
            quotes_by_currency.clear()
            currency_errors.clear()
            for locale, page in pages.items():
                if page.error or not page.currency:
                    continue
                _log(f"re-fetch {page.currency} for locale {locale} because locale changed the price")
                quotes, raw, error = _fetch_departures(
                    client, seed, page.currency, locale, fetch_start, fetch_end, stop_after=None
                )
                archive["departures"][f"{page.currency}:{locale}:own"] = raw
                if error:
                    currency_errors[locale] = error
                else:
                    quotes_by_currency[locale] = quotes

        quotes_by_locale = _assign_quotes(
            pages, quotes_by_currency, currency_errors, selected, per_locale=locale_changes_price
        )

        fx = None
        fx_error = None
        try:
            _log("fx open.er-api.com and frankfurter")
            fx, fx_raw = load_fx(client.get_text)
            archive["fx"] = fx_raw
        except Exception as exc:
            fx_error = str(exc)
            archive["fx_error"] = fx_error

        behavior = API_BEHAVIOR_PREFIX + probe_note
        report = build_report(
            source_url=url,
            product_name=seed.name,
            product_code=seed.product_code,
            product_id=seed.product_id,
            duration_days=seed.duration_days,
            pages=pages,
            quotes_by_locale=quotes_by_locale,
            selected_dates=selected,
            fx=fx,
            fx_error=fx_error,
            api_behavior=behavior,
            fetched_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            operator=self.name,
        )
        archive["api_behavior"] = behavior
        archive["requests"] = client.transcript
        return report, archive


def normalize_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned:
        raise RegionHopperError("URL is empty")
    if "://" not in cleaned:
        cleaned = "https://" + cleaned
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    if host == "intrepidtravel.com":
        host = HOST
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, "", ""))


def assert_trip_url(url: str) -> str:
    normalized = normalize_url(url)
    if urlsplit(normalized).hostname != HOST:
        raise RegionHopperError("not an Intrepid Travel URL")
    if product_id_from_url(normalized) is None:
        raise RegionHopperError(
            "URL does not look like an Intrepid trip page. "
            "Expected a numeric product id at the end of the path."
        )
    return normalized


def product_id_from_url(url: str) -> int | None:
    match = re.search(r"-(\d+)$", urlsplit(url).path.rstrip("/"))
    return int(match.group(1)) if match else None


def locale_from_url(url: str) -> str:
    segments = urlsplit(url).path.strip("/").split("/")
    return segments[0] if segments and segments[0] else ""


def regional_url(source: str, locale: str) -> str:
    if not re.fullmatch(r"[a-z]{2}", locale):
        raise RegionHopperError(f"not a regional locale code: {locale}")
    parts = urlsplit(assert_trip_url(source))
    segments = parts.path.split("/")
    if len(segments) < 3:
        raise RegionHopperError("trip URL is missing a region segment")
    segments[1] = locale
    return urlunsplit(("https", parts.netloc, "/".join(segments), "", ""))


def discover_locales(html_text: str, host: str = HOST) -> list[str]:
    found: list[str] = []
    for tag in _LINK_RE.findall(html_text):
        if re.search(r'\brel="alternate"', tag) is None:
            continue
        href_match = re.search(r'\bhref="([^"]+)"', tag)
        if href_match is None:
            continue
        parsed = urlsplit(html.unescape(href_match.group(1)))
        if parsed.hostname and parsed.hostname != host:
            continue
        segment = parsed.path.strip("/").split("/", 1)[0]
        if re.fullmatch(r"[a-z]{2}", segment) and segment not in found:
            found.append(segment)
    return found


def departure_params(
    product: TripPage,
    currency: str,
    locale: str,
    start: date | None,
    end: date | None,
    *,
    page_number: int = 1,
    page_size: int = 50,
) -> dict[str, str]:
    if not product.product_code or product.product_id is None:
        raise RegionHopperError("missing product identity")
    code = currency.lower()
    params = {
        "product_code": product.product_code,
        "product_id": str(product.product_id),
        "currency_code": code,
        "locale_code": locale,
        "order_by": "from_date_asc",
        "filter_deals": "false",
        "page_number": str(page_number),
        "page_size": str(page_size),
    }
    if start is not None:
        params["start_date"] = start.isoformat()
    if end is not None:
        params["end_date"] = end.isoformat()
    if product.previous_season_product_id is not None:
        params["previous_season_product_id"] = str(product.previous_season_product_id)
    if product.previous_season_product_url:
        params["previous_season_product_url"] = product.previous_season_product_url
    if product.next_season_product_id is not None:
        params["next_season_product_id"] = str(product.next_season_product_id)
    if product.next_season_product_url:
        params["next_season_product_url"] = product.next_season_product_url
    return params


def parse_trip_page(html_text: str, url: str) -> TripPage:
    locale = locale_from_url(url)
    page = TripPage(url=url, locale=locale, locales=discover_locales(html_text))
    match = _NUXT_RE.search(html_text)
    if match is None:
        raise ValueError("page did not include a product payload")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError("product payload was not valid JSON") from exc
    product = _find_product(data)
    if product is None:
        raise ValueError("product payload had no trip record")
    page.name = _as_str(product.get("tripDisplayName"))
    page.product_code = _as_str(product.get("productCode"))
    page.product_id = _as_int(product.get("productId"))
    page.duration_days = _as_int(product.get("duration"))
    deposit = product.get("depositMessaging") if isinstance(product.get("depositMessaging"), dict) else {}
    deposit_from = deposit.get("depositFrom") if isinstance(deposit.get("depositFrom"), dict) else {}
    price = product.get("fromPriceDiscount") if isinstance(product.get("fromPriceDiscount"), dict) else {}
    currency = deposit_from.get("currencyCode") or price.get("currencyCode")
    page.currency = str(currency).lower() if currency else None
    page.deposit_amount = _as_decimal(deposit_from.get("value"))
    page.deposit_currency = str(deposit_from.get("currencyCode")).lower() if deposit_from.get("currencyCode") else None
    page.deposit_pay_in_full_days = _as_int(deposit.get("depositPayInFullDays"))
    non_refundable = deposit.get("nonRefundableDeposit")
    page.deposit_non_refundable = non_refundable if isinstance(non_refundable, bool) else None
    meta = product.get("departures") if isinstance(product.get("departures"), dict) else {}
    page.previous_season_product_id = _as_int(meta.get("previousSeasonProductId"))
    page.previous_season_product_url = _as_str(meta.get("previousSeasonProductUrl")) or None
    page.next_season_product_id = _as_int(meta.get("nextSeasonProductId"))
    page.next_season_product_url = _as_str(meta.get("nextSeasonProductUrl")) or None
    page.inclusions = _inclusions(product)
    return page


def parse_departures(payload: dict) -> dict[str, DepartureQuote]:
    quotes: dict[str, DepartureQuote] = {}
    for item in _departure_items(payload):
        if not isinstance(item, dict):
            continue
        start = _as_str(item.get("startDate"))
        if not start:
            continue
        quote = _quote_from_departure(item, start)
        quotes[start] = quote
    return quotes


def _quote_from_departure(item: dict, start: str) -> DepartureQuote:
    lowest = item.get("lowestPrice") if isinstance(item.get("lowestPrice"), dict) else {}
    list_price = _as_decimal(lowest.get("price"))
    currency = _as_str(lowest.get("currencyCode")).upper() or None
    highlight = bool(lowest.get("isHighlightPrice"))
    sale = _sale_price(list_price, lowest.get("discountedPrice"))
    single = None
    on_request = False
    style_name = None
    for style in item.get("styles") or []:
        if not isinstance(style, dict):
            continue
        style_name = style_name or _as_str(style.get("styleType")) or None
        for room in style.get("rooms") or []:
            if not isinstance(room, dict):
                continue
            if room.get("isOnRequest"):
                on_request = True
            supplement = room.get("singleSupplementPrice") if isinstance(room.get("singleSupplementPrice"), dict) else {}
            if single is None:
                single = _as_decimal(supplement.get("price"))
            for option in room.get("roomOptions") or []:
                if not isinstance(option, dict) or option.get("roomType") not in {None, "twin"}:
                    continue
                for price in option.get("roomOptionPrices") or []:
                    if not isinstance(price, dict) or price.get("ageType") not in {None, "adult"}:
                        continue
                    if list_price is None:
                        list_price = _as_decimal(price.get("price"))
                    if not currency and price.get("currencyCode"):
                        currency = str(price["currencyCode"]).upper()
                    if price.get("isHighlightPrice"):
                        highlight = True
                    candidate = _sale_price(list_price, price.get("discountedPrice"))
                    if candidate is not None:
                        sale = candidate
    availability = item.get("totalAvailability")
    availability = availability if isinstance(availability, int) else None
    if list_price is None:
        return DepartureQuote(
            start_date=start,
            end_date=_as_str(item.get("endDate")) or None,
            currency=currency,
            list_price=None,
            sale_price=None,
            is_highlight=highlight,
            single_supplement=single,
            availability=availability,
            on_request=on_request,
            compulsory_single=bool(item.get("singleTravellerCompulsorySingleSup")),
            style=style_name,
            status="unavailable",
            reason="price not published for this departure",
        )
    return DepartureQuote(
        start_date=start,
        end_date=_as_str(item.get("endDate")) or None,
        currency=currency,
        list_price=list_price,
        sale_price=sale,
        is_highlight=highlight,
        single_supplement=single,
        availability=availability,
        on_request=on_request,
        compulsory_single=bool(item.get("singleTravellerCompulsorySingleSup")),
        style=style_name,
        status="ok",
        reason=None,
    )


def _sale_price(list_price: Decimal | None, discounted: object) -> Decimal | None:
    sale = _as_decimal(discounted)
    if list_price is None or sale is None:
        return None
    if sale > 0 and sale < list_price:
        return sale
    return None


def _departure_items(payload: dict) -> list:
    raw = payload.get("departures")
    if isinstance(raw, dict):
        return list(raw.values())
    if isinstance(raw, list):
        return raw
    return []


def _find_product(data: list) -> dict | None:
    if not isinstance(data, list):
        return None
    for index, value in enumerate(data):
        if isinstance(value, dict) and "productCode" in value and "productId" in value:
            resolved = _resolve(data, index)
            if isinstance(resolved, dict):
                return resolved
    return None


def _resolve(data: list, index: object, depth: int = 0):
    if depth > 14:
        return None
    if not isinstance(index, int):
        return index
    if index < 0 or index >= len(data):
        return None
    value = data[index]
    if (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and value[0] in _WRAPPERS
    ):
        return _resolve(data, value[1], depth + 1)
    if isinstance(value, dict):
        return {key: _resolve(data, item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(data, item, depth + 1) for item in value]
    return value


def _inclusions(product: dict) -> Inclusions:
    raw = product.get("inclusions") if isinstance(product.get("inclusions"), dict) else {}
    notes = _notes_text(product.get("importantNotes"))
    inclusion = Inclusions(
        accommodations=_str_tuple(raw.get("accommodations")),
        transport=_str_tuple(raw.get("transport")),
        meals=_str_tuple(raw.get("meals")),
        activities=_str_tuple(raw.get("includedActivities")),
        notes_text=notes,
        tax_note=_tax_note(notes),
    )
    payload = {
        "accommodations": inclusion.accommodations,
        "transport": inclusion.transport,
        "meals": inclusion.meals,
        "activities": inclusion.activities,
        "notes": inclusion.notes_text,
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    inclusion.fingerprint = digest[:16]
    return inclusion


def _notes_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<[^>]+>", " ", value)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _tax_note(notes: str) -> str:
    if not notes or _TAX_RE.search(notes) is None:
        return ""
    for sentence in re.split(r"(?<=[.!])\s+", notes):
        if _TAX_RE.search(sentence):
            return sentence[:300]
    return ""


def _str_tuple(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str))


def _as_str(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _as_decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float, str)):
        try:
            return Decimal(str(value))
        except Exception:
            return None
    return None


def _load_page(client: TextClient, url: str) -> TripPage:
    try:
        body = client.get_text(url)
        return parse_trip_page(body, url)
    except Exception as exc:
        return TripPage(url=url, locale=locale_from_url(url), error=str(exc))


def _page_record(page: TripPage) -> dict:
    return {
        "url": page.url,
        "locale": page.locale,
        "name": page.name,
        "currency": page.currency,
        "product_code": page.product_code,
        "product_id": page.product_id,
        "deposit": None if page.deposit_amount is None else format(page.deposit_amount, "f"),
        "deposit_currency": page.deposit_currency,
        "deposit_pay_in_full_days": page.deposit_pay_in_full_days,
        "deposit_non_refundable": page.deposit_non_refundable,
        "inclusions_fingerprint": page.inclusions.fingerprint,
        "tax_note": page.inclusions.tax_note,
        "error": page.error,
    }


def _currencies(pages: dict[str, TripPage]) -> dict[str, str]:
    """Map a published currency to one locale that published it."""
    preference = ["us", "eu", "uk", "au", "ca", "nz", "ch", "za", "en", "ie", "de", "nl", "be", "mt"]
    chosen: dict[str, str] = {}
    ordered = sorted(
        pages,
        key=lambda locale: preference.index(locale) if locale in preference else len(preference),
    )
    for locale in ordered:
        page = pages[locale]
        if page.error or not page.currency:
            continue
        chosen.setdefault(page.currency, locale)
    return chosen


def _baseline_locale(pages: dict[str, TripPage]) -> tuple[str | None, str | None]:
    currencies = _currencies(pages)
    if "usd" in currencies:
        return currencies["usd"], "usd"
    if not currencies:
        return None, None
    currency = next(iter(currencies))
    return currencies[currency], currency


def _discovery_window(query: DateQuery) -> tuple[date | None, date | None]:
    if query.start and query.end:
        return query.start, query.end
    if query.start and query.end is None:
        return query.start, None
    if query.end and query.start is None:
        return query.today, query.end
    return query.today, None


def _stop_after(query: DateQuery) -> int | None:
    if query.start and query.end:
        return None
    return query.limit or 4


def _selected_bounds(selected: list[str], query: DateQuery) -> tuple[date | None, date | None]:
    if query.start and query.end:
        return query.start, query.end
    if not selected:
        return query.start or query.today, query.end
    return date.fromisoformat(selected[0]), date.fromisoformat(selected[-1])


def _fetch_departures(
    client: TextClient,
    product: TripPage,
    currency: str,
    locale: str,
    start: date | None,
    end: date | None,
    *,
    stop_after: int | None,
) -> tuple[dict[str, DepartureQuote], object, str | None]:
    merged: dict = {}
    raw_pages: list = []
    page_number = 1
    page_size = 50 if not stop_after or stop_after > 10 else max(stop_after, 10)
    while page_number <= 20:
        params = departure_params(
            product,
            currency,
            locale,
            start,
            end,
            page_number=page_number,
            page_size=page_size,
        )
        try:
            body = client.get_text(API_URL, params)
            payload = json.loads(body)
        except json.JSONDecodeError:
            return {}, raw_pages, f"{currency} departures response was not JSON"
        except Exception as exc:
            return {}, raw_pages, str(exc)
        if not isinstance(payload, dict):
            return {}, raw_pages, f"{currency} departures response was not an object"
        raw_pages.append(payload)
        departures = payload.get("departures") or {}
        if isinstance(departures, dict):
            merged.update(departures)
        number_of_pages = payload.get("numberOfPages") or 1
        try:
            number_of_pages = int(number_of_pages)
        except (TypeError, ValueError):
            number_of_pages = 1
        if stop_after is not None and len(merged) >= stop_after:
            break
        if page_number >= number_of_pages:
            break
        page_number += 1
    stored: object = raw_pages[0] if len(raw_pages) == 1 else raw_pages
    return parse_departures({"departures": merged}), stored, None


def _probe_currency_vs_locale(
    client: TextClient,
    product: TripPage,
    pages: dict[str, TripPage],
    quotes_by_currency: dict[str, dict[str, DepartureQuote]],
    selected: list[str],
    start: date | None,
    end: date | None,
    archive: dict,
) -> tuple[str, bool]:
    """Ask for USD with a second locale. Return (note, locale_changes_price)."""
    if "usd" not in quotes_by_currency:
        note = "This run could not cross-check locale against currency because the USD price list did not load."
        archive["probe"] = {"matched": None, "note": note}
        return note, False
    baseline_locale = _currencies(pages).get("usd")
    probe_locale = next(
        (
            locale
            for locale in ("au", "uk", "eu", "ca")
            if locale in pages and locale != baseline_locale and pages[locale].error is None
        ),
        None,
    )
    if probe_locale is None or baseline_locale is None:
        note = "This run could not cross-check locale against currency because only one regional page loaded."
        archive["probe"] = {"matched": None, "note": note}
        return note, False
    _log(f"cross-check locale {probe_locale} with currency usd")
    probe_quotes, raw, error = _fetch_departures(
        client, product, "usd", probe_locale, start, end, stop_after=None
    )
    archive["departures"][f"usd:{probe_locale}:probe"] = raw
    if error:
        note = f"Locale-versus-currency cross-check failed ({error}). USD rows use the first USD response only."
        archive["probe"] = {"matched": None, "locale": probe_locale, "error": error}
        return note, False
    matched = _same_prices(quotes_by_currency["usd"], probe_quotes, selected)
    archive["probe"] = {
        "matched": matched,
        "baseline_locale": baseline_locale,
        "probe_locale": probe_locale,
        "currency": "usd",
    }
    if matched:
        note = (
            f"This run checked locale {probe_locale} with currency usd against locale {baseline_locale} "
            "with currency usd: the published prices matched, so the price list follows currency_code "
            "and regions that share a currency are one row."
        )
        return note, False
    note = (
        f"This run checked locale {probe_locale} with currency usd against locale {baseline_locale} "
        "with currency usd and the prices differed. Each region was requested on its own and "
        "rows were not assumed to share a price list."
    )
    return note, True


def _same_prices(
    left: dict[str, DepartureQuote],
    right: dict[str, DepartureQuote],
    dates: list[str],
) -> bool:
    for day in dates:
        a = left.get(day)
        b = right.get(day)
        if a is None or b is None:
            if a is None and b is None:
                continue
            return False
        if (a.list_price, a.sale_price, a.end_date, a.status) != (
            b.list_price,
            b.sale_price,
            b.end_date,
            b.status,
        ):
            return False
    return True


def _assign_quotes(
    pages: dict[str, TripPage],
    quotes_by_currency: dict[str, dict[str, DepartureQuote]],
    currency_errors: dict[str, str],
    selected: list[str],
    *,
    per_locale: bool,
) -> dict[str, dict[str, DepartureQuote]]:
    assigned: dict[str, dict[str, DepartureQuote]] = {}
    for locale, page in pages.items():
        if per_locale:
            if locale in quotes_by_currency:
                assigned[locale] = quotes_by_currency[locale]
                continue
            reason = currency_errors.get(locale) or page.error
            if reason:
                assigned[locale] = _unavailable_quotes(selected, page.currency, reason)
            continue
        if page.error:
            assigned[locale] = _unavailable_quotes(selected, page.currency, page.error)
            continue
        if not page.currency:
            assigned[locale] = _unavailable_quotes(
                selected, None, "region page did not publish a currency"
            )
            continue
        if page.currency in currency_errors:
            assigned[locale] = _unavailable_quotes(selected, page.currency, currency_errors[page.currency])
            continue
        if page.currency in quotes_by_currency:
            assigned[locale] = quotes_by_currency[page.currency]
    return assigned


def _unavailable_quotes(dates: list[str], currency: str | None, reason: str) -> dict[str, DepartureQuote]:
    return {
        day: DepartureQuote(
            start_date=day,
            end_date=None,
            currency=currency.upper() if currency else None,
            list_price=None,
            sale_price=None,
            is_highlight=False,
            single_supplement=None,
            availability=None,
            on_request=False,
            compulsory_single=False,
            style=None,
            status="unavailable",
            reason=reason,
        )
        for day in dates
    }


def _log(message: str) -> None:
    print(message, file=sys.stderr)
