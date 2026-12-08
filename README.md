# region-hopper

Compare a tour's published price across the regional websites the operator already offers, and convert every price to USD at the day's mid-market rate.

The first adapter is Intrepid Travel. The tool is a small Python package with a site-adapter interface, so another operator can be added without changing the report.

## Install

Python 3.11 or newer.

```bash
pip install -e .
```

The command is `region-hopper`. With the dev tools (pytest):

```bash
pip install -e ".[dev]"
pytest
```

## Usage

```bash
region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
```

```bash
region-hopper URL --from 2027-05-01 --to 2027-06-30
region-hopper URL --limit 5
region-hopper URL --date 2027-05-17 --json --out out
```

With no date, the run uses the next 4 upcoming departures. `--limit` changes that count (3 or 5 are the edges of the intended window). `--date` is one departure start date. `--from` and `--to` are an inclusive range of start dates. Pass either `--date` or `--from`/`--to`.

Every run writes these files under `--out` (default `out/`):

| File | What it is |
| --- | --- |
| `comparison.md` | The table and the one-line verdict |
| `comparison.csv` | The same rows |
| `comparison.json` | The agent document. Money values are decimal strings. `null` means the site did not publish a figure. |
| `raw.json` | The departure payloads, FX responses, deposits, and the locale-versus-currency check |

`--json` prints `comparison.json` to stdout. Progress stays on stderr.

## Example

Fetched 2026-12-08T20:39:50Z for Intrepid trip KFSS (174262), departure 2027-05-17 to 2027-06-09. Local prices match the reference capture from the same day. USD uses open.er-api.com rates updated Tue, 08 Dec 2026 00:02:31 +0000. Frankfurter (ECB) for 2026-12-08 was within 0.35% (CHF was the widest gap).

**Cheapest region: Australia at $6,953.47 USD, $2,076.53 (23.0%) below the US price of $9,030.00.** The reference's "~$6,953, -23%" is that cent-rounded figure.

| Region | Departure | Local price | Sale / promo | USD | Gap vs US | Single supplement | Deposit | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Australia | 2027-05-17 → 2027-06-09 | A$10,560 | — | $6,953.47 | -$2,076.53 (-23.0%) | A$1,685 | A$400 (56 days) | Single supplement is about $1,109.53 USD before card fees. |
| New Zealand | 2027-05-17 → 2027-06-09 | NZ$13,190 | — | $7,120.68 | -$1,909.32 (-21.1%) | NZ$2,040 | NZ$400 (56 days) | Single supplement is about $1,101.30 USD before card fees. |
| Switzerland | 2027-05-17 → 2027-06-09 | CHF 6,085 | — | $7,138.49 | -$1,891.51 (-20.9%) | CHF 940 | CHF 400 (56 days) | Single supplement is about $1,102.74 USD before card fees. |
| Europe | 2027-05-17 → 2027-06-09 | €6,650 | — | $7,225.94 | -$1,804.06 (-20.0%) | €1,015 | €400 (56 days) | Same price list on Belgium, Germany, Ireland, Malta, Netherlands. Single supplement is about $1,102.91 USD before card fees. |
| South Africa | 2027-05-17 → 2027-06-09 | R128,360 | — | $7,378.73 | -$1,651.27 (-18.3%) | R19,495 | R4,000 (56 days) | Single supplement is about $1,120.66 USD before card fees. |
| United Kingdom | 2027-05-17 → 2027-06-09 | £5,745 | — | $7,465.21 | -$1,564.79 (-17.3%) | £885 | £200 (56 days) | Single supplement is about $1,149.99 USD before card fees. |
| Canada | 2027-05-17 → 2027-06-09 | C$10,860 | — | $7,628.20 | -$1,401.80 (-15.5%) | C$1,645 | C$400 (56 days) | Single supplement is about $1,155.47 USD before card fees. |
| United States | 2027-05-17 → 2027-06-09 | $9,030 | — | $9,030.00 | $0.00 (+0.0%) | $1,190 | $400 (56 days) | Same price list on Global (en). Single supplement is about $1,190.00 USD before card fees. |

No region published a sale or highlight price for this departure. Inclusions and trip notes were the same text on all 14 regional pages. Deposits were not the same amount of money: the UK publishes £200, South Africa publishes R4,000, and the others publish 400 in their own currency, all due 56 days before departure. None of those deposits was marked non-refundable. In USD that spread runs from about $216 (New Zealand) to about $469 (Switzerland).

## How an Intrepid price is read

The trip URL names the product id (`…-174262`) and the locale (`/us/`). The page's hreflang links are the region list. On 2026-12-08 those locales were `us`, `en`, `au`, `ca`, `nz`, `uk`, `ch`, `za`, `eu`, `ie`, `be`, `nl`, `de`, and `mt`.

Each regional page is the public trip page for that locale. It publishes the currency, the deposit (`depositMessaging`), and the inclusions. The departure prices come from the JSON endpoint the page itself calls:

```text
GET https://www.intrepidtravel.com/api/product/available-years-months-and-departures
```

Parameters the page sends:

| Parameter | Role |
| --- | --- |
| `product_code`, `product_id` | From the trip page. For this trip, `KFSS` and `174262`. |
| `currency_code` | Required. Lowercase: `aud`, `cad`, `chf`, `eur`, `gbp`, `nzd`, `usd`, `zar`. Uppercase is a 400. |
| `locale_code` | The region code, such as `us` or `au`. |
| `start_date`, `end_date` | Inclusive filter on the departure start date. The page defaults `start_date` to today. |
| `order_by` | `from_date_asc` |
| `filter_deals` | `false` unless the visitor turns the deals filter on |
| `page_number`, `page_size` | The page asks for 10 rows. This tool asks for up to 50 and follows `numberOfPages`. |
| season ids | `previous_season_product_id` and `next_season_product_id` when the page publishes them |

The price list follows `currency_code`, not `locale_code`. Checked on 2026-12-08, and again by this tool on every run: requesting locale `au` with currency `usd` returned the same fares as locale `us` with currency `usd`. The reverse (locale `us` with currency `aud`) returned the Australia price. Regions that share a currency are one summary row, and the other locales are named. `en` uses the US dollar list. `eu`, `ie`, `be`, `nl`, `de`, and `mt` share the euro list.

A sale is `discountedPrice` when it is a positive number below `price`. `isHighlightPrice` is a highlighted deal even when there is no second number. The USD column converts the sale price when one is published, and the list price otherwise. The deposit is not in the departures payload. It is read from each regional page.

USD conversion uses [open.er-api.com](https://open.er-api.com/v6/latest/USD) (USD base, foreign currency per 1 USD). [Frankfurter](https://api.frankfurter.dev/v1/latest?from=USD) (ECB) is a cross-check. Both the source and the timestamp are printed. A gap of 1% or more between the two rate sources is flagged. The reported USD always uses open.er-api.com. Rates are rounded half up to the cent. Percentages are rounded half up to 0.1%.

## Rules

- A price that the site did not publish stays blank, with the reason. The tool does not copy a neighbouring region's fare into a failed row, and it does not estimate one.
- Regions come from the page's own hreflang links. The client does not use a VPN, a proxy from the environment, a forged location header, a login, checkout, or a captcha bypass.
- Requests are paced (default 0.4s) and use a normal `region-hopper` User-Agent.
- A promo, a deposit, an inclusion list, or a trip end date that differs across regions is flagged.

`AGENTS.md` is the same method, written so another model runs the tool the same way. `.cursor/rules/region-hopper.mdc` mirrors it.

## Booking a different region

This is not legal advice. The table is a reading of published prices. It is not a promise that you can pay that price, or that you should.

- Intrepid's regional sites are public pages the company already links. Paying one of them can mean contracting with a different Intrepid company, under that site's booking conditions. Whether a traveller who lives somewhere else can finish the booking is a question for that page and those conditions. This tool never opens checkout, so it cannot answer it.
- The card is often charged in the region's currency. The issuer can add a foreign-transaction fee and its own exchange rate on top of the mid-market gap in this table. The USD column is not a prediction of the card statement.
- Refunds, chargebacks, and consumer-protection schemes follow the company you paid and the rules of that place. UK and EU package-travel rules, and local compensation funds, are not the same as a US booking. Read the booking conditions on the site you pay.
- Travel insurance may need to cover the trip cost in the currency you paid, and the policy may care which company issued the booking.
- On this trip the deposit was not the same amount of money in every region, even where the headline number was 400. A cheaper fare with a larger or stricter deposit can change the comparison. Re-run the tool before you pay, because a published price can move.

## Adding an operator

Implement `SiteAdapter` in `src/region_hopper/adapters/` and register it in `adapters/__init__.py`. `matches` decides the URL. `run` returns a `ComparisonReport` plus the raw archive. Use only the region choices that operator publishes. Leave a failed region as `status="unavailable"` with a reason and no price.

## Tests

`pytest` runs offline against `tests/fixtures/intrepid/`, a capture from 2026-12-08 of trip 174262 and the two FX responses. The live smoke test is skipped unless you set `REGION_HOPPER_LIVE=1`. GitHub Actions runs the offline suite on Python 3.11 and 3.12.
