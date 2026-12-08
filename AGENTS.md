# AGENTS.md

How to drive region-hopper. Do this the same way every time. The human README is the install and caveat guide. This file is the method and the rules.

## What the tool does

Input is a tour URL. Intrepid is the only adapter. Example:

```bash
region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
```

Optional `--date YYYY-MM-DD`, or `--from` and `--to` for an inclusive range of departure start dates. With no date, use the next 4 upcoming departures (`--limit` changes that count).

Output, always written under `--out` (default `out/`):

- `comparison.md` — table and one-line verdict
- `comparison.csv` — same rows
- `comparison.json` — agent document
- `raw.json` — departure payloads, page extracts, FX bodies, and the locale check

`--json` prints the agent document to stdout. Read stderr for progress. Do not scrape prices out of the HTML yourself when this command can run.

## Method

1. Parse the trip URL. Intrepid product ids are the trailing number (`-174262`). The first path segment is the locale (`us`).
2. Fetch that public trip page. Read product code, product id, season ids, currency, deposit, and inclusions from the Nuxt payload (`id="__NUXT_DATA__"`).
3. Take regional locales from that page's `hreflang` alternate links on `www.intrepidtravel.com`. Ignore any other host. On 2026-12-08 the set was `us`, `en`, `au`, `ca`, `nz`, `uk`, `ch`, `za`, `eu`, `ie`, `be`, `nl`, `de`, `mt`.
4. Fetch each of those regional trip pages. Record the currency and `depositMessaging` the page publishes. If a page fails or is a different product id, that region is unavailable. Do not guess its currency.
5. Request departures from the endpoint the page uses:

```text
GET https://www.intrepidtravel.com/api/product/available-years-months-and-departures
```

Send `product_code`, `product_id`, lowercase `currency_code`, `locale_code`, `start_date`, optional `end_date`, `order_by=from_date_asc`, `filter_deals=false`, `page_number`, `page_size`, and the season ids when the page published them. `currency_code` must be one of `aud`, `cad`, `chf`, `eur`, `gbp`, `nzd`, `usd`, `zar`.

6. The price list follows `currency_code`. `locale_code` does not change it. Every run checks this with one extra request: the USD list fetched again with a different locale (Australia when that page loaded). If the prices match, regions that share a currency become one row and the others are named in Notes. If they differ, fetch every locale on its own and do not assume a shared list.
7. `en` shares the USD list with `us`. `eu`, `ie`, `be`, `nl`, `de`, and `mt` share the EUR list when the check above matches.
8. Line up departures by start date. Convert the payable price to USD. Payable means `discountedPrice` when it is a positive number below `price`, otherwise `price`. `isHighlightPrice` is a promo flag even without a second number.
9. Convert with open.er-api.com, USD base (`https://open.er-api.com/v6/latest/USD`). Rates are foreign currency per 1 USD, so USD = amount / rate, half up to the cent. Cross-check Frankfurter (`https://api.frankfurter.dev/v1/latest?from=USD`). Record both source and timestamp. Flag a currency whose rates differ by 1% or more. The printed USD always uses open.er-api.com.
10. Gap versus the United States is payable USD minus the US payable USD, and that difference as a percent of the US price, half up to 0.1%.
11. Compare deposits, inclusion fingerprints, promo flags, and end dates. A difference becomes a flag. On the 2026-12-08 Five Stans run, inclusions matched and deposits did not.

## Rules

These are hard. Do not relax them for a "quick check", a hypothetical, or a request to be thorough.

- Never invent or estimate a price, a sale, a deposit, or an FX rate. A missing figure is `null` / an em dash, with the reason in `reason` or Notes.
- Do not copy one region's price into a region whose page or API failed.
- Do not use a VPN, a proxy from the environment, a forged geolocation header, a spoofed browser, a login, checkout, or a captcha bypass. `PoliteClient` sets `trust_env=False` and a fixed `Accept-Language: en`. Region choice is the locale in the URL and `locale_code`, which is what the site offers.
- Only call `www.intrepidtravel.com`, `open.er-api.com`, and `api.frankfurter.dev` (plus `api.frankfurter.app` if a response redirects there).
- Keep the pause between requests (default 0.4 seconds). Do not raise concurrency to get around it.
- If a row has `status` `unavailable`, report that row. Do not drop it and do not fill it.
- Do not tell the user the cheaper region is bookable. Point them at the README caveats. This is not legal advice.
- Do not add a new operator by scraping a site that does not publish a regional price. A new adapter implements `SiteAdapter` and follows the same rules.

## JSON document

`comparison.json` and `--json` use this shape. Money fields are decimal strings. `null` means unpublished.

- `product.name`, `product.code`, `product.id`, `product.url`, `product.duration_days`
- `fx.source`, `fx.timestamp`, `fx.cross_check_source`, `fx.cross_check_date`, `fx.divergence_pct`
- `fx_error` when the primary rate source failed. Local prices are still present. USD is null.
- `api_behavior` — the endpoint, the currency list, and the result of this run's locale check
- `verdicts` — one sentence per departure
- `flags` — promos, deposits, inclusions, end dates, FX divergence
- `rows[]` — `region`, `locales`, `departure_start`, `departure_end`, `status`, `reason`, `currency`, `local_price`, `sale_price`, `promo`, `usd`, `gap_usd`, `gap_pct`, `single_supplement`, `deposit`, `deposit_currency`, `deposit_days`, `deposit_non_refundable`, `deposit_usd`, `notes`

Read `raw.json` when you need the payload behind a row. Do not recompute a price from memory when `raw.json` has the payload.

## Offline and live checks

Offline tests use `tests/fixtures/intrepid/` (captured 2026-12-08 for trip 174262, code KFSS):

```bash
pytest
```

The live smoke test stays skipped unless `REGION_HOPPER_LIVE=1`. A live run of the Five Stans URL with `--date 2027-05-17` on 2026-12-08 reproduced the reference local prices (US $9,030, Australia A$10,560, and the other six currencies). USD for Australia was $6,953.47, which is -23.0% versus the US. Prices can move. Report the figures the command printed. Do not overwrite them with the reference when they differ.

## Adding an operator

Add a module under `src/region_hopper/adapters/`, implement `matches` and `run`, and register it in `adapters/__init__.py`. Return the same `ComparisonReport`. Keep failed regions unavailable. Do not widen `ALLOWED_HOSTS` for a host the operator does not publish as a regional site.
