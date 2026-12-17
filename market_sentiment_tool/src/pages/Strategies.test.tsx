import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

import Strategies, { extraTests } from "@/pages/Strategies";

const auth = vi.hoisted(() => ({ token: null as string | null }));
vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => auth.token }));

const GAP_SCORE = { n: 0, model_brier: null, market_brier: null, brier_delta: null,
                    model_log_loss: null, market_log_loss: null, calibration: [] };
const gapPos = (ticker: string, category: string, pnl: number, exit_reason: string) => ({
  ticker, category, side: "yes", model_at_entry: 0.7, entry_price: 0.6, gap_pts: 12,
  contracts: 100, exit_state: null, exit_reason, pnl });

const BODIES: Record<string, unknown> = {
  "/api/portfolio": { state: "live", as_of: "2026-11-05T21:00:00Z", scoreboard: { equity: 97706, return_pct: -2.3, ahead_pts: 1.4 },
                      positions: [], curve: [], composition: [] },
  "/api/ideas": [{ id: 17, live: { state: "live" }, live_books: ["main"] }, { id: 36, live: { state: "live" }, live_books: [] }],
  "/api/oil/fifteen-rule": { rule: "Buy the side the model beats by 10.", prereg_at: "2026-11-06T00:00:00+00:00", ready_trades: 300,
                             replay: { n: 51, net_per_contract: 0.0967 },
                             forward: { n: 10, net_per_contract: 0.05, total: 0.5, win_rate: 0.5, low95: -0.04, windows: 9 },
                             pending: 1,
                             recent: [{ series: "WTI", target: "2026-11-08T15:15:00Z", frozen_at: "2026-11-08T15:05:00Z",
                                        side: "yes", cost: 0.4, model: 0.62, outcome: 1, pnl: 0.55 }],
                             by_series: { WTI: { n: 3, net_per_contract: 0.03, win_rate: 0.5 },
                                          Brent: { n: 1, net_per_contract: -0.02, win_rate: 0 },
                                          "Natural gas": { n: 6, net_per_contract: 0.19, win_rate: 0.67 } },
                             by_session: { open: { n: 4, net_per_contract: 0.1, win_rate: 0.75 },
                                           closed: { n: 6, net_per_contract: 0.02, win_rate: 0.5 } },
                             gate: { rule: "gated", forward: { n: 7, net_per_contract: 0.14, total: 0.98, win_rate: 0.57, low95: 0.021, windows: 7 },
                                     by_series: { WTI: { n: 2, net_per_contract: 0.05, win_rate: 0.5 },
                                                  Brent: { n: 0, net_per_contract: null, win_rate: null },
                                                  "Natural gas": { n: 5, net_per_contract: 0.2, win_rate: 0.6 } } },
                             bar: { basis: "gated", trades: 7, ready_trades: 300, ready: false, low95: 0.021, windows: 7, pending: 2,
                                    control: { basis: "raw", trades: 10, ready: false, low95: -0.04 } },
                             decisions: { recorded: 489, buy: 56, skip: 433, by_reason: { no_edge: 403, halt: 27, no_quote: 3 } },
                             offsets: { by_offset: [
                               { offset_min: 1, windows: 90, priced: 88, mean_edge_net: 0.028, n: 17, net_per_contract: 0.195, win_rate: 0.71 },
                               { offset_min: 5, windows: 96, priced: 96, mean_edge_net: 0.09, n: 30, net_per_contract: 0.08, win_rate: 0.6 } ] } },
  "/api/oil/itm-record": { frozen: 24, settled: 24, hits: 9, hit_rate: 0.375, net_per_contract: 0.0188, backtest: null, recent: [] },
  "/api/gaps/desk": { as_of: "2026-11-05T21:00:00Z", started_at: "2026-11-04T12:15:00Z", entries_paused: true,
                      evidence: { status: "NOT ENOUGH EVIDENCE", days: 1.8, pairs: 1834, min_days: 28, min_pairs: 150 },
                      grade: { all: GAP_SCORE, crypto: { ...GAP_SCORE, n: 2369, brier_delta: 0.0022 },
                               oil: { ...GAP_SCORE, n: 2055, brier_delta: 0.0233 } },
                      ledger: { bankroll: 8114.82, return_pct: -18.85, max_drawdown_pct: 20, resolved: 3, open: 0, win_rate: 0.33, avg_entry_gap_pts: 12 },
                      fee_basis: "net", open_positions: [], top_gaps: [], near_misses: [], funnel: {},
                      closed_positions: [gapPos("KXBR-A", "oil", 120.5, "gap_closed"), gapPos("KXWTI-B", "oil", -40, "model_moved"),
                                         gapPos("KXBTC-C", "crypto", -260, "model_moved")] },
  "/api/journal": { as_of: "2026-11-05T21:00:00Z", headline: {},
                    forecasters: [{ forecaster: "oil_wti_15m", forecaster_version: "wti-15m-v2", cadence: "15min",
                                    baseline: "kalshi", n_targets: 1000, n_settled: 969, brier: 0.0975,
                                    brier_baseline: 0.2396, brier_on_baseline: 0.0975, n_baseline: 918, bss: null,
                                    gap: -0.1421, reliability: [], murphy: {}, calibration_ready: true,
                                    gate_status: "PROMOTED", gate_reasons: [], computed_at: "2026-11-05T21:00:00Z" }] },
  "/api/crypto/sniper-verdict": { overall: { count: 18602, hit_rate: 0.548 } },
  "/api/oil/schedule-board": { forward_from: "2026-12-12", policies: { "frozen schedule (live)": { backdated: { n: 131, cents: 9.79, ci95_cents: 7.5, usd: 12.83 }, forward: { n: 0 }, by_day: {}, picks_today: {} } } },
};

function serve(overrides: Record<string, unknown> = {}) {
  const bodies = { ...BODIES, ...overrides };
  vi.stubGlobal("fetch", vi.fn(async (url: RequestInfo | URL) => {
    const key = Object.keys(bodies).sort((a, b) => b.length - a.length).find((k) => String(url).includes(k));
    return new Response(JSON.stringify(key ? bodies[key] : {}), { status: key ? 200 : 404 });
  }));
}

afterEach(() => { vi.unstubAllGlobals(); auth.token = null; });

/** Click a dashboard card (or any "Open X" control) and return the full view it opens. */
async function open(name: string) {
  fireEvent.click(await screen.findByRole("button", { name: `Open ${name}` }));
  return screen.getByRole("dialog", { name: new RegExp(name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i") });
}
const DETAIL = "How the 15-minute rule trades";
const FIFTEEN = BODIES["/api/oil/fifteen-rule"] as Record<string, unknown>;
const boardModel = (version: string, label: string, series: string, n: number, needed: number, net: number,
                    extra: Record<string, unknown> = {}) => ({
  version, label, series, trades: n, net_cents: net, low95: -1.2, paired_low95: null, fill_short: 0, too_few: n < 10,
  progress: { n, needed, legs: { n: false, low95: false, paired: false } },
  account: { start: 20, balance: 21, drawdown: 0.4, bust: false, curve: [20, 20.5, 21], trades_taken: n }, ...extra });
const edge = (p_edge: number, extra: Record<string, unknown> = {}) =>
  ({ edge: { band_lo: -3.2, band_hi: 26, verdict: "inconclusive", family: 6, shrunk_cents: 5, p_edge, ...extra } });
const wti = (models: unknown[]) => ({ series: "KXWTI15M", commodity: "WTI", models });
/** Serve a board (plus any extra overrides) and render the page. */
function page(board: unknown, more: Record<string, unknown> = {}) {
  serve({ "/api/oil/fifteen-rule": { ...FIFTEEN, board }, ...more });
  return render(<MemoryRouter><Strategies /></MemoryRouter>);
}
const scoreboard = () => screen.findByRole("region", { name: "15-minute scoreboard" });
/** Row names, in order, from the button labels ("Name, where: n trades, ..." ). */
const rowLabels = (list: HTMLElement) => within(list).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? "");
const rowNames = (list: HTMLElement) => rowLabels(list).map((l) => l.split(/[,:]/)[0]);
const rowOf = (list: HTMLElement, name: string) => within(list).getByRole("button", { name: new RegExp(`^${name}[,:]`) });

describe("Strategies", () => {
  it("shows the oil schedule scoreboard: boxed numbers, one line per version, detail on click", async () => {
    const pol = (fwd: Record<string, number>, cents: number) => ({
      backdated: { n: 131, cents, ci95_cents: 7.5, usd: 12.83, win_rate: 0.6 }, forward: fwd,
      by_day: { "2026-12-03": 0.74 }, picks_today: { "00-06 ET": ["trend-yes"] } });
    page({ account_start: 20, commodities: [] }, { "/api/oil/schedule-board": { forward_from: "2026-12-12", policies: {
      "frozen schedule (live)": pol({ n: 0 }, 9.79), "frozen schedule, skip chasing fills": pol({ n: 0 }, 11.85) } } });
    const card = await screen.findByRole("region", { name: "Oil schedule — live vs paper versions" });
    expect(within(card).getByText("+9.8¢")).toBeInTheDocument();
    const view = await open("Oil schedule — live vs paper versions");
    expect(within(view).getByText("frozen schedule, skip chasing fills")).toBeInTheDocument();
    expect(within(view).getByText("frozen schedule, skip chasing fills beats live on the replay")).toBeInTheDocument();
    expect(within(view).getByRole("img", { name: "Dollars summed by day, one line per version" })).toBeInTheDocument();
    const row = within(view).getByRole("button", { name: /frozen schedule, skip chasing fills/ });
    fireEvent.click(row);
    expect(row).toHaveAttribute("aria-pressed", "true");
    const figs = within(view).getByRole("region", { name: "frozen schedule, skip chasing fills figures" });
    expect(within(figs).getByText("60%")).toBeInTheDocument();
    expect(within(figs).getByText("+2.1¢")).toBeInTheDocument();
    fireEvent.click(row);
    expect(within(view).queryByRole("region", { name: /figures$/ })).toBeNull();
  });

  it("orders the page: two live cards, the scoreboard, then the bottom cards; the old names are gone", async () => {
    page({ account_start: 20, commodities: [wti([boardModel("v4-edge20-shadow", "x", "KXWTI15M", 20, 100, 4.2, edge(0.8))])] });
    expect(screen.getByRole("heading", { name: "Strategies", level: 1 })).toBeInTheDocument();
    const live = screen.getByRole("region", { name: "Live" });
    for (const name of ["Kalshi live", "Oil schedule — live vs paper versions"]) {
      expect(await within(live).findByRole("region", { name })).toBeInTheDocument();
    }
    const board = await scoreboard();
    const bottom = ["What we learned", "Retired & paused", "Research in progress", DETAIL].map((n) => screen.getByRole("region", { name: n }));
    const before = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(before(live, board)).toBe(true);
    for (const card of bottom) expect(before(board, card)).toBe(true);
    // The old oil & metals cards, shadows list and commodity card are gone; nothing long stays at rest.
    for (const gone of ["15-min oil & gas", "15-min metals", "On trial", "By commodity", "Stock ideas", "WTI hourly strike"]) {
      expect(screen.queryByRole("region", { name: gone })).toBeNull();
    }
    const text = document.body.textContent ?? "";
    for (const old of ["gated", "raw control", "low95", "On trial (shadows)", "By commodity", "Not proven yet"]) expect(text).not.toContain(old);
    expect(screen.queryByRole("region", { name: "15-minute models by commodity" })).toBeNull();
    expect(screen.queryByText(/oil-trend-agree-v1\./)).toBeNull();
    expect(screen.queryByRole("list", { name: "Retired strategies" })).toBeNull();
  });

  it("opens the rule card into the per-series gated/raw breakdown and every block of the old tiles", async () => {
    serve();
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open(DETAIL);
    for (const label of ["WTI", "Brent", "Natural gas"]) expect(within(view).getAllByText(label).length).toBeGreaterThan(0);
    expect(within(view).getByText(/2 gated trades · \+5\.0¢ a contract · 50% win/)).toBeInTheDocument();
    expect(within(view).getByText(/5 gated trades · \+20\.0¢ a contract · 60% win/)).toBeInTheDocument();
    expect(within(view).getByText(/0 gated trades · raw 1 trade · −2\.0¢ a contract/)).toBeInTheDocument();
    for (const title of ["Settlements scoring — the forecasts vs Kalshi's price", "The trade record",
                         "Decisions — every window gets one", "Entry timing — what entering at each minute has paid",
                         "Trading hours vs closed hours", "Each market, gated and raw"]) {
      expect(within(view).getByText(title, { selector: "summary" })).toBeInTheDocument();
    }
    expect(within(view).getAllByText(/Five minutes into each 15-minute window, buy the side/)).toHaveLength(1);
    expect(within(view).getByText(/7 of 300 settled gated trades in 7 separate 15-minute windows/)).toBeInTheDocument();
    expect(within(view).getByText(/still ahead at the low end of its 95% range \(now \+2\.1¢\)/)).toBeInTheDocument();
    expect(within(view).getByText(/2 waiting to settle/)).toBeInTheDocument();
    expect(within(view).getByText(/On the original gross-edge record, kept as a control: 10 trades, \+5\.0¢ a contract, win rate 50%/)).toBeInTheDocument();
    expect(within(view).getByText(/Replay before the rule was fixed: 51 trades, \+9\.7¢ a contract/)).toBeInTheDocument();
    expect(within(view).getByText(/489 windows on record: 56 buys, 433 skipped \(no edge 403, no quote 3, halt 27\)/)).toBeInTheDocument();
    expect(within(view).getByLabelText("Entry timing by minute")).toBeInTheDocument();
    expect(within(view).getByText(/Best entry minute so far: minute 1 of the window \(17 priced entries, \+19\.5¢ a contract after fees\)/)).toBeInTheDocument();
    expect(within(view).getByText(/A real edge should hold while futures trade/)).toBeInTheDocument();
    expect(within(view).getByText("Trading hours vs closed hours", { selector: "summary" })).toBeInTheDocument();
    // The trade record lists the recent trade.
    expect(within(view).getByText(/YES at 40¢ \(model 62%\)/)).toBeInTheDocument();
    // The settlements chart rides in the same view.
    const chart = within(await within(view).findByLabelText("15-minute settlements scoring"));
    expect(chart.getByText(/969 settled/)).toBeInTheDocument();
  });

  it("no longer shows the killed oil shadow, even if a stale payload carries its block", async () => {
    serve({ "/api/oil/fifteen-rule": { ...FIFTEEN,
      shadow: { gate_version: "v2-oil-shadow", prereg_at: "2026-11-09T19:00:00+00:00",
                fresh: { windows: 273, trades: 246, net_per_contract: -0.048, low95: -0.108, win_rate: 0.4 } } } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open(DETAIL);
    expect(within(view).queryByText("Oil shadow — the minute-1 variant")).not.toBeInTheDocument();
  });

  it("puts the decline monitor in the rule view", async () => {
    const cell = (trades: number, pnl: number | null) => ({ trades, pnl_per_trade: pnl });
    serve({ "/api/oil/fifteen-rule": { ...FIFTEEN,
      decline: [{ day: "2026-11-12", series: "Natural gas", live: cell(12, 0.025), blend: cell(4, 0.08), volregime: cell(0, null) }] } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open(DETAIL);
    const table = within(view).getByRole("table", { name: "15-minute decline monitor" });
    expect(within(table).getByText("+2.5¢")).toBeInTheDocument();
    expect(within(table).getByText("+8.0¢")).toBeInTheDocument();
  });

  it("holds the metals breakdown in the rule view", async () => {
    serve({ "/api/oil/fifteen-rule": { ...FIFTEEN,
      metals: { prereg_at: "2026-11-09T19:55:00+00:00", ready_trades: 300,
                by_series: { Gold: { n: 4, net_per_contract: 0.11, win_rate: 0.75 },
                             Silver: { n: 2, net_per_contract: -0.05, win_rate: 0.5 },
                             Copper: { n: 0, net_per_contract: null, win_rate: null } },
                gate: { forward: { n: 4, net_per_contract: 0.1025, win_rate: 0.75 },
                        by_series: { Gold: { n: 3, net_per_contract: 0.13, win_rate: 0.67 },
                                     Silver: { n: 0, net_per_contract: null, win_rate: null },
                                     Copper: { n: 1, net_per_contract: 0.02, win_rate: 1 } } } } } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open(DETAIL);
    for (const label of ["Gold", "Silver", "Copper"]) expect(within(view).getAllByText(label).length).toBeGreaterThan(0);
    expect(within(view).getByText(/3 gated trades · \+13\.0¢ a contract · 67% win/)).toBeInTheDocument();
    expect(within(view).getByText(/0 gated trades · raw 2 trades · −5\.0¢ a contract/)).toBeInTheDocument();
  });

  it("shows metals accruing, with no borrowed numbers, before their first settled trades", async () => {
    const zero = { n: 0, net_per_contract: null, win_rate: null };
    serve({ "/api/oil/fifteen-rule": { ...FIFTEEN,
      metals: { prereg_at: "2026-11-09T19:55:00+00:00", ready_trades: 300,
                by_series: { Gold: zero, Silver: zero, Copper: zero },
                gate: { forward: zero, by_series: { Gold: zero, Silver: zero, Copper: zero } } } } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open(DETAIL);
    expect(within(view).getAllByText(/Accruing — no settled gated trades yet/)).toHaveLength(3);
  });

  it("opens every rule, market by market, from the rule view: ranked models and simulated accounts", async () => {
    page({ account_start: 20, commodities: [
      { series: "KXNATGAS15M", commodity: "Natural gas",
        accuracy: { minute: 5, windows: 851, model_brier: 0.1999, market_brier: 0.1955, diff_lo: 0.001, diff_hi: 0.008,
                    skill_pct: -2.3, read: "Kalshi better" },
        models: [
        boardModel("live", "Live rule", "KXNATGAS15M", 97, 300, 7.8, { fill_short: 1, low95: 1.5, paired_low95: -2,
          progress: { n: 97, needed: 300, legs: { n: false, low95: true, paired: true } },
          ...edge(0.81, { band_lo: -6.4, band_hi: 22.1, family: 1, shrunk_cents: 3.1 }),
          account: { start: 20, balance: 26.31, drawdown: 2.25, bust: false, curve: [20, 22.5, 26.31], trades_taken: 97 } }),
        boardModel("v4-edge20-shadow", "v4-edge20-shadow", "KXNATGAS15M", 8, 100, 4.21),
        boardModel("v4-dead-shadow", "v4-dead-shadow", "KXNATGAS15M", 400, 100, -6, edge(0.1, { band_lo: -12, band_hi: 0.5, verdict: "drop", family: 20, shrunk_cents: -3 })),
      ] } ], verdicts: { "v4-dead-shadow": "killed" } });
    const view = await open(DETAIL);
    const nat = within(view).getByRole("region", { name: "Natural gas models" });
    expect(within(nat).getByText("Main rule")).toBeInTheDocument();
    expect(within(nat).getByText(/97\/300/)).toBeInTheDocument();
    expect(within(nat).getByText(/\$26\.31/)).toBeInTheDocument();
    expect(within(nat).getByText("too few trades")).toBeInTheDocument();
    expect(within(nat).getByText(/fill-short 1/)).toBeInTheDocument();
    expect(within(nat).getByText("paper-edge chance 81%")).toBeInTheDocument();
    expect(within(nat).getByText(/^shrunk \+3\.1/)).toBeInTheDocument();
    expect(within(nat).getByText(/Dropped · 1/)).toBeInTheDocument();
    expect(within(nat).getByText(/Every window \(minute 5, 851\): model vs Kalshi -2\.3%/)).toBeInTheDocument();
    expect(within(nat).getByText("Kalshi better")).toBeInTheDocument();
    for (const el of within(nat).getAllByText("v4-dead-shadow")) expect(el).not.toBeVisible();
  });

  it("opens the retired & paused books: the hourly strike, the gap tracker post-mortem and the sniper", async () => {
    serve();
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const card = screen.getByRole("region", { name: "Retired & paused" });
    expect(within(card).getByText(/WTI hourly strike · Crypto sniper · Kalshi gap tracker/)).toBeInTheDocument();
    const view = await open("Retired & paused");
    expect(within(view).getByRole("list", { name: "Retired strategies" }).lastElementChild?.id).toBe("gap-tracker");
    expect(await within(view).findByText(/2 closed · \+\$80\.50 realized · 50% won/)).toBeInTheDocument();
    expect(within(view).getByText(/1 closed · −\$260\.00 realized · 0% won/)).toBeInTheDocument();
    expect(within(view).getByText(/3 closed · pot \$8,114\.82 of \$10,000/)).toBeInTheDocument();
    expect(within(view).getByText(/Paused · Nov 9, 2026/)).toBeInTheDocument();
    expect(await within(view).findByText(/each desk's fair values graded worse than Kalshi's/)).toBeInTheDocument();
    expect(within(view).getByText(/Brier worse by \+0\.023 on oil and \+0\.002 on crypto/)).toBeInTheDocument();
    expect(within(view).getByText(/Crypto's exits churned: 1 of its 1 trade ended because the model/)).toBeInTheDocument();
    expect(within(view).getAllByText(/fees came out of the trade's P&L, not the test/)).toHaveLength(1);
    expect(within(view).getByText("KXBR-A")).toBeInTheDocument();
    expect(await within(view).findByText(/18,602 graded/)).toBeInTheDocument();
  });

  it("reads each gap desk's record from the server ledger when the payload carries one", async () => {
    serve({ "/api/gaps/desk": { ...(BODIES["/api/gaps/desk"] as Record<string, unknown>),
      ledger_by_category: { oil: { closed: 21, realized: -667.95, win_rate: 0.5238, median_pnl: -12.5 },
                            crypto: { closed: 20, realized: -2509.22, win_rate: 0.2, median_pnl: -95 } } } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open("Retired & paused");
    expect(await within(view).findByText(/21 closed · −\$667\.95 realized · 52% won · typical trade −\$12\.50/)).toBeInTheDocument();
    expect(within(view).getByText(/20 closed · −\$2509\.22 realized · 20% won · typical trade −\$95\.00/)).toBeInTheDocument();
  });

  it("opens what we learned from its one line", async () => {
    serve();
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open("What we learned");
    expect(within(view).getByText(/oil-trend-agree-v1\./)).toBeInTheDocument();
    expect(within(view).getByText(/failed the locked holdout/)).toBeInTheDocument();
  });

  it("lists the research in progress with when each reads", async () => {
    serve();
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const view = await open("Research in progress");
    expect(within(view).getByText(/final-minute lag/)).toBeInTheDocument();
    expect(within(view).getByText("Jan 10")).toBeInTheDocument();
  });

  it("hides the live pilot's dollars from the public and shows them to admin", async () => {
    const pilot = { state: "live", halted: false, halt_reason: null, balance: 9.87, pnl_since_start: -0.13,
                    decisions: 12, fills: 9, live_net_per_contract: 0.02, paper_net_per_contract: 0.05, orders: [] };
    const NAME = "Kalshi live";
    serve({ "/api/kalshi-demo": { state: "ok", live_pilot: { admin_only: true } } });
    const { unmount } = render(<MemoryRouter><Strategies /></MemoryRouter>);
    const pub = screen.getByRole("region", { name: NAME });
    expect(within(pub).getByText("REAL MONEY")).toBeInTheDocument();
    expect(within(pub).getByText("Admin only")).toBeInTheDocument();
    expect(within(pub).getByText(/A \$10 live pilot trades WTI & Brent .* per block of the day/)).toBeInTheDocument();
    expect(within(pub).queryByText("$9.87")).toBeNull();
    expect(within(pub).getByRole("link", { name: /Kalshi live book/ })).toHaveAttribute("href", "/portfolio?book=kalshi");
    const pubView = await open(NAME);
    expect(within(pubView).queryByText("$9.87")).toBeNull();
    unmount();
    auth.token = "t";
    serve({ "/api/kalshi-demo": { state: "ok", live_pilot: pilot } });
    render(<MemoryRouter><Strategies /></MemoryRouter>);
    const admin = screen.getByRole("region", { name: NAME });
    expect(await within(admin).findByText("$9.87")).toBeInTheDocument();
    expect(within(admin).getByText("−$0.13")).toBeInTheDocument();
    const view = await open(NAME);
    expect(within(view).getByText("9 of 12")).toBeInTheDocument();
    expect(within(view).getByText("Running")).toBeInTheDocument();
  });

  it("leads with the oil model's three answers in boxes, WTI and Brent folded into Oil when the pooled card exists", async () => {
    const live = (series: string, n: number, net: number, p: number) => boardModel("live", "Live rule", series, n, 300, net, edge(p));
    page({ account_start: 20, commodities: [
      { series: "OIL", commodity: "Oil (WTI + Brent)", pooled: true, models: [live("OIL", 80, 6, 0.97)] },
      wti([live("KXWTI15M", 40, 5, 0.99)]),
      { series: "KXBRENT15M", commodity: "Brent", models: [live("KXBRENT15M", 40, 7, 0.98)] },
      { series: "KXGOLD15M", commodity: "Gold", models: [live("KXGOLD15M", 30, 2, 0.5)] },
      { series: "KXNATGAS15M", commodity: "Natural gas", models: [live("KXNATGAS15M", 50, -4, 0.3)] }] });
    const model = await screen.findByRole("button", { name: /^Oil model: 80 trades, average \+6\.0¢, chance 97%/ });
    expect(within(model).getByText("+6.0¢")).toBeInTheDocument();
    expect(within(model).getByText("−3.2¢")).toBeInTheDocument();   // the unlucky end of the band
    expect(within(model).getByText("97%")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^WTI model/ })).toBeNull();
    const markets = screen.getByRole("list", { name: "By market" });
    expect(rowNames(markets)).toEqual(["Gold model", "Natural gas model"]);
    const gas = rowOf(markets, "Natural gas model");
    expect(within(gas).getByLabelText("Making money? no")).toBeInTheDocument();
    expect(within(gas).getByLabelText("Clears the 2¢ bar? not yet")).toBeInTheDocument();
    expect(within(gas).getByLabelText("Real, not luck? no")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Tweaks to the oil model" })).toBeNull();
  });

  it("puts the real-price average on the Oil model only, once the real-price test has one", async () => {
    const live = (series: string) => boardModel("live", "Live rule", series, 80, 300, 6, edge(0.9));
    const board = { account_start: 20, commodities: [
      { series: "OIL", commodity: "Oil (WTI + Brent)", pooled: true, models: [live("OIL")] },
      { series: "KXGOLD15M", commodity: "Gold", models: [live("KXGOLD15M")] }] };
    const trial = { id: "oil-real-ask", name: "Oil at the real price", tests: "?", n: 30, needed: 330, unit: "trades",
                    score: -4.1, score_label: "¢ a contract", status: "recording", note: "not bought: 38 no longer worth buying" };
    page(board, { "/api/strategies/trials": { trials: [{ ...trial, n: 29 }] } });
    await screen.findByText(/1 other tests/);
    expect(screen.queryByText(/real price/)).toBeNull();
    cleanup();
    page(board, { "/api/strategies/trials": { trials: [trial] } });
    fireEvent.click(await screen.findByRole("button", { name: /^Oil model: 80 trades/ }));
    expect(screen.getByText(/real price −4\.1¢, 30 trades/)).toBeInTheDocument();
    const view = screen.getByRole("dialog", { name: "Oil model" });
    expect(within(view).getByText(/30 trades were still worth buying and made −4\.1¢ a contract/)).toBeInTheDocument();
    expect(within(view).getByText("not bought: 38 no longer worth buying")).toBeInTheDocument();
  });

  it("never says the running main rule has stopped when its verdict is a drop", async () => {
    page({ account_start: 20, commodities: [
      { series: "KXGOLD15M", commodity: "Gold", models: [boardModel("live", "Live rule", "KXGOLD15M", 300, 300, -4, { ...edge(0.1), verdict: "drop" })] }] });
    fireEvent.click(await screen.findByRole("button", { name: /^Gold model: .*, Dropped$/ }));
    const view = screen.getByRole("dialog", { name: "Gold model" });
    expect(within(view).getByText(/Nothing stops by itself; Kevin decides\./)).toBeInTheDocument();
  });

  it("opens a market's model into its record, then that market's tests, each opening its own record", async () => {
    page({ account_start: 20, verdicts: { "v4-late-window-shadow": "killed" }, commodities: [
      { series: "KXSILVER15M", commodity: "Silver", accuracy: null, models: [
        boardModel("live", "Live rule", "KXSILVER15M", 126, 300, 2, edge(0.72)),
        boardModel("v4-late-window-shadow", "x", "KXSILVER15M", 372, 100, 8.2, edge(0.98))] }] });
    fireEvent.click(await screen.findByRole("button", { name: /^Silver model: / }));
    const view = screen.getByRole("dialog", { name: "Silver model" });
    expect(within(view).getByRole("region", { name: "Silver record" })).toBeInTheDocument();
    const tests = within(view).getByRole("list", { name: "Tests on Silver, most likely real first" });
    expect(rowNames(tests)).toEqual(["Late entry"]);
  });

  it("shows WTI and Brent as their own model boxes when there is no pooled oil card", async () => {
    const live = (series: string) => boardModel("live", "Live rule", series, 40, 300, 5, edge(series === "KXWTI15M" ? 0.9 : 0.8));
    page({ account_start: 20, commodities: [wti([live("KXWTI15M")]),
      { series: "KXBRENT15M", commodity: "Brent", models: [live("KXBRENT15M")] }] });
    expect(await screen.findByRole("button", { name: /^WTI model: / })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Brent model: / })).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "By market" })).toBeNull();
  });

  const RANKED = () => ({ account_start: 20, commodities: [
    { series: "OIL", commodity: "Oil (WTI + Brent)", pooled: true,
      models: [boardModel("live", "Live rule", "OIL", 400, 300, 6, edge(0.99)),
               boardModel("v4-edge20-shadow", "x", "OIL", 140, 100, 11.4, { ...edge(0.95), progress: { n: 12, needed: 100, legs: { n: false, low95: false, paired: false } } })] },
    wti([boardModel("v4-edge20-shadow", "x", "KXWTI15M", 72, 100, 30, edge(0.99)),
         boardModel("v4-no-gold-shadow", "x", "KXWTI15M", 30, 100, 3, edge(0.9)),
         boardModel("v4-spread3-shadow", "x", "KXWTI15M", 25, 100, 2, edge(0.8)),
         boardModel("v4-side50-shadow", "x", "KXWTI15M", 22, 100, 1, edge(0.7)),
         boardModel("v4-per-commodity-shadow", "x", "KXWTI15M", 21, 100, 1, edge(0.65)),
         // Furthest along by progress, lowest chance: ranking by progress would put it first.
         boardModel("v2-blend-shadow", "x", "KXWTI15M", 99, 100, 0.5, { ...edge(0.6), progress: { n: 99, needed: 100, legs: { n: true, low95: false, paired: false } } })]),
    { series: "KXNATGAS15M", commodity: "Natural gas", models: [boardModel("v4-late-window-shadow", "x", "KXNATGAS15M", 60, 100, 9, edge(0.6))] },
    { series: "KXGOLD15M", commodity: "Gold", models: [boardModel("v4-late-window-shadow", "x", "KXGOLD15M", 41, 100, 7.7, edge(0.85))] }] });

  it("lists oil's tweaks by chance, five at rest, each against the oil model; other markets' tweaks under Show all", async () => {
    page(RANKED());
    const list = await screen.findByRole("list", { name: "Tweaks to the oil model" });
    expect(rowNames(list)).toEqual(["20¢ edge or more", "No gold", "Wide quotes only", "Model favors the side", "Best minute per market"]);
    // The pooled oil record, not WTI's, and +5.4¢ over the oil model's +6.0¢.
    expect(rowLabels(list)[0]).toMatch(/^20¢ edge or more, Oil: 140 trades, average \+11\.4¢, chance 95%, Testing$/);
    expect(within(rowOf(list, "20¢ edge or more")).getByText("+5.4¢")).toBeInTheDocument();
    expect(rowLabels(list).join(" ")).not.toMatch(/v\d-|-shadow|Blend with Kalshi/);
    const line = screen.getByRole("button", { name: /Show all/ });
    expect(line).toHaveTextContent("1 more oil tweaks · 1 on other markets");
    fireEvent.click(line);
    const all = within(screen.getByRole("dialog", { name: "Every rule and test" }));
    expect(rowNames(all.getByRole("list", { name: "Tweaks to the oil model" })).at(-1)).toBe("Blend with Kalshi's price");
    expect(rowLabels(all.getByRole("list", { name: "Tweaks on other markets" }))[0]).toMatch(/^Late entry, Gold, best of 2: 41 trades/);
  });

  it("shows three oil tweaks on a phone, still with Show all", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("max-width"), addEventListener: () => {}, removeEventListener: () => {} }));
    page(RANKED());
    const list = await screen.findByRole("list", { name: "Tweaks to the oil model" });
    expect(rowNames(list)).toEqual(["20¢ edge or more", "No gold", "Wide quotes only"]);
    expect(screen.getByRole("button", { name: /3 more oil tweaks/ })).toBeInTheDocument();
  });

  it("takes status only from the lasting verdicts: eligible Propose, killed Dropped, never one market's band", async () => {
    const allLegs = { low95: 2.4, paired_low95: 0.6, progress: { n: 201, needed: 100, legs: { n: true, low95: true, paired: true } } };
    const t = (v: string, p: number, e: Record<string, unknown> = {}) => boardModel(v, v, "KXWTI15M", 201, 100, 9, { ...allLegs, ...edge(p, e) });
    page({ account_start: 20, verdicts: { "v4-no-gold-shadow": "eligible", "v4-late-window-shadow": "killed" }, commodities: [
      { series: "OIL", commodity: "Oil (WTI + Brent)", pooled: true,
        models: [boardModel("live", "Live rule", "OIL", 90, 300, 5, { ...edge(0.9), verdict: "promote" })] },
      { series: "KXGOLD15M", commodity: "Gold", models: [boardModel("live", "Live rule", "KXGOLD15M", 90, 300, -4, { ...edge(0.2), verdict: "drop" })] },
      // The live rule's band says promote, but it has no lasting verdict: still testing.
      { series: "KXNATGAS15M", commodity: "Natural gas", models: [boardModel("live", "Live rule", "KXNATGAS15M", 90, 300, 4, edge(0.8, { verdict: "promote" }))] },
      wti([t("v4-no-gold-shadow", 0.1), t("v4-late-window-shadow", 0.99), t("v4-spread3-shadow", 0.9, { verdict: "promote" }),
           t("v4-side50-shadow", 0.8, { verdict: "drop" })])] });
    const status = (l: string) => l.split(", ").at(-1);
    expect(status((await screen.findByRole("button", { name: /^Oil model/ })).getAttribute("aria-label")!)).toBe("Propose");
    const markets = screen.getByRole("list", { name: "By market" });
    expect(rowLabels(markets).map(status)).toEqual(["Testing", "Dropped"]);
    const tweaks = screen.getByRole("list", { name: "Tweaks to the oil model" });
    // Propose first even with the lowest chance; the band-only promote and drop stay Testing; killed is not at rest.
    expect(rowNames(tweaks)).toEqual(["No gold", "Wide quotes only", "Model favors the side"]);
    expect(rowLabels(tweaks).map(status)).toEqual(["Propose", "Testing", "Testing"]);
    fireEvent.click(screen.getByRole("button", { name: /Show all/ }));
    const dropped = within(screen.getByRole("dialog", { name: "Every rule and test" })).getByRole("list", { name: "Dropped" });
    expect(rowNames(dropped)).toEqual(["Late entry"]);
  });

  it("keeps dropped and too-new rules off the page, counts them, and lists them under Show all", async () => {
    const m = (v: string, n: number, extra: Record<string, unknown>) => boardModel(v, v, "KXWTI15M", n, 100, 3, extra);
    page({ account_start: 20, verdicts: { "v4-edge20-shadow": "killed" }, commodities: [wti([
      m("v4-spread3-shadow", 5, edge(0.5)),            // too few trades
      m("oil-big-gap-v1", 50, { edge: null }),         // under five days: no band yet
      m("v4-no-gold-shadow", 50, {}),                  // old payload: no edge key at all, enough trades
      m("v4-edge20-shadow", 90, edge(0.2))])] });
    const list = await screen.findByRole("list", { name: "Tweaks to the oil model" });
    expect(rowNames(list)).toEqual(["No gold"]);
    expect(within(rowOf(list, "No gold")).getByLabelText("Clears the 2¢ bar? too new")).toBeInTheDocument();
    const line = screen.getByRole("button", { name: /Show all/ });
    expect(line).toHaveTextContent("2 too new to judge · 1 dropped");
    fireEvent.click(line);
    const all = within(screen.getByRole("dialog", { name: "Every rule and test" }));
    expect(rowNames(all.getByRole("list", { name: /^Too new to judge/ })).sort()).toEqual(["15-point gap or more", "Wide quotes only"]);
    expect(rowNames(all.getByRole("list", { name: "Dropped" }))).toEqual(["20¢ edge or more"]);
  });

  it("lists other tests under Show all with the same three statuses", async () => {
    const trial = (id: string, status: string, extra = {}) => ({ id, name: `Test ${id}`, tests: `Does ${id} work?`, n: 3, needed: 10,
      unit: "pairs", score: null, score_label: null, status, note: null, ...extra });
    page({ account_start: 20, commodities: [wti([boardModel("v4-edge20-shadow", "x", "KXWTI15M", 20, 100, 4, edge(0.7))])] },
         { "/api/strategies/trials": { trials: [trial("a", "eligible", { score: 0.8, score_label: "pass rate" }), trial("b", "killed"),
                                                trial("c", "recording", { note: "warming up" }), trial("d", "no_read", { n: null })] } });
    const line = await screen.findByRole("button", { name: /Show all/ });
    await waitFor(() => expect(line).toHaveTextContent("4 other tests"));
    expect(screen.queryByText("Test a")).toBeNull();
    fireEvent.click(line);
    const others = within(screen.getByRole("dialog", { name: "Every rule and test" })).getByRole("list", { name: "Other tests" });
    const item = (n: string) => within(others).getByText(`Test ${n}`).closest("li")!;
    expect(within(item("a")).getByText("Propose")).toBeInTheDocument();
    expect(within(item("a")).getByText("80% pass rate")).toBeInTheDocument();
    expect(within(item("b")).getByText("Dropped")).toBeInTheDocument();
    expect(within(item("c")).getByText("Testing")).toBeInTheDocument();
    expect(within(item("c")).getByText("warming up")).toBeInTheDocument();
    expect(within(item("d")).getByText("Testing")).toBeInTheDocument();
    expect(within(item("d")).getByText("recording, no public read yet")).toBeInTheDocument();
  });

  it("opens a row into its per-market records with the simulated account", async () => {
    page({ account_start: 20, commodities: [
      wti([boardModel("oil-trend-agree-v1", "x", "KXWTI15M", 37, 150, 4, edge(0.9))]),
      { series: "KXBRENT15M", commodity: "Brent", models: [boardModel("oil-trend-agree-v1", "x", "KXBRENT15M", 20, 150, -2, edge(0.4))] }] });
    const list = await screen.findByRole("list", { name: "Tweaks to the oil model" });
    fireEvent.click(rowOf(list, "Agrees with last move"));
    const view = screen.getByRole("dialog", { name: /Agrees with last move/ });
    expect(within(view).getByRole("region", { name: "WTI record" })).toBeInTheDocument();
    expect(within(view).getByRole("region", { name: "Brent record" })).toBeInTheDocument();
    expect(within(view).getAllByText(/Simulated account/)).toHaveLength(2);
    expect(within(view).getAllByText(/37 trades/).length).toBeGreaterThan(0);
  });

  it("says the scoreboard is unavailable when the board is missing or empty", async () => {
    serve();
    const { unmount } = render(<MemoryRouter><Strategies /></MemoryRouter>);
    expect(within(await scoreboard()).getByText("Scoreboard unavailable.")).toBeInTheDocument();
    unmount();
    page({ account_start: 20, commodities: [] });
    expect(within(await scoreboard()).getByText("Scoreboard unavailable.")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Tweaks to the oil model" })).toBeNull();
  });
});

describe("RuleRecord", () => {
  it("shows the full account record: win rate, return, peak, drawdown and each day", async () => {
    const { RuleRecord } = await import("@/pages/strategies/Scoreboard");
    render(<RuleRecord m={{
      version: "v4-side50-shadow", label: "", series: "OIL", trades: 4, net_cents: 9.6, low95: 3.6, paired_low95: -0.5,
      fill_short: 0, too_few: false, wins: 3, progress: { n: 4, needed: 610, legs: { n: false, low95: true, paired: false } },
      account: { start: 20, balance: 23, drawdown: 1.5, bust: false, curve: [20, 22, 20.5, 24, 23], trades_taken: 4 },
      daily: [["2026-12-04", 3, 40], ["2026-12-07", 1, -20]] }} />);
    expect(screen.getByText("75%")).toBeInTheDocument();
    expect(screen.getByText("+15%")).toBeInTheDocument();
    expect(screen.getByText("$24.00")).toBeInTheDocument();
    expect(screen.getAllByText("+$0.40").length).toBeGreaterThan(0);
    expect(screen.getAllByText("−$0.20").length).toBeGreaterThan(0);
    expect(screen.getByText("$23.00")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Running total by day, 2 days/ })).toBeInTheDocument();
  });
});

describe("ModelVsKalshi", () => {
  it("counts the days the model beat Kalshi and reads the last three", async () => {
    const { ModelVsKalshi } = await import("@/pages/strategies/Scoreboard");
    render(<ModelVsKalshi acc={{ minute: 5, windows: 300, model_brier: 0.19, market_brier: 0.19, diff_lo: -0.01, diff_hi: 0.01,
      skill_pct: 0, read: "no clear difference",
      daily: [["2026-12-01", 100, -0.009], ["2026-12-02", 100, -0.004], ["2026-12-03", 100, 0.008], ["2026-12-04", 100, 0.002]] }} />);
    expect(screen.getByText("model better on 2 of 4 days")).toBeInTheDocument();
    expect(screen.getByText("model better")).toBeInTheDocument();
  });
});

describe("MetalsRisingCard", () => {
  it("shows the skipped bets' cents and the verdict, and nothing without a block", async () => {
    const { MetalsRisingCard } = await import("@/pages/Strategies");
    const { container } = render(<MetalsRisingCard m={undefined} />);
    expect(container.textContent).toBe("");
    const s = (n: number, cents: number) => ({ n, cents, win_rate: 0.5, usd: (n * cents) / 100 });
    render(<MemoryRouter><MetalsRisingCard m={{ from: "2026-12-16", all: s(30, 8), kept: s(18, 14), skipped: s(12, -1.5),
      skipped_band: { verdict: "drop", trades_at: 12 } }} /></MemoryRouter>);
    expect(screen.getByText("−1.5¢")).toBeTruthy();
    expect(screen.getByText(/kept \+14(\.0)?¢ · 30 bets/)).toBeTruthy();
  });
});

describe("NewMarketsCard", () => {
  it("leads with the S&P early rule and lists every new market, nothing without a block", async () => {
    const { NewMarketsCard } = await import("@/pages/Strategies");
    const { container } = render(<NewMarketsCard m={undefined} />);
    expect(container.textContent).toBe("");
    const s = (n: number, cents: number) => ({ n, cents, win_rate: 0.5, usd: (n * cents) / 100,
      band: { verdict: "inconclusive" as const, trades_at: null } });
    render(<MemoryRouter><NewMarketsCard m={{ from: "2026-12-16", markets: [
      { series: "KXINX15M", label: "S&P 500", side50: s(6, 12.5), trend: s(4, -3) },
      { series: "KXUSDJPY15M", label: "USD/JPY", side50: s(20, -9), trend: s(15, -5) },
    ] }} /></MemoryRouter>);
    expect(screen.getAllByText("+12.5¢").length).toBeGreaterThan(0);
    expect(screen.getByText(/45 bets across all four/)).toBeTruthy();
  });
});

describe("MarketLines", () => {
  it("shows one line per market with its best challenger, and opens every rule plus the auto-pick", async () => {
    const { MarketLines, scoreRows } = await import("@/pages/strategies/Scoreboard");
    const card = { series: "KXSILVER15M", commodity: "Silver", accuracy: null, models: [
      boardModel("live", "Live rule", "KXSILVER15M", 158, 300, 4.1, edge(0.8)),
      boardModel("v8-silver-late-shadow", "x", "KXSILVER15M", 107, 100, 8.5, edge(0.97)),
      boardModel("v4-late-window-shadow", "x", "KXSILVER15M", 120, 100, 1, edge(0.4))],
      auto_pick: { picker_cents: 8.3, picker_trades: 443, main_cents: 4.1, main_trades: 158, switches: 4,
                   current: "v8-silver-late-shadow", current_label: "late", suggest: null } };
    const board = { commodities: [card], account_start: 20 } as never;
    const { main } = scoreRows(board);
    render(<MarketLines rows={main} cards={[card] as never} />);
    const list = screen.getByRole("list", { name: "By market" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(list.textContent).toContain("2 tests");
    expect(list.textContent).toContain("97% sure");
    fireEvent.click(within(list).getByRole("button"));
    expect(await screen.findByText(/Auto-pick \(paper\) holds/)).toBeTruthy();
    expect(screen.getByRole("list", { name: "Tests on Silver, most likely real first" })).toBeTruthy();
  });
});

test("Show all lists the tests that have their own cards", () => {
  const s = { n: 3, cents: 5 };
  const x = extraTests({ forward_from: "2026-12-12", policies: { "frozen schedule (live)": { forward: s, backdated: s, by_day: {}, picks_today: "" } },
    metals_rising: { from: "2026-12-16", all: s, kept: s, skipped: { n: 0 } },
    new_markets: { from: "2026-12-16", markets: [{ series: "KXINX15M", label: "S&P 500", side50: s, trend: { n: 0 } }] } });
  expect(x.map((t) => t.rows.length)).toEqual([1, 3, 4]);
  expect(x[1].rows.map((r) => r.name)).toEqual(["Metals: skip NO after a 15-min rise", "S&P 500, early 50%+", "S&P 500, trend"]);
});
