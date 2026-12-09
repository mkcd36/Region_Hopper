"""Hard rules for every adapter and every agent that drives this tool.

These are enforced by the code paths that build a row: a missing price stays
missing. They are repeated in AGENTS.md and .cursor/rules so a later session
does not "helpfully" fill a gap.
"""

HARD_RULES: tuple[str, ...] = (
    "Never invent, interpolate, average, or estimate a price, FX rate, deposit, or supplement.",
    "If a region fails, hides a list price, or omits a field, report that row as unavailable with the reason.",
    "Do not use a VPN, spoof geolocation, set a forged country cookie or IP header, log in, open checkout, or bypass a captcha.",
    "Select a market only the way the site's own page does for that regional URL: its URL path or query string, plus the headers that page itself sends with values taken from the URL's market.",
    "Only request locales and currencies the operator itself publishes.",
    "Use a normal descriptive User-Agent and a delay between requests.",
    "Do not follow booking, hold, or payment URLs. Validation links are the public trip page.",
    "A room-option amount is not a list price when the departure's lowestPrice field is absent.",
)
