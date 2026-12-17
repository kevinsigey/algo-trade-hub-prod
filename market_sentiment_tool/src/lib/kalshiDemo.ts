/** Payload of GET /api/kalshi-demo. The page reads only live_pilot (admin-only); the demo fields ride along unused. */

/** The live micro-pilot's scoreboard (issue #590): the oil & gas raw
 * rule on Kevin's LIVE Kalshi account. Attached to every payload shape
 * by the endpoint; the lane is independent of the demo connection. */
export interface KalshiLivePilot {
  state: "live" | "halted" | "not_enabled" | "unavailable";
  real_money: boolean;
  enabled: boolean;
  halted: boolean;
  halt_reason: string | null;
  balance: number | null;
  balance_at?: string | null;
  /** Open positions at market value, from the last pass's balance read. */
  positions_usd?: number | null;
  /** Account value (cash + open positions) over time, oldest first; cash only before Dec 8. */
  value_curve?: { t: string; usd: number }[];
  pnl_since_start: number | null;
  /** The rule the lane trades now; its stats below cover this rule only (P&L since start covers all). */
  rule?: { lane: string; name: string; detail: string; since: string } | null;
  pnl_this_rule?: number | null;
  decisions: number;
  fills: number;
  fill_rate: number | null;
  mean_slippage_cents: number | null;
  settled: number;
  live_net_per_contract: number | null;
  live_low95_cents: number | null;
  paper_net_per_contract: number | null;
  paper_low95_cents: number | null;
  latency_median_s: number | null;
  gates: {
    execution: { state: string; fills: number; bar: number; mean_slippage_cents: number | null };
    edge: { state: string; settled: number; bar: number; low95_cents: number | null; stage3_unlocked: boolean };
  };
  daily_stop_usd: number;
  day_cap_usd?: number;
  floor_usd: number;
  /** Today's spend against the daily limit (resets midnight ET); absent on old payloads. */
  spend_limit_usd?: number;
  spend_today_usd?: number;
  /** Skip-if-price-fell shadow (#625): display only, absent on old payloads. */
  fell_shadow?: {
    threshold: number;
    prereg_at: string;
    forward: FellShadowBlock;
    in_sample: FellShadowBlock;
    saved_lo_cents?: number | null;
    saved_hi_cents?: number | null;
    verdict?: string;
  };
  /** Market-confirms paper shadow (#619 follow-up): display only, absent on old payloads. */
  confirm_shadow?: {
    observed: number;
    confirmed: number;
    settled: number;
    wins: number;
    pnl_usd: number;
    net_per_contract_cents: number | null;
    band_lo_cents: number | null;
    band_hi_cents: number | null;
    verdict: string;
  } | null;
  orders: Array<{
    lane?: string | null;
    id: number | null;
    created_at: string | null;
    series: string;
    ticker: string;
    side: string;
    status: string;
    skip_reason: string | null;
    last_error?: string | null;
    contracts_requested: number | null;
    contracts_filled: number;
    frozen_quote: number | null;
    live_ask: number | null;
    fill_price: number | null;
    fee_usd: number | null;
    outcome: number | null;
    pnl: number | null;
    paper_pnl: number | null;
    window_close: string | null;
    /** Decision-to-send seconds, and sends (2 = re-crossed); absent on old payloads. */
    latency_s?: number | null;
    attempts?: number | null;
  }>;
}

export interface FellShadowBlock {
  settled_fills: number;
  flagged: number;
  flagged_pnl: number;
  flagged_wins: number;
  live_pnl: number;
  shadow_pnl: number;
}

/** What a public (non-admin) request gets: the live pilot is Kevin-only. */
export interface KalshiLivePilotAdminOnly {
  admin_only: true;
}

export interface KalshiDemoPayload {
  state: string;
  live_pilot?: KalshiLivePilot | KalshiLivePilotAdminOnly | null;
}
