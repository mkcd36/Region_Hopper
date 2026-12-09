# Region Hopper

Region Hopper compares one trip's published price on each regional website of its operator and converts those prices to US dollars. It uses the prices the operator publishes. It does not guess a missing price. It supports Intrepid Travel, Exodus Travels, Contiki, Trafalgar and Royal Caribbean cruises (see [Supported operators](#supported-operators)).

You do four things: open the operator's site, copy the trip link, run `region-hopper` and pick dates, then read the table and check a region's page yourself.

The example trip below is Central Asia: Five Stans Express. The prices in the sample are from 8 December 2026. A run today can show different numbers. The steps stay the same.

## Architecture

![Architecture](docs/architecture.png)

A person or an AI agent runs the CLI; an adapter registry picks one of four operator adapters from the trip link, each adapter reads the operator's public site, and the comparison step converts to USD and writes the report files and spreadsheet.

Re-render the diagram with `node docs/design/architecture/render.mjs docs/design/architecture/architecture.layout.mjs --out docs --name architecture`. Add `--check` to verify that the SVG matches the layout.

## Quick start: clone and run

Run these commands in order. They work for a person or for an AI agent that runs shell commands. Nothing needs an account, a key, or a VPN. You need Python 3.11 or newer and `git`.

### macOS or Linux

```bash
git clone https://github.com/mkcd36/Region_Hopper.git
cd Region_Hopper
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q
.venv/bin/region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --limit 1
```

### Windows PowerShell

```powershell
git clone https://github.com/mkcd36/Region_Hopper.git
cd Region_Hopper
py -3 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m pytest -q
.venv\Scripts\region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --limit 1
```

What each step does:

1. `git clone` and `cd` download the project and move into it.
2. `venv` makes a private Python folder, `.venv`, inside the project. Use it. A plain `pip install` outside it fails on Homebrew Python and many Linux systems with `externally-managed-environment`.
3. `pip install -e ".[dev]"` installs Region Hopper, its two libraries (`httpx`, `openpyxl`), and `pytest`.
4. `pytest -q` checks the install offline. The last line should say `passed` with no failures. One live test is skipped on purpose.
5. The last command compares the next departure of the example trip on every regional site. It usually takes 15 to 60 seconds.

What a good run prints: the trip name, the exchange-rate source, a `Departure <start> to <end>` line, a `Cheapest for <date>:` line, a short table with Region, Local price, USD, and Saving vs US, and then two lines like these:

```text
Open the spreadsheet:
  open '/path/to/Region_Hopper/region-hopper-out/report-KFSS-2026-12-08_193236.xlsx'
```

Paste that last line into the terminal to open the spreadsheet. The path is quoted only when it contains spaces. Windows prints a `start "" "..."` line instead, and Linux prints `xdg-open`. The time in the file name is your computer's local time; the exchange-rate line shows the rate provider's time, usually in UTC.

Departures change over time, so the dates in this README may no longer exist. Take a date from the `Departure` line of your own run, or use `--limit` to let the tool pick. To compare your own trip, replace the URL with any supported trip link (see Supported operators and steps 1 and 2 below). Choose dates with one of these:

| You want | Add |
| --- | --- |
| One departure | `--date 2027-05-17` |
| Every departure in a range | `--from 2027-05-01 --to 2027-05-31` |
| The next N departures | `--limit 3` |
| JSON on stdout for a program | `--json` |

To pick from a menu instead, run `.venv/bin/region-hopper` (Windows: `.venv\Scripts\region-hopper`) with no arguments. It asks for the link and the date.

### Notes for AI agents

- Use the one-shot form above, with a URL and `--date`, `--from`/`--to`, or `--limit`. To find valid dates, run once with `--limit 5 --json` and read `departure_start` from the rows. Running with no arguments starts the menu, which waits for typed input.
- Call `.venv/bin/region-hopper` or `.venv/bin/python -m region_hopper` by path. You do not need to activate the virtual environment.
- For data, add `--json` and read stdout, or read `region-hopper-out/result.json`. Each item in `rows` has, among others, `region`, `locales`, `departure_start`, `departure_end`, `local_price`, `sale_price`, `currency`, `usd`, `gap_usd` (negative means cheaper than the US), `gap_pct`, `single_supplement_usd`, `deposit`, `deposit_usd`, `url`, `status`, `reason`, and `notes`. Rows are sorted by `usd`, lowest first, within each departure.
- For a person, give them the `open ...` line the run printed. Each run writes a new spreadsheet, so earlier ones are kept.
- Report only the prices the tool returns. A blank price means the site did not publish one. The rules are in [AGENTS.md](AGENTS.md).
- Exit code 0 means success. 2 means bad arguments or a link that is not a supported trip. 1 means a fetch or exchange-rate failure, with the reason on stderr.

The four steps below explain the same flow in more detail.

## Supported operators

The tool compares prices for these operators. The Intrepid example is the main worked example in this README. The other operators work the same way: paste the trip link, pick a departure, and read the table.

| Operator | Example link | Regional sites compared | Notes |
| --- | --- | --- | --- |
| Intrepid Travel | `https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262` | us, ca, uk, au, nz, eu, ie, ch, za, be, nl, de, mt, en | The link scrolls to Dates and prices. Pick the date yourself. |
| Exodus Travels | `https://www.exodustravels.com/us/trips/tanzania-holidays/walking/kilimanjaro-climb-lemosho-route/tyr` | United States (/us/), Canada (/ca/), Australia (/au/), New Zealand (/nz/), United Kingdom (exodus.co.uk), Rest of world (exodustravels.com with no prefix) | The Australia and New Zealand sites publish prices in GBP, so they usually match the UK row. Pick the date yourself on the page. |
| Contiki | `https://www.contiki.com/en-us/tours/european-discovery` | en-us, en-ca, en-gb, en-au, en-nz, en-eu, en-za, en-sg | Singapore prices are in USD. Prices are the base room (MULTI_SHARE). Pick the date yourself on the page. |
| Trafalgar | `https://www.trafalgar.com/en-us/tours/best-of-italy` | The same eight sites as Contiki | Prices are the base room (TWIN). Each regional page lists only its first 10 of about 220 departures. A date outside that window is not compared, and the tool says "N of M departures". |
| Royal Caribbean (cruises) | `https://www.royalcaribbean.com/itinerary/4-night-catalina-ensenada-cruise-from-san-diego-on-serenade-SR04X058?sailDate=2027-02-07&packageCode=SR04X058` | United States (root site), United Kingdom (/gbr/en/), Australia (/aus/en/), Singapore (/sgp/en/) | Canada and New Zealand are not compared because their sites serve the US prices. One stateroom class is compared per run: the class most markets price, then the lowest of INTERIOR, OUTSIDE, BALCONY and DELUXE. Prices are per person, double occupancy, taxes and fees included. Singapore publishes taxes separately; the tool adds them and says so. Sale prices are not read. The link opens that sailing. |

Example results, checked 2026-12-08:

- Exodus Kilimanjaro Lemosho, 2027-01-10: UK, Australia and New Zealand 4,473.91 USD vs US 5,335 USD (16.14% less).
- Contiki European Discovery, 2027-04-18: Canada 3,137 CAD on sale (2,201.30 USD) vs US 2,495 USD (11.77% less).
- Trafalgar Best of Italy, 2027-03-14: New Zealand 7,495 NZD (4,053.97 USD) vs US 4,595 USD (11.77% less).
- Royal Caribbean Catalina and Ensenada, 2027-02-07, interior: US 198.76 USD was cheapest; Australia 660.85 AUD (434.47 USD).

## 1. Open the operator's site

The steps use Intrepid as the example. Any operator in the table above works the same way. Start on that operator's site. For Intrepid, go to [https://www.intrepidtravel.com](https://www.intrepidtravel.com).

Any region Intrepid offers is fine. The site puts a short region code in the address bar, right after the domain:

| Address starts with | Region |
| --- | --- |
| `/us/` | United States |
| `/ca/` | Canada |
| `/uk/` | United Kingdom |
| `/au/` | Australia |
| `/nz/` | New Zealand |
| `/eu/` | Europe |
| `/ie/` | Ireland |
| `/ch/` | Switzerland |
| `/za/` | South Africa |
| `/be/` | Belgium |
| `/nl/` | Netherlands |
| `/de/` | Germany |
| `/mt/` | Malta |
| `/en/` | Global English site |

You do not need a VPN, a different country, or an account. The tool asks each regional site for the price that site publishes.

## 2. Copy the trip link

The link can come from any supported operator. The [Supported operators](#supported-operators) table has an example link for each one.

1. Search or browse to the trip you want.
2. Open the trip page. For Intrepid, the address bar should end with the trip name and a number, for example `-174262`. That number is the trip id.
3. Copy the whole address.

This United States link is a valid example:

```text
https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262
```

The same trip on the Australia site is also valid. Only the region code changes:

```text
https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262
```

`/us/`, `/au/`, `/uk/`, and the other codes in the table above are all accepted. Copy whichever page you are looking at.

The price shown next to each date in the menu is the list price on the site you copied. A `/us/` link shows US dollars. An `/au/` link shows Australian dollars. The comparison afterward still checks every region.

## 3. Install and run

You need Python 3.11 or newer. Check the version before you install.

Windows PowerShell:

```powershell
py -3 --version
```

If `py` is not recognized, try `python --version`. The first line of the answer should say `Python 3.11` or a newer 3.x version.

macOS or Linux:

```bash
python3 --version
```

Download the project and install it into a virtual environment (`.venv`) inside the project folder.

Windows PowerShell:

```powershell
git clone https://github.com/mkcd36/Region_Hopper.git
cd Region_Hopper
py -3 -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\region-hopper
```

macOS or Linux:

```bash
git clone https://github.com/mkcd36/Region_Hopper.git
cd Region_Hopper
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/region-hopper
```

Next time, skip the install. From the `Region_Hopper` folder, run `.venv/bin/region-hopper` (Windows: `.venv\Scripts\region-hopper`). `.venv/bin/python -m region_hopper` does the same thing.

To run the tests as well, install with `pip install -e ".[dev]"` and run `.venv/bin/python -m pytest`. You do not need that extra install just to compare prices.

### Paste the link

The program says:

```text
Paste the trip link (or type quit):
```

Paste the address you copied and press Enter. `www.intrepidtravel.com/...` without `https://` is accepted. A link that is not a supported trip page is rejected, and the program asks again. Type `quit` to stop.

### Pick the dates

The program lists upcoming departures. Each line has a number, the start date, the end date, and the list price on the site you pasted:

```text
1. 2027-05-03 to 2027-05-26 - 9,390 USD
2. 2027-05-10 to 2027-06-02 - 8,760 USD
3. 2027-05-17 to 2027-06-09 - 9,030 USD
```

You can answer in three ways:

1. A list number, such as `3`. That compares the departure on that line.
2. A start date, written `YYYY-MM-DD`, such as `2027-05-17`.
3. A range, such as `2027-05-01 to 2027-05-31`. You can also write `2027-05-01..2027-05-31`. The report includes every departure in that window that has a published price.

If you type a date that is not a departure start, nothing is priced. The program shows the nearest departures and waits. Some nearby dates say `price not published`. That means Intrepid left the list price off that date (often because it is sold out). Pick a numbered line, or type one of the start dates it showed.

```text
Type a number, a start date, or a range: 2027-05-18
No departure starts on 2027-05-18.
Nearby departures:
3. 2027-05-17 to 2027-06-09 - 9,030 USD
- 2027-05-21 to 2027-06-13 - price not published
Type one of those numbers or start dates, or try a different date.
```

The comparison itself takes a moment. It asks every regional site, one after another.

## 4. Read the prices

The first line is the verdict: the cheapest region, the USD amount, the savings versus the United States, and that region's link.

The terminal shows a short summary: the cheapest region for each departure, then a compact table with Region, Local price, USD, and Saving vs US. The full table is in a spreadsheet named after the trip and the time of the run, for example `region-hopper-out/report-EEPJ-2026-12-08_193215.xlsx`. Each run writes a new one, so earlier results are kept. The last lines of the summary give the command that opens it, for example `open '/…/region-hopper-out/report-EEPJ-2026-12-08_193215.xlsx'` on macOS. Copy that line into the terminal. Open that file in Excel or Numbers. It opens on one sheet, "Comparison", with the trip title and the exchange-rate source at the top. The cheapest price for each departure is green, and the US row is bold. The header row stays in place when you scroll, and you can filter it.

The full table has these columns. Read them left to right:

| Column | What it means |
| --- | --- |
| Region | The site that published this price. One row can stand for several sites when they published the same numbers. The notes list the others, each with its own link. |
| Departure | Start date and end date. This is the date you must select on the website. |
| Local price | The price in that region's currency, such as `10,560 AUD` or `5,745 GBP`. |
| Sale / promo | A dash means Intrepid did not publish a sale. When a sale is published, this column shows it, and the USD column uses the sale price. |
| USD | The local price converted to US dollars at the mid-market rate. |
| Gap vs US $ | This region's USD price minus the US price. A minus sign means cheaper than the United States. A plus sign means more expensive. `0` is the US row. |
| Gap vs US % | That dollar gap as a percent of the US price. |
| Single supplement | The extra charge to have a room to yourself, in local currency and about that much in USD. It is not included in the trip price. |
| Deposit | What the trip page says you pay to hold the booking, in local currency and about that much in USD. A deposit of 400 in Australian dollars is not 400 US dollars. |
| Regional link | Opens that region's trip page. Use this to check the price yourself. |
| Notes | Seats, the departure id, a reminder of which date to select, and anything that differs from the US page (deposit, inclusions, a sale in only one region). |

In the spreadsheet the last two gap columns are called Saving vs US (USD) and Saving vs US (%). There, a positive number means the region is cheaper than the US. The spreadsheet has one row per regional site, sorted by price in USD, lowest first. Sites that share a price list, such as Europe, Ireland, Belgium, the Netherlands, Germany, and Malta, each get their own row. The Regional site column holds a clickable link to that site's trip page, and the Region name links there too. Pick the departure date on that page; the link does not preselect it.

Above the table, the report names the exchange-rate source and the time it was updated, for example:

```text
FX: open.er-api.com (USD base), updated Tue, 08 Dec 2026 00:02:31 +0000.
Cross-check: Frankfurter (ECB), 2026-12-08. USD amounts use the primary source.
```

The USD column uses open.er-api.com. Frankfurter (the European Central Bank's published rates) is only a check. If those two rates differ by more than 1%, the report says so and still uses open.er-api.com. If open.er-api.com is down, the report says it used Frankfurter. If both are down, local prices stay in the table and USD is left blank.

On 8 December 2026, departure 17 May 2027 to 9 June 2027 looked like this. Australia was cheapest.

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

Europe's row that day also covered Ireland, Belgium, the Netherlands, Germany, and Malta, because those sites published the same euro price. The Global English site (`/en/`) matched the United States. The notes in a live report list those links. There was no sale price on that departure. Deposits were 400 in most local currencies, 200 GBP in the United Kingdom, and 4,000 ZAR in South Africa.

The full markdown table is saved as `region-hopper-out/report.md`. The timestamped `report-<trip>-<date>_<time>.xlsx` holds the same rows as a formatted workbook. `report.csv` and `result.json` are written next to it.

### Check a region yourself

The regional link cannot select the departure for you. Intrepid's trip page has no query parameter that preselects a date. The link ends in `#dates-and-prices`, which only scrolls to the dates section.

1. Open the regional link from the table.
2. Find **Dates and prices** on that page. The link should already have scrolled there.
3. Ignore the big "from" price at the top until you have checked the date. That headline is often a different departure. The notes name that date, for example "Headline from-price on this page is 9,995 AUD for 2027-08-11".
4. In the dates list, select the same start date as the **Departure** column, for example 17 May 2027.
5. Compare the price on the page with the **Local price** column. Currency and amount should match what the table printed.

Other operators' pages can lay out the dates differently. Pick the same start date on the page.

Australia for the sample departure:

https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices

After the report, the program asks what to do next:

```text
What next?
1. Another departure on this same trip
2. A different trip
3. Quit
```

Type `1`, `2`, or `3`.

## Sample session

This is the prompted flow, using the 8 December 2026 US departure list. Lines after the colons are what you type.

```text
This compares a trip's published price across regions and converts each price to US dollars.
You can type quit at any prompt to stop.
Paste the trip link (or type quit): https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262

Upcoming departures for Central Asia: Five Stans Express (KFSS).
The price next to each date is the United States list price (USD). The full comparison still checks every region.
1. 2027-05-03 to 2027-05-26 - 9,390 USD
2. 2027-05-10 to 2027-06-02 - 8,760 USD
3. 2027-05-17 to 2027-06-09 - 9,030 USD
4. 2027-05-24 to 2027-06-16 - 8,940 USD
You can also type a start date (YYYY-MM-DD) or a range (YYYY-MM-DD to YYYY-MM-DD).
Type a number, a start date, or a range: 2027-05-18
No departure starts on 2027-05-18.
Nearby departures:
3. 2027-05-17 to 2027-06-09 - 9,030 USD
- 2027-05-21 to 2027-06-13 - price not published
Type one of those numbers or start dates, or try a different date.
Type a number, a start date, or a range: 3
Comparing regions. This takes a moment.

Cheapest for 2027-05-17: Australia at 6,953.47 USD, saving 2,076.53 USD (23.00%) versus the US price of 9,030 USD.
https://www.intrepidtravel.com/au/uzbekistan/central-asia-five-stans-express-174262#dates-and-prices

What next?
1. Another departure on this same trip
2. A different trip
3. Quit
Type 1, 2, or 3: 3
```

The terminal shows the summary above and then the file names. The full table, with every region, supplement, deposit, and note, is in the timestamped `region-hopper-out/report-<trip>-<date>_<time>.xlsx` and in `report.md`.

## One-liner for a single run

If you already know the link and the date, skip the prompts. This path is the one to use from a script or from an AI agent.

Windows PowerShell:

```powershell
.venv\Scripts\region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
```

macOS or Linux:

```bash
.venv/bin/region-hopper "https://www.intrepidtravel.com/us/uzbekistan/central-asia-five-stans-express-174262" --date 2027-05-17
```

A date range, without the prompts:

```bash
.venv/bin/region-hopper "URL" --from 2027-05-01 --to 2027-05-31
```

With no `--date` and no `--from` / `--to`, the one-shot command compares the next 5 departures that publish a list price. `--limit 3` changes that count. Sold-out dates with no list price are skipped while it chooses those 5. If you name a date and a region has no list price, that row stays in the table as unavailable.

`--interactive` or `-i` forces the prompts even when you also pass a URL. With no arguments at all, the prompts start on their own.

### `--json` and `--out`

```bash
.venv/bin/region-hopper "URL" --date 2027-05-17 --json --out region-hopper-out
```

- `--json` prints the result as JSON on the screen for the one-shot command. Each row includes `url`. Agents should use this.
- During the prompted flow, the screen stays in plain text. `--json` still writes `result.json` into the output folder.
- `--out` is the folder for the files. The default is `region-hopper-out` in the current directory.

Files written every run:

| File | Contents |
| --- | --- |
| `report.md` | Verdict and table. |
| `report-<trip>-<date>_<time>.xlsx` | Formatted workbook for people, a new file each run. Open it in Excel or Numbers. Sheet "Comparison". This is the file to read. |
| `report.csv` | The same rows for a spreadsheet. |
| `result.json` | `verdicts`, `rows` (each has `url`), `fx` (source, timestamp, rates), and `markdown`. |
| `raw/departures-<locale>.json` | The departures response, unchanged. |
| `raw/page-<locale>.json` | Deposit, headline from-price, and a fingerprint of the inclusions. |
| `raw/fx-primary.json` | The open.er-api.com response. |
| `raw/fx-crosscheck.json` | The Frankfurter response. |

## Troubleshooting

**"That link isn't a trip page this tool can read."**
The address is not a supported trip URL. Open the trip page and copy the address again. An Intrepid address should contain a region code such as `/us/` or `/au/`, and it should end with the trip name and a number.

**"I couldn't load that trip."**
The site did not return a readable trip page, or the network failed. Check that the page opens in your browser, then try the link again. The raw error is included in the message. One failed attempt does not invent a price.

**"That trip has no upcoming departures in the dates I could load."**
The operator did not publish upcoming departures for that trip in the window that was requested. Try another trip, or run again later.

**One region says unavailable, and the others have prices.**
That region failed to load, or it hid the list price. The note says why. The other rows are the prices those sites did publish. A sold-out date often has no list price even when a room amount is still buried in the saved JSON. The table does not copy that buried amount into the price column. You can see it in `raw/departures-<locale>.json`.

**USD is blank, or the program says rates could not be loaded.**
Both exchange-rate sites failed. Local prices are still saved. USD is left blank rather than estimated. Run the same command again when the network is back.

**`region-hopper` is not recognized.**
Call it by its path inside the virtual environment, from the project folder: `.venv/bin/region-hopper` on macOS and Linux, `.venv\Scripts\region-hopper` on Windows. If `.venv` does not exist yet, run the install steps in the quick start.

**`error: externally-managed-environment` during install.**
You ran `pip install` outside the virtual environment. Run `python3 -m venv .venv`, then `.venv/bin/python -m pip install -e .`.

**The "from" price on the website does not match the table.**
You are looking at a different date. The notes name the headline date. Select the departure in the **Departure** column, then compare.

## Caveats

This is not legal advice.

- No VPN is required. The tool uses the region choices the operator publishes. It does not pretend to be in another country.
- Prices change. The sample numbers are from 8 December 2026. Run the tool again before you book.
- The USD amount is a mid-market conversion. A card issuer can use a different rate and can add a foreign-transaction fee. The amount on your statement can be higher than the USD column.
- A lower price on another region's site is not a promise that you can buy it. The operator may sell that site only to residents, or may reprice a booking. Refunds, chargebacks, and consumer-protection rules follow that seller's region and your card.
- Travel insurance bought at home may treat a booking from a foreign site as a different contract. Read the policy.
- Deposits, what is included, and the pay-in-full deadline can differ by region. The notes flag differences the pages actually published. They do not list every contract term.
- Confirm the departure on the regional link yourself. The link opens the dates section and leaves the date for you to select.
- Prices are published amounts on the date of the run and change often. Exchange rates come from open.er-api.com with a Frankfurter cross-check.

## If you are changing the code

Agents should follow [AGENTS.md](AGENTS.md).

```bash
pytest
```

Offline tests use fixtures captured on 8 December 2026 in `tests/fixtures/`. The live smoke test runs only when `REGION_HOPPER_LIVE=1`.

Each operator is an adapter module in `region_hopper/adapters/`:

- `intrepid.py` for Intrepid Travel
- `exodus.py` for Exodus Travels
- `ttc.py` for Contiki and Trafalgar
- `rcl.py` for Royal Caribbean cruises

Another tour operator would be a new adapter there. G Adventures is not implemented.
