"""Polite HTTP. One shared client, a delay, no forged geo headers."""

from __future__ import annotations

import time

import httpx

from region_hopper import __version__

USER_AGENT = (
    f"region-hopper/{__version__} "
    "(public tour-page price comparison; not a browser geolocation spoof)"
)


class PoliteClient:
    """Sequential GET helper. Does not set country, currency, or IP headers."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        delay_seconds: float = 0.5,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.delay_seconds = max(0.0, delay_seconds)
        self._last = 0.0
        self._owns = client is None
        self.client = client or httpx.Client(
            headers={"User-Agent": user_agent, "Accept": "application/json, text/html"},
            timeout=httpx.Timeout(45.0, connect=15.0),
            follow_redirects=True,
        )

    def close(self) -> None:
        if self._owns:
            self.client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(self, url: str, *, params: dict | None = None, accept: str | None = None) -> httpx.Response:
        self._wait()
        headers = {"Accept": accept} if accept else None
        try:
            response = self.client.get(url, params=params, headers=headers)
        except httpx.TransportError:
            self._wait()
            response = self.client.get(url, params=params, headers=headers)
        if response.status_code >= 500:
            self._wait()
            response = self.client.get(url, params=params, headers=headers)
        return response

    def _wait(self) -> None:
        if self.delay_seconds <= 0:
            return
        elapsed = time.monotonic() - self._last
        remaining = self.delay_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)
        self._last = time.monotonic()
