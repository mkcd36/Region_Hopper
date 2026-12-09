# Region Hopper

Compare one tour's published price across a tour operator's regional websites and convert each price to USD.

The first operator is [Intrepid Travel](https://www.intrepidtravel.com). You give a trip URL and, if you want, a departure date. The tool requests every regional locale Intrepid publishes, lines up the same departure, and reports the gap versus the US price in dollars and percent. It does not estimate a missing price.

## Install

Python 3.11 or newer.

```bash
pip install -e ".[dev]"
```

The console script is `region-hopper`. `python -m region_hopper` works the same way.

## Usage

```bash
region-hopper
region-hopper --interactive
region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
```

```bash
region-hopper "URL" --from 2027-05-01 --to 2027-06-30
region-hopper "URL" --json --out region-hopper-out
```

With no arguments, or with `-i` / `--interactive`, the tool asks for a trip link and then shows upcoming departures as a numbered list. Type a number, a start date (`2027-05-17`), or a range (`2027-05-01 to 2027-05-31`). A date that is not a departure gets the nearest real departures instead of a made-up price. After the report it asks whether to try another date, another trip, or quit.

The flags above are unchanged. Passing a URL still runs once and exits.

| Flag | Meaning |
| --- | --- |
| *(no arguments)* or `-i` / `--interactive` | Step-by-step prompts. |
| `--date YYYY-MM-DD` | One departure start date. |
| `--from` / `--to` | Inclusive range. Omit both and the tool takes the next 5 departures that publish a list price. |
| `--limit N` | How many upcoming priced departures to take when no date is given. Default 5. |
| `--json` | Print JSON instead of the markdown table. In the prompt flow the screen stays in plain text and JSON is still written to the output folder. |
| `--out DIR` | Where to write the report and raw JSON. Default `region-hopper-out/`. |
| `--delay SECONDS` | Pause between requests. Default 0.5. |

A short prompt session looks like this:

```text
Paste the trip link (or type quit): https://www.intrepidtravel.com/us/...174262
Upcoming departures for Central Asia: Five Stans Express (KFSS).
The price next to each date is the United States list price (USD).
1. 2027-05-03 to 2027-05-26 - 9,390 USD
2. 2027-05-10 to 2027-06-02 - 8,760 USD
3. 2027-05-17 to 2027-06-09 - 9,030 USD
Type a number, a start date, or a range: 2027-05-18
No departure starts on 2027-05-18.
Nearby departures:
3. 2027-05-17 to 2027-06-09 - 9,030 USD
- 2027-05-21 to 2027-06-13 - price not published
Type a number, a start date, or a range: 3
Cheapest for 2027-05-17: Australia at 6,953.47 USD. ...
What next?
1. Another departure on this same trip
2. A different trip
3. Quit
```

The list prices in that sketch are the United States list prices from the 2026-12-08 capture. The report that follows is the same table as a non-interactive run.

With no date, sold-out dates that omit a list price are skipped while choosing those 5. If you name a date and the region has no list price, the row stays in the table as unavailable.

## Output

The terminal shows one verdict line per departure, then a markdown table. The same text is `report.md`. Also written:

- `report.csv`
- `result.json` for agents (`schema_version`, `verdicts`, `rows`, `fx`, `markdown`)
- `raw/departures-<locale>.json` — the departures API body, unmodified
- `raw/page-<locale>.json` — deposit, headline from-price, inclusion fingerprint
- `raw/fx-primary.json` and `raw/fx-crosscheck.json`

Every row has the clickable URL of that region's trip page. Intrepid does not offer a query parameter that preselects a departure (see below), so the link is the trip page at `#dates-and-prices` and the notes name the date to select. The headline "from" price on the page is often a different date.

Columns: region, departure, local price, sale price or promo, USD, gap versus the US in $ and %, single supplement, deposit, regional link, notes.

Locales that return the same price, supplement, deposit, and page text are one row. The note lists the other locales and their URLs. On Intrepid, `eu`, `ie`, `be`, `nl`, `de`, and `mt` are all EUR, and `en` uses USD like `us`. They are collapsed only when the responses actually match.

USD uses the sale price when the API publishes `discountedPrice` and it differs from the list price. Otherwise it uses the list price. The gap is that USD amount minus the US USD amount. Negative means cheaper than the US.

## Worked example

Captured 2026-12-08 for Central Asia: Five Stans Express (`KFSS` / `174262`), departure **2027-05-17 to 2027-06-09**. FX is the bundled open.er-api.com snapshot (USD base, updated Tue, 08 Dec 2026 00:02:31 +0000). These are published list prices, not card rates.

| Region | Local price | USD | Gap vs US |
| --- | --- | --- | --- |
| Australia | 10,560 AUD | 6,953.47 | −2,076.53 (−23.00%) |
| New Zealand | 13,190 NZD | 7,120.68 | −1,909.32 (−21.14%) |
| Switzerland | 6,085 CHF | 7,138.49 | −1,891.51 (−20.95%) |
| Europe | 6,650 EUR | 7,225.94 | −1,804.06 (−19.98%) |
| South Africa | 128,360 ZAR | 7,378.73 | −1,651.27 (−18.29%) |
| United Kingdom | 5,745 GBP | 7,465.21 | −1,564.79 (−17.33%) |
| Canada | 10,860 CAD | 7,628.20 | −1,401.80 (−15.52%) |
| United States | 9,030 USD | 9,030.00 | 0 |

Verdict from that snapshot: Australia is cheapest, about 6,953.47 USD, saving 2,076.53 USD (23.00%) versus the US price of 9,030 USD.

Australia: <https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices>

A live run on 2026-12-08, same URL and `--date 2027-05-17`, reproduced this table to the cent. open.er-api.com was still timestamped Tue, 08 Dec 2026 00:02:31 +0000. Frankfurter’s ECB rates for 2026-12-08 stayed inside 1%, so no FX warning was raised.

That run also showed:

- Europe’s row is Ireland, Belgium, the Netherlands, Germany, and Malta as well. Global (`en`) matched the United States. Both collapses are from the responses, not from an assumption.
- No region published a sale price or a highlighted deal on this departure.
- Departure id `2753838` was the same in every currency. Six seats were listed.
- Deposits are not a flat 400. United States 400 USD, United Kingdom 200 GBP (about 260 USD), South Africa 4,000 ZAR (about 230 USD), and 400 in AUD, NZD, CHF, EUR, and CAD.
- Inclusion text and important notes matched inside each collapsed group, so those flags stayed quiet.
- Headline from-prices were a different date in every region (US 2027-06-04, Australia 2027-08-11, Switzerland 2027-06-09, and others).

A later run will move when Intrepid or the rate feed moves.

## How an Intrepid price is read

The trip page is Nuxt. It loads departures from:

```text
GET https://www.intrepidtravel.com/api/product/available-years-months-and-departures
```

The product code is required and is not in the URL. It is read from the page. Parameters match the page's own request: `product_code`, `product_id`, `currency_code`, `locale_code`, `start_date`, `end_date`, `order_by=from_date_asc`, `filter_deals=false`, `page_number`, `page_size`, plus previous-season ids when the page has them.

Checked 2026-12-08: the API prices by `currency_code`, not by `locale_code`. Asking for AUD with `locale_code=us` returned the Australian amount. Asking for USD with `locale_code=au` returned the US amount. Ireland in EUR matched Europe. `en` in USD matched `us`. This tool still requests each locale in that locale's currency, then deduplicates what came back.

The caller's IP may cause the CDN to set an `Origin-Country` cookie. The tool does not override that cookie. The price still followed `currency_code`.

`end_date` is inclusive. A missing `lowestPrice` (Intrepid does this when availability is 0, even if a room-option amount is still in the JSON) is unavailable. That room amount is not copied into the price column. The raw file keeps it.

## Links and the headline price

Checked 2026-12-08 on this trip:

- `?startDate=`, `?departureDate=`, and `?departure=` do not change the server-rendered page.
- `/{locale}/{currency}/...` redirects to `/{locale}/...`.
- The dates section has `id="dates-and-prices"`. The link scrolls there. It does not select the departure.

The headline from-price is not the same departure everywhere. On that day the US page said from 8,530 USD on 2027-06-04, Australia said from 9,995 AUD on 2027-08-11, and Switzerland said from 5,850 CHF on 2027-06-09. The notes say so when the tool can see the page.

Deposit, the pay-in-full window, and whether the deposit is non-refundable come from the trip page, not the departures feed. A face deposit of 400 in several currencies is not the same amount of USD.

## FX

Primary: [open.er-api.com](https://open.er-api.com/v6/latest/USD) with USD as the base (foreign currency per 1 USD). Cross-check: [Frankfurter](https://api.frankfurter.app/latest?from=USD) (ECB). The report records both the source and the timestamp. A cross-check more than 1% away is a warning. The USD column still uses the primary rate. If the primary feed is down, Frankfurter is labeled as the source. If both are down, local prices are kept and USD is left blank.

The mid-market rate is not the rate a card issuer will post.

## Rules

- Never invent or estimate a price, rate, deposit, or supplement.
- A failed or hidden price is an unavailable row with the reason.
- No VPNs, spoofed geolocation, forged country headers, logins, checkout, or captcha bypass.
- Only the region choices the site publishes.
- A normal descriptive User-Agent and a pause between requests.
- Booking and payment URLs are not opened and are not the validation link.

## Booking on another region's site

This is not legal advice. A lower published price is not a promise that you can buy it, pay it, or get it back.

- The operator may limit a regional site to residents of that country. A non-resident booking can be refused or repriced.
- Your card may be charged in the regional currency. The bank can add a foreign-transaction fee and its own exchange rate on top of the mid-market rate used here.
- Refunds, chargebacks, and consumer-protection rules follow the seller's region and your card's scheme, which may be weaker or just different from a booking in your home market.
- Travel insurance bought at home may not cover a trip purchased from a foreign seller, or may treat it as a different contract. Read the policy.
- Deposits, pay-in-full deadlines, and what is included can differ by region even when the itinerary looks the same. The tool flags differences it can see. It does not see every contract term.
- Confirm the departure date on the linked page yourself. The from-price at the top of the page is often another date.

## Tests

```bash
pytest
```

Offline tests use fixtures captured 2026-12-08 under `tests/fixtures/`. The live smoke test is skipped unless you set `REGION_HOPPER_LIVE=1`.

## Another operator

Adapters live in `region_hopper/adapters/`. Implement `matches` and `fetch`, register the adapter, and keep the rules above. G Adventures, Exodus, and other operators are not implemented.

Agents should follow [AGENTS.md](AGENTS.md).
