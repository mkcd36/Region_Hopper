"""Site adapters turn a public trip URL into a comparison.

A new operator implements `matches` and `run`. It may only request the region
choices that operator publishes. It must not invent a price when a region
fails, hides the fare, or is not linked from the page.
"""

from __future__ import annotations

from typing import Protocol

from region_hopper.models import ComparisonReport, DateQuery


class TextClient(Protocol):
    transcript: list[dict[str, str | int]]

    def get_text(self, url: str, params: dict[str, str] | None = None) -> str:
        """Return the response body or raise if the request failed."""


class SiteAdapter(Protocol):
    name: str

    def matches(self, url: str) -> bool:
        """True when this adapter owns the URL."""

    def run(
        self,
        url: str,
        query: DateQuery,
        client: TextClient,
    ) -> tuple[ComparisonReport, dict]:
        """Fetch, compare, and return the report plus the raw archive."""
