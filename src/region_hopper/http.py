"""Polite HTTP for public pages and JSON the site already offers.

Hard rules, enforced here:
- No proxy and no VPN picked up from the environment (`trust_env=False`).
- No forged geolocation headers and no per-region Accept-Language.
- One identifiable User-Agent, not a spoofed browser.
- A pause between requests.
- Only the hosts this tool is built to call.
- No login, checkout, session forging, or captcha bypass.
"""

from __future__ import annotations

import time
from urllib.parse import urlsplit

import httpx

from region_hopper import __version__
from region_hopper.errors import RegionHopperError

USER_AGENT = (
    f"region-hopper/{__version__} "
    "(public regional price comparison; no login, no geolocation spoofing)"
)

ALLOWED_HOSTS = frozenset(
    {
        "www.intrepidtravel.com",
        "open.er-api.com",
        "api.frankfurter.app",
        "api.frankfurter.dev",
    }
)

DEFAULT_DELAY_SECONDS = 0.4


class HttpError(RegionHopperError):
    def __init__(self, status: int, url: str, body: str) -> None:
        self.status = status
        self.url = url
        self.body = body
        snippet = " ".join(body.split())[:240]
        super().__init__(f"HTTP {status} {url} {snippet}".strip())


class PoliteClient:
    def __init__(self, delay_seconds: float = DEFAULT_DELAY_SECONDS) -> None:
        self.delay_seconds = delay_seconds
        self.transcript: list[dict[str, str | int]] = []
        self._last = 0.0
        self._client = httpx.Client(
            timeout=httpx.Timeout(30.0),
            follow_redirects=True,
            trust_env=False,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/json;q=0.9",
                "Accept-Language": "en",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get_text(self, url: str, params: dict[str, str] | None = None) -> str:
        host = urlsplit(url).hostname or ""
        if host not in ALLOWED_HOSTS:
            raise HttpError(0, url, f"host {host or '(none)'} is not allowed")
        response = None
        for attempt in range(3):
            self._pause()
            response = self._client.get(url, params=params)
            self._last = time.monotonic()
            self.transcript.append({"url": str(response.url), "status": response.status_code})
            if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                self._last = time.monotonic()
                continue
            break
        assert response is not None
        final_host = response.url.host
        if final_host not in ALLOWED_HOSTS:
            raise HttpError(response.status_code, str(response.url), "redirect left the allowed hosts")
        if response.status_code >= 400:
            raise HttpError(response.status_code, str(response.url), response.text)
        return response.text

    def _pause(self) -> None:
        if self._last == 0.0:
            return
        wait = self.delay_seconds - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
