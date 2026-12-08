"""Site adapters. Implement ``fetch`` for another operator; keep the hard rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from region_hopper.http_client import PoliteClient
from region_hopper.models import LocalQuote


@dataclass
class DateQuery:
    """Which departures to line up.

    ``dates`` is an explicit list (a single ``--date`` or every date in a range
    the caller already resolved). When ``dates`` is empty, the adapter selects
    the next ``limit`` departures that publish a list price, on or after
    ``start`` and on or before ``end`` when those bounds are set.
    """

    dates: list[str] = field(default_factory=list)
    start: str | None = None
    end: str | None = None
    limit: int = 5


@dataclass
class FetchResult:
    operator: str
    product_code: str
    product_id: int
    product_name: str | None
    source_url: str
    source_locale: str
    quotes: list[LocalQuote]
    raw_departures: dict[str, object]
    raw_pages: dict[str, object]
    errors: dict[str, str]


class SiteAdapter(Protocol):
    name: str

    def matches(self, url: str) -> bool: ...

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult: ...
