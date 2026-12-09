"""Site adapters. Implement ``fetch`` and ``preview`` for another operator; keep the hard rules.

Locale codes are short and shared across operators so the comparison can find the
US baseline: ``us``, ``uk``, ``ca``, ``au``, ``nz``, ``eu``, ``ie``, ``ch``, ``za``,
``sg``, ``be``, ``nl``, ``de``, ``mt``, and ``en`` for a global / rest-of-world site.
Each adapter lists its own ``LocaleSpec`` tuple (order = display preference) and
passes it on ``FetchResult.locales``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from region_hopper.http_client import PoliteClient
from region_hopper.models import LocalQuote


class AdapterError(Exception):
    """A site could not be read. The message is shown to the person; no prices are guessed."""


@dataclass(frozen=True)
class LocaleSpec:
    code: str
    name: str
    currency: str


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
    locales: tuple[LocaleSpec, ...] = ()
    deep_link_note: str = ""
    # True when each quote's url already opens that departure (e.g. a sailDate query).
    link_selects_departure: bool = False


class SiteAdapter(Protocol):
    name: str

    def matches(self, url: str) -> bool: ...

    def fetch(self, url: str, query: DateQuery, client: PoliteClient) -> FetchResult: ...

    def preview(self, url: str, client: PoliteClient) -> DeparturePreview: ...
