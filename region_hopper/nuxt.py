"""Read the Nuxt ``__NUXT_DATA__`` payload embedded in an Intrepid trip page."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime

from region_hopper.money import to_decimal

_NUXT_RE = re.compile(
    r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>',
    re.DOTALL,
)
_WRAPPERS = {"Reactive", "ShallowReactive", "Ref", "EmptyRef", "ShallowRef"}


@dataclass
class PageFacts:
    product_code: str | None = None
    product_id: int | None = None
    product_name: str | None = None
    currency: str | None = None
    country_code: str | None = None
    deposit: object | None = None
    deposit_currency: str | None = None
    deposit_pay_in_full_days: int | None = None
    deposit_non_refundable: bool | None = None
    from_price: object | None = None
    from_price_original: object | None = None
    from_price_currency: str | None = None
    from_price_date: str | None = None
    inclusions_fingerprint: str | None = None
    notes_fingerprint: str | None = None
    inclusions_summary: str | None = None
    important_notes_text: str | None = None
    previous_season_product_id: int | None = None
    previous_season_product_url: str | None = None
    next_season_product_id: int | None = None
    next_season_product_url: str | None = None
    error: str | None = None


def parse_trip_html(html: str) -> PageFacts:
    match = _NUXT_RE.search(html)
    if not match:
        return PageFacts(error="trip page has no __NUXT_DATA__ payload")
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        return PageFacts(error=f"trip page JSON failed to parse: {exc}")
    if not isinstance(payload, list):
        return PageFacts(error="__NUXT_DATA__ is not a Nuxt payload array")
    return facts_from_payload(payload)


def facts_from_payload(payload: list) -> PageFacts:
    product = _find_product(payload)
    if product is None:
        return PageFacts(error="Nuxt payload has no product object")
    facts = PageFacts()
    code = product.get("productCode")
    facts.product_code = str(code) if isinstance(code, str) else None
    facts.product_id = _as_int(product.get("productId"))
    name = product.get("tripDisplayName")
    facts.product_name = name if isinstance(name, str) else None

    deposit = product.get("depositMessaging")
    if isinstance(deposit, dict):
        amount = deposit.get("depositFrom") if isinstance(deposit.get("depositFrom"), dict) else {}
        facts.deposit = to_decimal(amount.get("value"))
        currency = amount.get("currencyCode")
        facts.deposit_currency = str(currency).upper() if isinstance(currency, str) else None
        facts.deposit_pay_in_full_days = _as_int(deposit.get("depositPayInFullDays"))
        flag = deposit.get("nonRefundableDeposit")
        facts.deposit_non_refundable = flag if isinstance(flag, bool) else None

    from_price = product.get("fromPriceDiscount")
    if isinstance(from_price, dict):
        facts.from_price = to_decimal(from_price.get("value"))
        facts.from_price_original = to_decimal(from_price.get("originalValue"))
        currency = from_price.get("currencyCode")
        facts.from_price_currency = str(currency).upper() if isinstance(currency, str) else None
        facts.from_price_date = _date_only(from_price.get("lowestPriceDate"))

    inclusions = product.get("inclusions")
    facts.inclusions_fingerprint = _fingerprint(inclusions)
    facts.inclusions_summary = _inclusion_summary(inclusions)
    notes = product.get("importantNotes")
    notes_text = notes if isinstance(notes, str) else ""
    facts.important_notes_text = notes_text or None
    facts.notes_fingerprint = _fingerprint(notes_text) if notes_text else None

    season = product.get("departures")
    if isinstance(season, dict) and "previousSeasonProductId" in season or (
        isinstance(season, dict) and "productCode" in season and "startDate" not in season
    ):
        facts.previous_season_product_id = _as_int(season.get("previousSeasonProductId"))
        prev_url = season.get("previousSeasonProductUrl")
        facts.previous_season_product_url = prev_url if isinstance(prev_url, str) else None
        facts.next_season_product_id = _as_int(season.get("nextSeasonProductId"))
        next_url = season.get("nextSeasonProductUrl")
        facts.next_season_product_url = next_url if isinstance(next_url, str) else None

    analytics = _find_analytics(payload)
    if analytics:
        currency = analytics.get("currency")
        if isinstance(currency, str):
            facts.currency = currency.upper()
        country = analytics.get("country_code")
        facts.country_code = country if isinstance(country, str) else None
        if facts.product_code is None and isinstance(analytics.get("product_code"), str):
            facts.product_code = analytics["product_code"]
        if facts.product_name is None and isinstance(analytics.get("product_name"), str):
            facts.product_name = analytics["product_name"]
    return facts


def _find_product(payload: list) -> dict | None:
    for item in payload:
        if isinstance(item, dict) and "productCode" in item and "depositMessaging" in item:
            resolved = resolve(payload, item)
            if isinstance(resolved, dict):
                return resolved
    return None


def _find_analytics(payload: list) -> dict | None:
    for item in payload:
        if isinstance(item, dict) and "product_code" in item and "country_code" in item:
            resolved = resolve(payload, item)
            if isinstance(resolved, dict):
                return resolved
    return None


def resolve(payload: list, node: object, depth: int = 0, seen: set[int] | None = None) -> object:
    """Resolve a Nuxt payload node.

    Dict and list values are indexes into the payload. A slot that holds a
    string, number, bool, or null is the value itself and is not followed again.
    """
    if depth > 14:
        return None
    seen = set() if seen is None else seen
    if isinstance(node, int) and not isinstance(node, bool):
        if node < 0 or node >= len(payload) or node in seen:
            return None
        target = payload[node]
        if _primitive(target):
            return target
        return resolve(payload, target, depth + 1, seen | {node})
    if isinstance(node, list):
        if len(node) == 2 and isinstance(node[0], str) and node[0] in _WRAPPERS:
            return resolve(payload, node[1], depth + 1, seen)
        if len(node) > 80:
            node = node[:80]
        return [resolve(payload, item, depth + 1, seen) for item in node]
    if isinstance(node, dict):
        return {key: resolve(payload, value, depth + 1, seen) for key, value in node.items()}
    if _primitive(node):
        return node
    return None


def _primitive(value: object) -> bool:
    return value is None or isinstance(value, (str, bool, float, int))


def _as_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _date_only(value: object) -> str | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    text = value[:10]
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    return text


def _fingerprint(value: object) -> str | None:
    if value is None:
        return None
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()[:16]


def _inclusion_summary(inclusions: object) -> str | None:
    if not isinstance(inclusions, dict):
        return None
    parts: list[str] = []
    meals = inclusions.get("meals")
    if isinstance(meals, list) and meals:
        parts.append("meals: " + ", ".join(str(item) for item in meals))
    stays = inclusions.get("accommodations")
    if isinstance(stays, list) and stays:
        parts.append("stay: " + ", ".join(str(item) for item in stays))
    transport = inclusions.get("transport")
    if isinstance(transport, list) and transport:
        parts.append("transport: " + ", ".join(str(item) for item in transport))
    if not parts:
        return None
    return "; ".join(parts)[:400]
