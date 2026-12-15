import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

import Portfolio from "@/pages/Portfolio";
import { valueInRange } from "@/pages/KalshiLiveBook";

vi.mock("@/lib/supabase", () => ({
  supabase: {
    auth: {
      getSession: async () => ({ data: { session: null } }),
      onAuthStateChange: () => ({ data: { subscription: { unsubscribe() {} } } }),
    },
  },
}));

const PILOT = {
  state: "live", real_money: true, enabled: true, halted: false, halt_reason: null,
  balance: 10.25, balance_at: "2026-11-24T15:00:00Z", pnl_since_start: 0.57,
  decisions: 1, fills: 1, fill_rate: 1, mean_slippage_cents: 1, settled: 1,
  live_net_per_contract: 0.57, live_low95_cents: null, paper_net_per_contract: 0.58,
  paper_low95_cents: null, latency_median_s: 120,
  gates: {
    execution: { state: "pending", fills: 1, bar: 50, mean_slippage_cents: null },
    edge: { state: "pending", settled: 1, bar: 150, low95_cents: null, stage3_unlocked: false },
  },
  daily_stop_usd: 2, floor_usd: 5,
  orders: [{
    id: 7, created_at: "2026-11-24T15:00:00Z", series: "KXWTI15M", ticker: "KXWTI15M-26NOV241000-00",
    side: "yes", status: "settled", skip_reason: null, contracts_requested: 1, contracts_filled: 1,
    frozen_quote: 0.4, live_ask: 0.41, fill_price: 0.41, fee_usd: 0.02, outcome: 1, pnl: 0.57,
    paper_pnl: 0.58, window_close: "2026-11-24T15:15:00Z",
  }],
};

function show(pilot: unknown) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => new Response(
    JSON.stringify(String(input).includes("/api/kalshi-demo")
      ? { state: "not_connected", demo: true, note: "n", live_pilot: pilot }
      : { books: [] }), { status: 200 })));
  render(<MemoryRouter initialEntries={["/portfolio?book=kalshi"]}><Portfolio /></MemoryRouter>);
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Kalshi live book", () => {
  it("headlines Performance with the account value (cash + open positions) and charts its curve", async () => {
    show({ ...PILOT, positions_usd: 0.16, value_curve: [
      { t: "2026-11-24T15:00:00Z", usd: 10.04 }, { t: "2026-12-08T19:30:00Z", usd: 10.41 }] });
    expect(await screen.findByText("$10.41")).toBeInTheDocument();
    expect(screen.getAllByRole("meter", { name: "Fill rate" }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("meter", { name: "Edge gate" })).toHaveAttribute("aria-valuemax", "150");
  });

  it("meters what is left of the daily spend limit", async () => {
    show({ ...PILOT, spend_limit_usd: 25, spend_today_usd: 18.4 });
    expect(await screen.findByText("$6.60 of $25.00 left")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Daily spend limit" })).toHaveAttribute("aria-valuenow", "6.6");
  });

  it("meters progress to $2 bets: settled trades and balance", async () => {
    show(PILOT);
    expect(await screen.findByText("1/150 trades · $10.25/$45")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "$2 bets unlock" })).toHaveAttribute("aria-valuemax", "150");
  });

  it("shows a dash, not a line, with fewer than 2 account-value points", async () => {
    show({ ...PILOT, value_curve: [] });
    expect((await screen.findAllByText("$10.25")).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1);
  });

  it("headlines Trades with the fill count and win/loss, lists only fills, skipped orders behind a toggle", async () => {
    const skipped = { ...PILOT.orders[0], id: 8, status: "skipped_no_depth", skip_reason: "no_depth", contracts_filled: 0, pnl: null, fill_price: null };
    show({ ...PILOT, orders: [skipped, ...PILOT.orders] });
    expect(await screen.findByText("1 won · 0 lost · 0 open")).toBeInTheDocument();
    expect(screen.getByText("WTI 15m · 10:00 · YES 41¢")).toBeInTheDocument();
    expect(screen.queryByText(/skipped/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open Trades" }));
    expect(screen.getByText(/1 trades · 1 settled · P&L/)).toBeInTheDocument();
    expect(screen.queryByText("skipped no depth")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show 1 orders that did not fill" }));
    expect(screen.getByText("skipped no depth")).toBeInTheDocument();
  });

  it("tags each order with the rule that placed it and splits P&L by rule", async () => {
    const old = { ...PILOT.orders[0], id: 9, lane: "live-side50-v1", pnl: -0.5 };
    const now = { ...PILOT.orders[0], id: 10, lane: "live-trend-v1", pnl: 0.4 };
    // The time-of-day schedule tags by ET hour: 14:30 UTC is 9:30 ET (morning, trend NO).
    const sched = { ...PILOT.orders[0], id: 11, lane: "live-schedule-v1", side: "no",
                    created_at: "2026-12-14T14:30:00+00:00", pnl: 0.3 };
    show({ ...PILOT, orders: [sched, now, old] });
    fireEvent.click(await screen.findByRole("button", { name: "Open Trades" }));
    expect(screen.getByText(/Trend-agree \(Dec 10–12\): 1 trades/)).toBeInTheDocument();
    expect(screen.getByText(/Side50 \(Dec 5–10\): 1 trades/)).toBeInTheDocument();
    expect(screen.getByText(/Trend NO \(morning\): 1 trades/)).toBeInTheDocument();
    expect(screen.getAllByText("Trend-agree (Dec 10–12)").length).toBe(1);
  });

  it("renders the tab link with its REAL MONEY badge", async () => {
    show({ admin_only: true });
    const link = await screen.findByRole("link", { name: /Kalshi live/ });
    expect(link).toHaveAttribute("href", "/portfolio?book=kalshi");
    expect(within(link).getByText("REAL MONEY")).toBeInTheDocument();
  });

  it("admin payload shows balance, state and the orders table", async () => {
    show(PILOT);
    expect(await screen.findByText("WTI 15m · 10:00 · YES 41¢")).toBeInTheDocument();
    expect(screen.getAllByText("$10.25").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Running")).toBeInTheDocument();
    // The trades table is the Trades card's open view.
    fireEvent.click(screen.getByRole("button", { name: "Open Trades" }));
    expect(screen.getByText("KXWTI15M-26NOV241000-00")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Slippage" })).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("1.0¢")).toBeInTheDocument();
  });

  it("the Performance full view charts the account and splits P&L by rule and by market", async () => {
    const o = (id: number, series: string, side: string, pnl: number | null, created_at: string) => ({
      ...PILOT.orders[0], id, series, side, pnl, created_at, ticker: `${series}-${id}`, lane: "live-schedule-v1" });
    show({ ...PILOT, value_curve: [{ t: "2026-12-14T15:00:00Z", usd: 12 }, { t: "2026-12-14T16:00:00Z", usd: 13 }],
           orders: [o(1, "KXWTI15M", "no", 0.6, "2026-12-14T16:00:00Z"),       // 11 ET: Trend NO (morning)
                    o(2, "KXBRENT15M", "no", -0.2, "2026-12-14T16:30:00Z"),
                    o(3, "KXGOLD15M", "no", 0.5, "2026-12-15T01:30:00Z"),       // metals, any hour
                    o(4, "KXSILVER15M", "no", null, "2026-12-15T02:00:00Z")] });
    fireEvent.click(await screen.findByRole("button", { name: "Open Performance" }));
    expect(screen.getByRole("img", { name: "Live account value over time" })).toBeInTheDocument();
    const rule = screen.getByRole("region", { name: "By rule" });
    const morning = within(rule).getByText("Trend NO (morning)").closest("tr") as HTMLElement;
    expect(within(morning).getByText("1/2")).toBeInTheDocument();
    expect(within(morning).getByText("+$0.40")).toBeInTheDocument();
    const metals = within(rule).getByText("Metals NO (gold, silver)").closest("tr") as HTMLElement;
    expect(within(metals).getByText("2")).toBeInTheDocument();     // two trades, one settled
    const market = screen.getByRole("region", { name: "By market" });
    expect(within(market).getByText("Gold 15m · NO")).toBeInTheDocument();
    expect(within(market).getByText("WTI 15m · NO")).toBeInTheDocument();
  });

  it("the Performance full view shows the skip-if-price-fell shadow line", async () => {
    const block = (n: number) => ({ settled_fills: n, flagged: 1, flagged_pnl: -0.55, flagged_wins: 0,
                                    live_pnl: -1.1, shadow_pnl: -0.55 });
    show({ ...PILOT, fell_shadow: { threshold: 0.05, prereg_at: "2026-12-01T06:00:00Z",
                                    forward: block(2), in_sample: block(19) } });
    fireEvent.click(await screen.findByRole("button", { name: "Open Performance" }));
    expect(screen.getByText(/Skip-if-price-fell shadow \(5¢\): would skip 1 of 2 fills/)).toBeInTheDocument();
    expect(screen.getByText(/before prereg \(not counted\): would skip 1 of 19 fills/)).toBeInTheDocument();
  });

  it("the skip-if-price-fell line says why it is empty while live trading is off", async () => {
    const none = { settled_fills: 0, flagged: 0, flagged_pnl: 0, flagged_wins: 0, live_pnl: 0, shadow_pnl: 0 };
    show({ ...PILOT, fell_shadow: { threshold: 0.05, prereg_at: "2026-12-01T06:00:00Z", forward: none, in_sample: none } });
    fireEvent.click(await screen.findByRole("button", { name: "Open Performance" }));
    expect(screen.getByText(/no settled live fills since it started; it only records while live trading is on/)).toBeInTheDocument();
  });

  it("the Performance full view shows the market-confirms shadow line", async () => {
    show({ ...PILOT, confirm_shadow: { observed: 30, confirmed: 18, settled: 12, wins: 8, pnl_usd: 0.4,
                                       net_per_contract_cents: 3.3, band_lo_cents: -9.1, band_hi_cents: 15.7, verdict: "recording" } });
    fireEvent.click(await screen.findByRole("button", { name: "Open Performance" }));
    expect(screen.getByText(/Market-confirms shadow \(paper\): 18 of 30 decisions confirmed · 12 settled · net \+3\.3¢\/contract · band -9\.1¢…\+15\.7¢ · recording/)).toBeInTheDocument();
  });

  it("names the rule the live lane is running", async () => {
    show({ ...PILOT, rule: { lane: "live-side50-v1", name: "Model favors the side (v4-side50)",
                             detail: "Oil only.", since: "2026-12-05" } });
    expect(await screen.findByText("Running rule")).toBeInTheDocument();
    expect(screen.getAllByText("Model favors the side (v4-side50)").length).toBeGreaterThan(0);
  });

  it("admin_only payload shows the sign-in line", async () => {
    show({ admin_only: true });
    expect(await screen.findByText("Live pilot: sign in as admin to see the real-money account.")).toBeInTheDocument();
  });

  it("empty state explains why there are no orders", async () => {
    show({ ...PILOT, orders: [] });
    expect(await screen.findByText(/No fills yet\..*the lane only buys when the oil & gas rule clears its 10-point bar\./)).toBeInTheDocument();
  });
});

describe("Didn't fill reasons", () => {
  it("names exchange refusals by their code and counts by reason", async () => {
    const { missReason, missCounts } = await import("@/pages/KalshiLiveBook");
    const base = { id: 1, ticker: "KXWTI15M-26DEC081200-00", series: "KXWTI15M", side: "yes",
                   contracts_filled: 0, created_at: null } as never;
    const refused = { ...(base as object), status: "failed", skip_reason: "placement_interrupted",
                      last_error: 'Kalshi write failed: HTTP 400 -- {"error":{"code":"insufficient_balance"}}' } as never;
    const missed = { ...(base as object), status: "unfilled", skip_reason: "ioc_unfilled", last_error: null } as never;
    expect(missReason(refused)).toBe("refused: insufficient balance");
    expect(missReason(missed)).toBe("ioc unfilled");
    expect(missCounts([refused, refused, missed])).toEqual([
      { reason: "refused: insufficient balance", n: 2 }, { reason: "ioc unfilled", n: 1 }]);
  });
});

describe("valueInRange", () => {
  const curve = [
    { t: "2026-12-01T15:00:00Z", usd: 10 },
    { t: "2026-12-14T15:00:00Z", usd: 20 },
    { t: "2026-12-15T04:00:00Z", usd: 21 },   // Dec 14, 11 PM ET: yesterday
    { t: "2026-12-15T14:00:00Z", usd: 24 },   // Dec 15, 9 AM ET
    { t: "2026-12-15T17:00:00Z", usd: 26 },
  ];
  const now = new Date("2026-12-15T18:00:00Z");  // 1 PM ET
  it("Today starts at midnight ET, carrying in the last point before it", () => {
    expect(valueInRange(curve, "Today", now).map((p) => p.usd)).toEqual([21, 24, 26]);
  });
  it("1W keeps a week plus the carried-in point; All keeps everything", () => {
    expect(valueInRange(curve, "1W", now).map((p) => p.usd)).toEqual([10, 20, 21, 24, 26]);
    expect(valueInRange(curve, "All", now)).toHaveLength(5);
  });
});
