// Architecture diagram of Region Hopper, drawn by the arch-diagram engine vendored beside this file.
// Every fact comes from AGENTS.md (method and hard rules), README.md, and region_hopper/cli.py,
// compare.py, fx.py, report.py, xlsx.py, interactive.py and adapters/*.py. No logos are used.
//
// Render (writes docs/architecture.svg and docs/architecture.png):
//   node docs/design/architecture/render.mjs docs/design/architecture/architecture.layout.mjs --out docs --name architecture
// Add --check to verify that the committed SVG matches this layout.

const ROWS = [120, 238, 356, 474]; // the four adapter / operator rows
const SPINE = 625; // registry fans out to the adapters along this x
const LANE = 565; // one-shot path from the CLI to the registry

export default {
  logos: "./logos",
  ariaLabel:
    "Architecture of Region Hopper, a command-line tool that compares one trip's published price across an operator's regional websites. A person or an AI agent runs the CLI, either one-shot with a trip link or through an interactive prompt. An adapter registry picks one of four adapters from the link: Intrepid Travel, Exodus Travels, Contiki and Trafalgar, or Royal Caribbean. Each adapter reads the operator's public website, one request per regional site. Two public exchange-rate services supply USD rates. The comparison step merges regional sites with identical published prices, converts to USD and computes the gap versus the US. The tool writes a markdown report, a CSV file, a JSON result, a timestamped spreadsheet and the raw responses. A strip shows the path from a trip link to a spreadsheet row. A side panel lists the hard rules: public pages only, no geolocation tricks and no invented prices.",

  panels: [
    { x: 20, y: 60, w: 190, h: 160, title: "Caller", sub: "a person or an AI agent" },
    { x: 20, y: 250, w: 190, h: 338, title: "Hard rules", sub: "AGENTS.md" },
    { x: 260, y: 60, w: 340, h: 528, title: "Region Hopper CLI", sub: "runs locally, Python 3.11+" },
    { x: 650, y: 60, w: 300, h: 528, title: "Operator adapters", sub: "one module each, region_hopper/adapters" },
    { x: 1030, y: 60, w: 350, h: 528, title: "Operator websites", sub: "public pages, read only" },
    { x: 260, y: 640, w: 340, h: 250, title: "Exchange rates", sub: "free public APIs, no key" },
    { x: 650, y: 640, w: 300, h: 190, title: "Compare step", sub: "compare.py" },
    { x: 1030, y: 640, w: 350, h: 616, title: "Outputs", sub: "written to --out, default region-hopper-out/" },
  ],
  cards: [
    // Caller and hard rules
    { id: "person", x: 32, y: 120, w: 166, h: 80, icon: "user", name: "You or agent", lines: ["pastes a link"] },
    { id: "r1", x: 32, y: 306, w: 166, h: 80, icon: "lock", name: "Public pages", lines: ["no login or", "checkout page"] },
    { id: "r2", x: 32, y: 404, w: 166, h: 80, icon: "globe", name: "No VPN", lines: ["no IP header or", "location cookie"] },
    { id: "r3", x: 32, y: 502, w: 166, h: 80, icon: "shield", name: "No guesses", lines: ["a missing price", "is unavailable"] },

    // CLI panel
    { id: "cli", x: 266, y: 120, w: 270, h: 98, icon: "code", name: "Command line", lines: ["URL plus --date, --from,", "--to, --limit, --json,", "--out; no URL: it asks"], tech: ["python"] },
    { id: "prompt", x: 266, y: 268, w: 270, h: 80, icon: "list", name: "Interactive prompt", lines: ["menu of departures;", "number, date or range"], tech: ["python"] },
    { id: "registry", x: 266, y: 400, w: 270, h: 98, icon: "plug", name: "Adapter registry", lines: ["matches the link to", "one adapter; unknown", "operators are refused"], tech: ["python"] },

    // Adapters
    { id: "intrepid", x: 665, y: ROWS[0], w: 270, h: 98, icon: "service", name: "Intrepid", lines: ["14 regional sites, each", "asked in its own currency;", "deposit from page payload"], tech: ["python"] },
    { id: "exodus", x: 665, y: ROWS[1], w: 270, h: 98, icon: "service", name: "Exodus", lines: ["6 sites; reads each", "trip page only;", "redirects stay on Exodus"], tech: ["python"] },
    { id: "ttc", x: 665, y: ROWS[2], w: 270, h: 98, icon: "service", name: "Contiki / Trafalgar", lines: ["ttc.py, one module, 8", "sites; base room price,", "currency from JSON-LD"], tech: ["python"] },
    { id: "rcl", x: 665, y: ROWS[3], w: 270, h: 98, icon: "service", name: "Royal Caribbean", lines: ["4 markets: us, uk, au, sg;", "one stateroom class a run;", "per person, taxes in"], tech: ["python"] },

    // Operators
    { id: "o1", x: 1045, y: ROWS[0], w: 320, h: 98, icon: "globe", name: "Intrepid Travel", lines: ["GET departures API per site;", "currency_code selects", "the price; trip page for deposit"] },
    { id: "o2", x: 1045, y: ROWS[1], w: 320, h: 98, icon: "globe", name: "Exodus Travels", lines: ["one plain GET of each", "regional trip page; the", "site picks the market"] },
    { id: "o3", x: 1045, y: ROWS[2], w: 320, h: 98, icon: "globe", name: "Contiki and Trafalgar", lines: ["one plain GET of each", "regional tour page; never", "the /api/ paths"] },
    { id: "o4", x: 1045, y: ROWS[3], w: 320, h: 98, icon: "globe", name: "Royal Caribbean", lines: ["POST /cruises/graph;", "?country= and &currency=", "select the market"] },

    // Comparison
    { id: "compare", x: 665, y: 700, w: 270, h: 98, icon: "chart", name: "Cluster, USD, gap", lines: ["merges sites with the same", "published prices; USD and", "gap versus the US"], tech: ["python"] },

    // Exchange rates
    { id: "fx1", x: 270, y: 700, w: 320, h: 80, icon: "coins", name: "open.er-api.com", lines: ["primary, USD base"] },
    { id: "fx2", x: 270, y: 796, w: 320, h: 80, icon: "coins", name: "Frankfurter", lines: ["ECB cross-check; warns", "if a rate is over 1% apart"] },

    // Outputs
    { id: "md", x: 1045, y: 700, w: 320, h: 80, icon: "list", name: "report.md", lines: ["verdict lines, then", "the table"], tech: ["markdown"] },
    { id: "csv", x: 1045, y: 792, w: 320, h: 80, icon: "list", name: "report.csv", lines: ["one row per site,", "machine contract"] },
    { id: "json", x: 1045, y: 884, w: 320, h: 80, icon: "code", name: "result.json", lines: ["verdicts, rows with links,", "fx, markdown"], tech: ["json"] },
    { id: "xlsx", x: 1045, y: 976, w: 320, h: 80, icon: "pie", name: "report-*.xlsx", lines: ["timestamped, new each run;", "one row per site"] },
    { id: "raw", x: 1045, y: 1068, w: 320, h: 80, icon: "bucket", name: "raw/", lines: ["API bodies, page data,", "fx samples, unmodified"] },
    { id: "stdout", x: 1045, y: 1160, w: 320, h: 80, icon: "browser", name: "Screen", lines: ["short summary, or the", "JSON with --json"] },
  ],

  edges: [
    { from: "person", to: "cli", label: "trip link", labelAt: [230, 151], labelAnchor: "middle" },
    { from: "cli", to: "prompt", x: 336, label: "no link given", labelAt: [342, 247] },
    { from: "prompt", to: "registry", x: 336, label: "preview", labelAt: [342, 380] },
    // One-shot path: the CLI goes straight to the registry down the lane at the right of the cards.
    {
      points: (c) => [[c.cli.r, c.cli.cy], [LANE, c.cli.cy], [LANE, 449], [c.registry.r, 449]],
      label: "one-shot",
      labelAt: [LANE + 4, 300],
      labelAnchor: "middle",
      labelRotate: -90,
    },
    // Registry fans out to the four adapters along a spine.
    ...[0, 1, 2, 3].map((i) => ({
      points: (c) => [
        [c.registry.r, 480],
        [SPINE, 480],
        [SPINE, ROWS[i] + 49],
        [c[["intrepid", "exodus", "ttc", "rcl"][i]].l, ROWS[i] + 49],
      ],
      ...(i === 0 ? { label: "picked by the link", labelAt: [SPINE - 4, 300], labelAnchor: "middle", labelRotate: -90 } : {}),
    })),
    // Adapters to their operator sites.
    { from: "intrepid", to: "o1", label: "GET", labelAt: [990, ROWS[0] + 43], labelAnchor: "middle" },
    { from: "exodus", to: "o2", label: "GET", labelAt: [990, ROWS[1] + 43], labelAnchor: "middle" },
    { from: "ttc", to: "o3", label: "GET", labelAt: [990, ROWS[2] + 43], labelAnchor: "middle" },
    { from: "rcl", to: "o4", label: "POST", labelAt: [990, ROWS[3] + 43], labelAnchor: "middle" },
    // Adapters panel to the comparison.
    {
      points: () => [[800, 588], [800, 700]],
      label: "quotes, per site",
      labelAt: [806, 616],
    },
    // Exchange rates to the comparison.
    { from: "fx1", to: "compare", label: "USD rates", labelAt: [625, 734], labelAnchor: "middle" },
    {
      points: (c) => [[c.fx2.r, c.fx2.cy], [634, c.fx2.cy], [634, 770], [c.compare.l, 770]],
      dashed: true,
      label: "cross-check",
      labelAt: [620, 826],
      labelAnchor: "middle",
      labelRotate: -90,
    },
    // Comparison to the outputs panel.
    { points: (c) => [[c.compare.r, c.compare.cy], [1030, c.compare.cy]], label: "writes", labelAt: [990, 744], labelAnchor: "middle" },
  ],

  pipeline: {
    x: 20,
    y: 1290,
    w: 1360,
    title: "From a trip link to a spreadsheet row",
    sub: "the same steps for every operator",
    steps: [
      { icon: "globe", name: "Trip link", lines: ["copied from the", "operator's site"] },
      { icon: "plug", name: "1 · Adapter", lines: ["registry picks", "one by the link"] },
      { icon: "service", name: "2 · Fetch", lines: ["each site, its", "own currency"] },
      { icon: "coins", name: "3 · FX rates", lines: ["primary, then", "cross-check"] },
      { icon: "chart", name: "4 · Cluster", lines: ["same prices", "merge to one row"] },
      { icon: "pie", name: "5 · USD, gap", lines: ["converted, gap", "versus the US"] },
      { icon: "list", name: "6 · Row", lines: ["one spreadsheet", "row per site"] },
    ],
  },
};
