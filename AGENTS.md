# Agents

This file is the method and the rules for any model driving Region Hopper. `.cursor/rules/region-hopper.mdc` repeats them. Do not improvise a price.

When you explain the tool to a person, follow the four steps in [README.md](README.md). Do not invent a different flow.

1. The trip may come from any supported operator. The steps use Intrepid Travel as the example. Open [https://www.intrepidtravel.com](https://www.intrepidtravel.com). Any published region is fine (`/us/`, `/au/`, `/uk/`, `/ca/`, `/nz/`, `/eu/`, `/ie/`, `/ch/`, `/za/`, `/be/`, `/nl/`, `/de/`, `/mt/`, `/en/`). No VPN.
2. Open the trip and copy the full address. It ends with the trip name and a numeric id, for example `https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262`. The same trip with `/au/` in place of `/us/` is also valid.
3. From the repo folder, with Python 3.11+, follow the README quick start: `python3 -m venv .venv`, `.venv/bin/python -m pip install -e .`, then `.venv/bin/region-hopper` (Windows: `py -3 -m venv .venv`, `.venv\Scripts\python -m pip install -e .`, `.venv\Scripts\region-hopper`). Paste the link. Pick a list number, `YYYY-MM-DD`, or `YYYY-MM-DD to YYYY-MM-DD`. A date that is not a departure start is not compared; show the nearest published departures and wait.
4. Read the verdict and the table (local price, USD, gap versus the US, sale/promo, deposit, notes, FX source and timestamp). To verify a row, open that row's link. It scrolls to Dates and prices and does not select the departure. The person chooses the same start date. The headline "from" price is often a different date; the notes name it.

## What this tool is

`region-hopper` reads a tour URL, asks each regional site the operator itself publishes for that trip's departures, converts the published amount to USD, and writes a table. The supported operators are Intrepid Travel, Exodus Travels, Contiki, Trafalgar and Royal Caribbean, and the URL picks the adapter.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/region-hopper
.venv/bin/region-hopper --interactive
.venv/bin/region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
.venv/bin/region-hopper "URL" --from 2027-05-01 --to 2027-05-31 --json --out region-hopper-out
```

Always install into `.venv`: system `pip install` fails with `externally-managed-environment` on Homebrew Python and many Linux distros. Windows paths are `.venv\Scripts\python` and `.venv\Scripts\region-hopper`. As an agent, never run without a URL: the no-argument form waits for typed input.

No arguments, or `-i` / `--interactive`, asks for a trip URL and then a departure. The menu is the source locale's published departures (start, end, list price). Accept a list number, `YYYY-MM-DD`, or `YYYY-MM-DD to YYYY-MM-DD`. A date that is not a departure start is not compared; the prompt shows the nearest published departures and waits. After the report, ask whether to compare another date, another trip, or quit. Do not invent a row for a date the feed did not return.

A URL without `-i` is the one-shot path for scripts and agents. No date on that path: the next 5 departures that publish a list price (sold-out dates with no `lowestPrice` are skipped). `--limit` changes that count. `--json` on that path prints JSON to stdout. During prompts, the screen stays plain text and `--json` still writes `result.json`.

On the one-shot path, `--json` prints that same JSON to stdout. Without `--json`, stdout is a short summary, not the markdown table: the trip name, the FX line, the cheapest region per departure, and a compact table. Files always land in `--out` (default `region-hopper-out/`):

- `report.md` — verdict lines, then the table
- `report-<product_code>-<YYYY-MM-DD_HHMMSS>.xlsx` — a new formatted workbook each run for people (sheet "Comparison"): one row per regional site with its trip link, sorted by USD ascending, unpriced rows last. `report.csv` and `result.json` remain the machine contracts.
- `report.csv`
- `result.json` — `schema_version`, `verdicts`, `rows` (each row has `url`), `fx`, `markdown`
- `raw/departures-<locale>.json` — API body, unmodified
- `raw/page-<locale>.json` — deposit, from-price, inclusion fingerprint
- `raw/fx-primary.json`, `raw/fx-crosscheck.json`

Exit `0` when a comparison was written. Exit `2` for a bad URL or flag. Exit `1` when the product code or every FX source failed. A single region failing is a row with `status: unavailable`, not a crash.

## Hard rules

1. Never invent, interpolate, average, or estimate a price, FX rate, deposit, or supplement.
2. If a region fails, hides a list price, or omits a field, the row is `unavailable` and the reason is the note. Do not fill `0`.
3. No VPN, no spoofed geolocation, no forged country cookie or IP header, no login, no checkout, no captcha bypass.
4. Only locales and currencies in the operator's own list (each adapter's LOCALES). Intrepid's list is `us, ca, uk, au, nz, eu, ie, ch, za, be, nl, de, mt, en`.
5. Descriptive User-Agent (`region-hopper/<version>`) and a delay between requests (`--delay`, default 0.5s).
6. Do not open `bookUrl`, hold URLs, or payment URLs. The validation link is the public trip page.
7. A room-option amount is not a list price when `lowestPrice` is absent. Availability `0` on Intrepid omits `lowestPrice` and may still carry a room amount. Report unavailable. The raw JSON still contains the room amount for the owner to inspect.
8. Select a market only the way the site's own page does for that regional URL: its URL path or query string, plus the headers that page itself sends with values taken from the URL's market. Never an IP header, a location cookie, a booking or room-selection page, or a bot-check bypass.

`region_hopper/rules.py` holds the same sentences and they are copied into `result.json`.

## Intrepid method

Trip URL:

```text
https://www.intrepidtravel.com/{locale}/{slug}-{productId}
```

`productId` is the trailing number. `product_code` (for example `KFSS`) is not in the URL. Read it from the Nuxt `#__NUXT_DATA__` payload on the trip page. If that read fails, stop. Do not guess the code.

Departures:

```text
GET https://www.intrepidtravel.com/api/product/available-years-months-and-departures
```

Query parameters the page itself sends:

| Param | Role |
| --- | --- |
| `product_code` | Required. HTTP 400 without it. |
| `product_id` | Required. |
| `currency_code` | **This selects the price.** |
| `locale_code` | Sent because the page sends it. It does not select the price. |
| `start_date` | Inclusive. Defaults to today on the site when the date filter is empty. |
| `end_date` | Inclusive. Omit only for an open-ended "upcoming" scan. |
| `order_by` | `from_date_asc`. |
| `filter_deals` | `false` unless a deals-only view is explicitly requested. |
| `page_number`, `page_size` | The site uses page size 10. This tool asks for 40 and follows `numberOfPages`. |
| `previous_season_product_id`, `previous_season_product_url` | Optional. Sent when the page has them. |

Verified 2026-12-08 on product `174262` / `KFSS`, departure 2027-05-17:

- `locale_code=us` + `currency_code=aud` returned AUD 10,560, the same as `locale_code=au`.
- `locale_code=au` + `currency_code=usd` returned USD 9,030, the same as `locale_code=us`.
- `locale_code=ie` + `currency_code=eur` matched Europe (EUR 6,650).
- `locale_code=en` + `currency_code=usd` matched the US.

The tool still requests **each locale in that locale's currency**, then collapses locales whose published price, supplement, deposit, inclusion fingerprint, and notes fingerprint all match. The representative row's link is one region; the note lists the others with their URLs. Do not assume EUR locales match without looking at the response.

The CDN may set `Origin-Country` from the caller's IP. Do not override it. Pricing still followed `currency_code` from a US IP.

Payable USD uses the sale price (`lowestPrice.discountedPrice`) when it is present and different from `lowestPrice.price`. Otherwise it uses `lowestPrice.price`. Gap versus the US row is `usd - us_usd` (negative means cheaper than the US). Percent is that gap divided by the US USD price.

FX: `https://open.er-api.com/v6/latest/USD` is primary (foreign currency per 1 USD). `https://api.frankfurter.app/latest?from=USD` is the ECB cross-check. Record source and timestamp. A cross-check more than 1% away is a warning; math still uses the primary rate. If the primary source fails, Frankfurter is used and the source string says so. If both fail, do not convert.

## Links

There is no query parameter that preselects a departure. Checked 2026-12-08 on this trip: `startDate`, `departureDate`, and `departure` do not appear in the HTML and do not change the from-price. `/{locale}/{currency}/...` redirects to `/{locale}/...`.

The page has `id="dates-and-prices"`. Row URLs are:

```text
https://www.intrepidtravel.com/{locale}/{slug}-{productId}#dates-and-prices
```

The anchor only scrolls. Notes name the departure date to pick and, when the page says so, the headline from-price date. That from-price is often a different departure in each region (on 2026-12-08: US 2027-06-04 USD 8,530, AU 2027-08-11 AUD 9,995, CH 2027-06-09 CHF 5,850).

Deposit, pay-in-full days, and the non-refundable flag come from the page payload (`depositMessaging`), not from the departures API. A deposit of 400 in AUD is not a deposit of 400 USD. Say both.

Flag, when the payloads differ: a sale or `isHighlightPrice` in only some regions, inclusion text, important-note text, tax words (GST, VAT, tax), deposit amount, refund flag, or pay-in-full days.

## Exodus method

- Reads each regional trip page only.
- Sites: United States (`/us/`), Canada (`/ca/`), Australia (`/au/`), New Zealand (`/nz/`), United Kingdom (exodus.co.uk), Rest of world (exodustravels.com with no prefix, code `en`).
- Australia and New Zealand publish in GBP, so they usually merge into the UK row.
- Redirects are followed only within the Exodus domains. Duplicate departure dates are dropped.
- The link does not select a date.

## Contiki and Trafalgar method

- One adapter (`region_hopper/adapters/ttc.py`) for both brands.
- Sites: en-us, en-ca, en-gb, en-au, en-nz, en-eu, en-za, en-sg. en-gb is the uk row. Singapore prices in USD.
- One plain GET of each regional tour page. Never call `/api/*`, `bookings.contiki.com` or `bookCTAUrl`.
- Base room only: `MULTI_SHARE` on Contiki, `TWIN` on Trafalgar. The payable price is `priceNumeric`. `priceOld` is the list price only when it parses without ambiguity. Otherwise there is no list or sale price.
- Currency comes from the page's JSON-LD `priceCurrency`. If it is missing, that row is unavailable ("currency not published"). There is no fallback.
- A row is unavailable when the departure is closed, when a date lists more than one tour id, or when the page redirects to a different tour.
- Trafalgar pages list only the first 10 of about 220 departures. Messages say "N of M departures". A date outside that window is not compared.

## Royal Caribbean method

- Markets: us (root site, USD, office MIA), uk (`/gbr/en/`, GBP, LON), au (`/aus/en/`, AUD, AUS), sg (`/sgp/en/`, SGD, SGP). Canada and New Zealand are excluded because their sites serve the US config.
- `POST /cruises/graph?country=<market>&currency=<currency>` with the headers the page sends: Brand, Country, Currency, Language, Office, Content-Type, Accept. Use the values from that market's config. Verified 2026-12-08: the query string selects the market; headers alone do not. Server cookies are cleared between markets.
- One stateroom class per run: the class priced in the most market and sailing pairs, then the lowest tier (INTERIOR, OUTSIDE, BALCONY, DELUXE). A market without that class is unavailable.
- Prices are per person, double occupancy, taxes and fees included. Singapore publishes `taxesAndFeesIncluded` false, so the tool adds the published taxes and says so. No taxes amount means unavailable.
- A market that publishes the date under a different sailing id, or prices in the wrong currency, is unavailable.
- Sale prices are not read. The discount fields only appear behind a client flag the page does not set by default.
- Row links carry `sailDate` and `packageCode`, so they open that sailing.

## Tests

```bash
pytest
```

Offline tests use `tests/fixtures/` captured 2026-12-08 (departures for trip 174262 and both FX samples). The live smoke is skipped unless `REGION_HOPPER_LIVE=1`.

## Adding an operator

Add a module under `region_hopper/adapters/` with `matches(url)` and `fetch(url, query, client) -> FetchResult`. Register it in `adapters/__init__.py`. Reuse `build_comparison` for USD and the gap. Do not add a price when the new site omits one. G Adventures is not implemented. An adapter whose links already open the departure sets `FetchResult(link_selects_departure=True)`.
