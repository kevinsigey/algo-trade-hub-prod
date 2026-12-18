import { useEffect, useMemo, useState } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { sessionToken } from "@/components/RequireAdmin";
import { TradingToggle } from "@/components/TradingToggle";
import { GET_JSON_TIMEOUT_MS, getJson } from "@/lib/getJson";
import { fmtUsd, tone } from "@/lib/paperPortfolio";
import { DashCard, Fig, PEEK, PeekRows, REFRESH_MS, Segments, Spark } from "@/pages/portfolio/shared";
import type { FellShadowBlock, KalshiDemoPayload, KalshiLivePilot, KalshiLivePilotAdminOnly } from "@/lib/kalshiDemo";

export const REAL_MONEY_BADGE = "rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300";
const money = (v: number | null | undefined) => fmtUsd(v);
const signed = (v: number | null | undefined) => fmtUsd(v, { signed: true });
const pct = (v: number | null | undefined) =>
  v == null || !Number.isFinite(v) ? "—" : `${Math.round(v * 100)}%`;

const ET = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York", month: "short", day: "numeric",
  hour: "numeric", minute: "2-digit", hour12: true,
});
const et = (iso: string | null) => (iso ? `${ET.format(new Date(iso))} ET` : "—");
const cents = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(0)}¢`);
// PREREG_AT: the deploy of PR #591 (issue #590) -- the live record starts here.
const LIVE_SINCE = "2026-11-24T14:21:37Z";

/** The live micro-pilot's scoreboard (issue #590): the oil & gas raw
 * rule on the LIVE Kalshi account. Real money — the badge and the
 * halt state are the point of the card. */
export function LivePilotCard({ pilot }: { pilot: KalshiLivePilot | KalshiLivePilotAdminOnly | null | undefined }) {
  if (!pilot) return null;
  if ("admin_only" in pilot) {
    return <p className="mb-3 text-xs text-slate-500">Live pilot: admin only</p>;
  }
  if (pilot.state === "unavailable") return null;
  const cents = (v: number | null | undefined) =>
    v == null || !Number.isFinite(v) ? "—" : `${v.toFixed(1)}¢`;
  const stat = (label: string, value: string, cls = "text-white") => (
    <div key={label}>
      <dt className="truncate text-[11px] text-slate-500">{label}</dt>
      <dd className={`text-sm font-semibold tabular-nums ${cls}`}>{value}</dd>
    </div>
  );
  const stateLine = pilot.halted
    ? `Halted — ${pilot.halt_reason ?? "halted"}`
    : pilot.state === "live" ? "Live" : "Not enabled";
  const gate = pilot.gates;
  return (
    <div className="mt-2 rounded-xl border border-slate-800 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-white" title={pilot.rule?.detail}>Live pilot — {pilot.rule?.name ?? "oil & gas raw rule"}</span>
        <span className="rounded border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-xs font-semibold text-rose-300">REAL MONEY</span>
        <span className={`text-xs font-medium ${pilot.halted ? "text-rose-300" : "text-slate-400"}`}>{stateLine}</span>
        <span className="ml-auto"><TradingToggle halted={pilot.halted} reason={pilot.halt_reason} /></span>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {stat("Live balance", money(pilot.balance))}
        {stat("P&L since start", signed(pilot.pnl_since_start), tone(pilot.pnl_since_start))}
        {stat("P&L this rule", signed(pilot.pnl_this_rule), tone(pilot.pnl_this_rule))}
        {stat("Fill rate", `${pilot.fills}/${pilot.decisions} · ${pct(pilot.fill_rate)}`)}
        {stat("Mean slippage vs paper", cents(pilot.mean_slippage_cents))}
        {stat("Live net / contract", signed(pilot.live_net_per_contract), tone(pilot.live_net_per_contract))}
        {stat("Live low95", cents(pilot.live_low95_cents))}
        {stat("Paper twin net / contract", signed(pilot.paper_net_per_contract), tone(pilot.paper_net_per_contract))}
        {stat("Paper twin low95", cents(pilot.paper_low95_cents))}
        {stat("Settled trades", String(pilot.settled))}
        {stat("Latency median", pilot.latency_median_s == null ? "—" : `${pilot.latency_median_s.toFixed(0)}s`)}
        {stat("Execution gate (50 fills)", `${gate.execution.state} · ${gate.execution.fills}/${gate.execution.bar}`)}
        {stat("Edge gate (150 settled)", `${gate.edge.state} · ${gate.edge.settled}/${gate.edge.bar}${gate.edge.stage3_unlocked ? " · stage 3 unlocked" : ""}`)}
      </dl>
      {pilot.fell_shadow && <FellShadowLine shadow={pilot.fell_shadow} />}
      {pilot.confirm_shadow && <ConfirmShadowLine shadow={pilot.confirm_shadow} />}
    </div>
  );
}

const signedCents = (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}¢`;
/** The anytime band a paper test is judged on; it needs 5 days of trades. */
const bandText = (lo?: number | null, hi?: number | null) =>
  lo == null || hi == null ? "band needs 5 days" : `band ${signedCents(lo)}…${signedCents(hi)}`;

/** One line for the skip-if-price-fell shadow (#625): forward fills since the prereg, in-sample beside it. */
function FellShadowLine({ shadow }: { shadow: NonNullable<KalshiLivePilot["fell_shadow"]> }) {
  const part = (b: FellShadowBlock) =>
    `would skip ${b.flagged} of ${b.settled_fills} fills · shadow P&L ${signed(b.shadow_pnl)} vs live ${signed(b.live_pnl)}`;
  return (
    <p className="mt-3 text-xs text-slate-400">
      Skip-if-price-fell shadow ({Math.round(shadow.threshold * 100)}¢): {shadow.forward.settled_fills
        ? <>{part(shadow.forward)} · saved per skip {bandText(shadow.saved_lo_cents, shadow.saved_hi_cents)} · {shadow.verdict ?? "recording"}</>
        : "no settled live fills since it started; it only records while live trading is on"}
      <span className="text-slate-500"> · before prereg (not counted): {part(shadow.in_sample)}</span>
    </p>
  );
}

/** One line for the market-confirms paper shadow: buys only when the live ask rose above the frozen quote. */
function ConfirmShadowLine({ shadow }: { shadow: NonNullable<KalshiLivePilot["confirm_shadow"]> }) {
  return (
    <p className="mt-1 text-xs text-slate-400">
      Market-confirms shadow (paper): {shadow.confirmed} of {shadow.observed} decisions confirmed · {shadow.settled} settled
      {" "}· net {shadow.net_per_contract_cents == null ? "—" : signedCents(shadow.net_per_contract_cents)}/contract
      {" "}· {bandText(shadow.band_lo_cents, shadow.band_hi_cents)} · {shadow.verdict}
    </p>
  );
}

/** Which rule placed an order: every row carries the lane it was placed under. */
const LANE_RULES: Record<string, string> = {
  "live-raw-v1": "Raw (Nov 24–30)",
  "live-side50-v1": "Side50 (Dec 5–10)",
  "live-trend-v1": "Trend-agree (Dec 10–12)",
};
/** The live time-of-day schedule (Dec 12–), by ET hour of the order: the lane's
 *  SCHEDULE in kalshi_live_lane.py. */
const SCHEDULE_RULES: [number, number, string][] = [
  [0, 6, "Trend YES (night)"], [6, 12, "Trend NO (morning)"],
  [12, 18, "Side50 NO (afternoon)"], [18, 24, "Side50 YES (evening)"],
];
const etHour = (iso: string) =>
  Number(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", hourCycle: "h23" }).format(new Date(iso)));
/** Gold and silver NO, from either live-price rule (Dec 14–). */
const METALS_NO = new Set(["KXGOLD15M", "KXSILVER15M"]);
/** WTI YES from either live-price rule, any hour (Dec 18–); Brent keeps the schedule. */
const WTI_YES_FROM = "2026-12-18T15:00:00Z";
export const ruleOf = (lane?: string | null, createdAt?: string | null, series?: string | null, side?: string | null) => {
  if (series && METALS_NO.has(series)) return "Metals NO (gold, silver)";
  if (series === "KXWTI15M" && side === "yes" && createdAt && createdAt >= WTI_YES_FROM) return "WTI YES (any hour)";
  if (!lane) return "—";
  if (lane === "live-schedule-v1" && createdAt) {
    const h = etHour(createdAt);
    return SCHEDULE_RULES.find(([lo, hi]) => lo <= h && h < hi)?.[2] ?? lane;
  }
  return LANE_RULES[lane] ?? lane;
};

export type Tally = { rule: string; fills: number; won: number; settled: number; pnl: number };
/** Fills, wins and settled P&L per key, in first-seen order. */
export function tally(orders: KalshiLivePilot["orders"], keyOf: (o: Order) => string): Tally[] {
  const out = new Map<string, Tally>();
  for (const o of orders) {
    if (o.contracts_filled <= 0) continue;
    const r = keyOf(o);
    const row = out.get(r) ?? { rule: r, fills: 0, won: 0, settled: 0, pnl: 0 };
    row.fills += 1;
    if (o.pnl != null) { row.settled += 1; row.pnl += o.pnl; if (o.pnl > 0) row.won += 1; }
    out.set(r, row);
  }
  return [...out.values()];
}
/** Fills and settled P&L per rule, in first-seen order. */
export const byRule = (orders: KalshiLivePilot["orders"]) => tally(orders, (o) => ruleOf(o.lane, o.created_at, o.series));
/** Per market and side ("Brent 15m · YES"): where the money is made. */
export const byMarket = (orders: KalshiLivePilot["orders"]) =>
  tally(orders, (o) => marketName({ ...o, ticker: "", fill_price: null }));

export function OrdersTable({ orders }: { orders: KalshiLivePilot["orders"] }) {
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="w-full min-w-[56rem] text-xs tabular-nums">
        <thead><tr className="text-left text-slate-500">
          {["Time", "Rule", "Market", "Side", "Status"].map((h) => <th key={h} scope="col" className="pb-1 pr-2 font-medium">{h}</th>)}
          {["Contracts", "Paper price", "Fill", "Slippage", "Latency"].map((h) => <th key={h} scope="col" className="pb-1 pr-2 text-right font-medium">{h}</th>)}
          <th scope="col" className="pb-1 pr-2 font-medium">Outcome</th>
          <th scope="col" className="pb-1 text-right font-medium">P&amp;L</th>
        </tr></thead>
        <tbody>
          {orders.map((o) => {
            const slip = o.fill_price != null && o.frozen_quote != null ? (o.fill_price - o.frozen_quote) * 100 : null;
            return (
              <tr key={String(o.id ?? o.ticker)} className="border-t border-slate-800/70">
                <td className="py-1 pr-2 text-slate-400">{et(o.created_at)}</td>
                <td className="py-1 pr-2 text-slate-300">{ruleOf(o.lane, o.created_at, o.series, o.side)}</td>
                <td className="py-1 pr-2 font-semibold text-white">{o.ticker}</td>
                <td className="py-1 pr-2 text-slate-200">{o.side.toUpperCase()}</td>
                <td className="py-1 pr-2 text-slate-200">
                  {nice(o.status)}{o.skip_reason ? <span className="text-slate-500"> · {nice(o.skip_reason)}</span> : null}
                </td>
                <td className="py-1 pr-2 text-right text-slate-200">{o.contracts_filled}/{o.contracts_requested ?? "—"}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{cents(o.frozen_quote)}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{cents(o.fill_price)}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{slip == null ? "—" : `${slip.toFixed(1)}¢`}</td>
                <td className="py-1 pr-2 text-right text-slate-200" title={o.attempts === 2 ? "Re-crossed once" : undefined}>
                  {o.latency_s == null ? "—" : `${Math.round(o.latency_s)}s${o.attempts === 2 ? " ·2" : ""}`}
                </td>
                <td className="py-1 pr-2 text-slate-200">{o.outcome == null ? "—" : o.outcome ? "yes" : "no"}</td>
                <td className={`py-1 text-right ${tone(o.pnl)}`}>{fmtUsd(o.pnl, { signed: true })}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The Trades card's full view: every fill with its P&L and the total, then every
 * order that did not fill (skipped or unfilled) behind one toggle. */
export function TradesView({ orders }: { orders: KalshiLivePilot["orders"] }) {
  const [rest, setRest] = useState(false);
  const fills = orders.filter((o) => o.contracts_filled > 0);
  const other = orders.filter((o) => o.contracts_filled <= 0);
  const settled = fills.filter((o) => o.pnl != null);
  const total = settled.reduce((a, o) => a + (o.pnl as number), 0);
  return (
    <div className="space-y-3">
      <p className="text-sm tabular-nums text-slate-300">
        {fills.length} trades · {settled.length} settled · P&amp;L{" "}
        <span className={`font-semibold ${tone(settled.length ? total : null)}`}>{settled.length ? signed(total) : "—"}</span>
      </p>
      {byRule(orders).length > 1 && (
        <ul className="text-xs tabular-nums text-slate-400">
          {byRule(orders).map((r) => (
            <li key={r.rule}>
              {r.rule}: {r.fills} trades · <span className={tone(r.settled ? r.pnl : null)}>{r.settled ? signed(r.pnl) : "—"}</span>
            </li>
          ))}
        </ul>
      )}
      {fills.length ? <OrdersTable orders={fills} /> : <p className="text-xs text-slate-400">No fills yet.</p>}
      {other.length > 0 && (
        <div>
          <button type="button" onClick={() => setRest((v) => !v)} aria-expanded={rest}
                  className="text-xs font-medium text-slate-400 hover:text-white">
            {rest ? "Hide" : "Show"} {other.length} orders that did not fill
          </button>
          {rest && <OrdersTable orders={other} />}
        </div>
      )}
    </div>
  );
}

export type KalshiRead = {
  /** The pilot, only for the signed-in admin; null for a visitor or before the first read. */
  pilot: KalshiLivePilot | null;
  /** The read landed and carries no account figures (a visitor, or admin-only). */
  adminOnly: boolean;
  loading: boolean;
  error: string | null;
};

/** The real-money Kalshi pilot's read (admin payload only), on the page's 30-second cycle. */
export function useKalshiPilot(): KalshiRead {
  const [data, setData] = useState<KalshiDemoPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    const load = () => {
      sessionToken()
        .then((token) => getJson<KalshiDemoPayload>("/api/kalshi-demo", GET_JSON_TIMEOUT_MS,
          token ? { Authorization: `Bearer ${token}` } : undefined))
        .then((body) => { if (!cancelled) { setData(body); setError(null); } })
        .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : "Unknown error"); });
    };
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => { cancelled = true; clearInterval(timer); };
  }, []);
  const p = data?.live_pilot;
  const pilot = p && !("admin_only" in p) ? p : null;
  return { pilot, adminOnly: data !== null && pilot === null, loading: data === null && error === null, error };
}

/** The Kalshi account box for the left column: the figures as labelled rows. */
export function KalshiBox({ k }: { k: KalshiRead }) {
  const p = k.pilot;
  if (!p) {
    return (
      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs text-slate-400">
        {k.loading ? "Reading the live account…"
          : k.adminOnly ? "Live pilot: sign in as admin to see the real-money account."
          : `Could not read the Kalshi live book: ${k.error}`}
      </div>
    );
  }
  const spendLeft = p.spend_limit_usd == null || p.spend_today_usd == null ? null
    : Math.max(0, Math.round((p.spend_limit_usd - p.spend_today_usd) * 100) / 100);
  const rows: [string, string, string?, string?][] = [
    ["Live balance", money(p.balance), undefined, "Cash in the live Kalshi account."],
    ["P&L since start", signed(p.pnl_since_start), tone(p.pnl_since_start), "Live profit or loss since the pilot began."],
    ["State", p.halted ? `Halted — ${p.halt_reason ?? "halted"}` : p.state === "live" ? "Running" : "Not enabled",
      p.halted ? "text-rose-300" : undefined, "Whether the pilot is trading, halted by a stop, or not enabled."],
    ["Running rule", p.rule ? p.rule.name : "—", undefined, p.rule ? `${p.rule.detail} Since ${p.rule.since}.` : "The rule the live lane trades."],
    ["Stops", p.day_cap_usd == null ? money(p.daily_stop_usd) : `${money(p.daily_stop_usd)} a block · ${money(p.day_cap_usd)} a day`, undefined,
      "Losses at which new orders stop: per 6-hour ET block (00, 06, 12, 18), and for the whole trading day."],
  ];
  return (
    <section aria-label="Kalshi account" className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-xs font-medium text-slate-400">Kalshi account</h2>
        <span className={REAL_MONEY_BADGE}>REAL MONEY</span>
      </div>
      <div className="mt-0.5 font-display text-[1.75rem] font-semibold leading-none tabular-nums tracking-tight text-white">{money(p.balance)}</div>
      <div className="mt-2"><TradingToggle halted={p.halted} reason={p.halt_reason} /></div>
      {k.error && <p className="mt-1 text-[11px] text-rose-300">Refresh failed — showing the last report.</p>}
      <dl className="mt-2 divide-y divide-slate-800/70 text-xs">
        {rows.map(([label, value, cls, hint]) => (
          <div key={label} title={hint} className="flex items-baseline justify-between gap-2 py-1">
            <dt className="cursor-help text-slate-400 underline decoration-dotted decoration-slate-600 underline-offset-2">{label}</dt>
            <dd className={`text-right font-semibold tabular-nums ${cls ?? "text-slate-100"}`}>{value}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-2 space-y-2">
        <Meter label="Fill rate" now={p.fills} of={p.decisions} text={`${p.fills}/${p.decisions} · ${pct(p.fill_rate)}`}
               hint="Orders that filled, over orders the rule decided to place." />
        <Meter label="Cash above the floor" now={p.balance == null ? null : p.balance - p.floor_usd} of={p.balance ?? 0}
               text={p.balance == null ? "—" : `${money(p.balance - p.floor_usd)} over ${money(p.floor_usd)}`}
               hint="Trading stops when the balance falls below the floor." bar="bg-rose-400" />
        <Meter label="$2 bets unlock" now={p.gates.edge.settled} of={p.gates.edge.bar}
               text={p.gates.edge.stage3_unlocked ? "Unlocked"
                 : `${p.gates.edge.settled}/${p.gates.edge.bar} trades · ${money(p.balance)}/$45`}
               hint="Bets switch from $1 to $2 once 150 live trades have settled with a positive edge and the balance is $45+."
               bar="bg-amber-400" />
        {spendLeft != null && (
          <Meter label="Daily spend limit" now={spendLeft} of={p.spend_limit_usd ?? 0}
                 text={`${money(spendLeft)} of ${money(p.spend_limit_usd)} left`}
                 hint="Filled and open orders this trading day (18:00 ET to 18:00 ET); at $0 new orders skip until 18:00 ET. The limit rises $5 after a profitable day and falls $5 after a losing one ($50–$150)."
                 bar="bg-sky-400" />
        )}
      </div>
    </section>
  );
}

const nice = (v: string) => v.replace(/_/g, " ");

/** A labelled progress bar: `now` of `of`, with the figure as text beside the label. */
export function Meter({ label, now, of, text, hint, bar = "bg-emerald-400" }: {
  label: string; now: number | null | undefined; of: number; text: string; hint?: string; bar?: string;
}) {
  const w = now == null || !(of > 0) ? 0 : Math.max(0, Math.min(100, (100 * now) / of));
  return (
    <div className="min-w-0" title={hint}>
      <div className="flex items-baseline justify-between gap-2 text-[11px]">
        <span className="truncate text-slate-500">{label}</span>
        <span className="shrink-0 font-semibold tabular-nums text-slate-200">{text}</span>
      </div>
      <div className="mt-1 h-1.5 rounded-full bg-slate-800" role="meter" aria-label={label}
           aria-valuenow={now ?? undefined} aria-valuemin={0} aria-valuemax={of}>
        <div className={`h-full rounded-full ${bar}`} style={{ width: `${w}%` }} />
      </div>
    </div>
  );
}

/** Horizontal bars, one per row, longest first: the label, a bar scaled to the biggest, the count. */
export function BarRows({ rows }: { rows: { label: string; n: number }[] }) {
  if (!rows.length) return <p className="text-xs text-slate-500">None</p>;
  const max = Math.max(...rows.map((r) => r.n));
  const total = rows.reduce((a, r) => a + r.n, 0);
  return (
    <ul className="space-y-1.5 text-xs tabular-nums">
      {rows.map((r) => (
        <li key={r.label} className="grid grid-cols-[minmax(0,9rem)_1fr_auto] items-center gap-2">
          <span className="truncate text-slate-300" title={r.label}>{r.label}</span>
          <span className="h-2.5 rounded-sm bg-slate-800">
            <span className="block h-full rounded-sm bg-amber-400/80" style={{ width: `${(100 * r.n) / max}%` }} />
          </span>
          <span className="text-slate-400">{r.n} · {Math.round((100 * r.n) / total)}%</span>
        </li>
      ))}
    </ul>
  );
}

type Order = KalshiLivePilot["orders"][number];

/** Why an order did not fill, in words: the exchange's error code for a
 * refused order (insufficient balance), else the lane's skip reason. */
export function missReason(o: Order): string {
  const code = /"code":"([a-z_]+)"/.exec(o.last_error ?? "")?.[1];
  if (o.status === "failed") return `refused: ${nice(code ?? o.skip_reason ?? "error")}`;
  return nice(o.skip_reason ?? o.status);
}

/** Every order that did not fill, counted by reason, biggest first. */
export function missCounts(orders: Order[]): { reason: string; n: number }[] {
  const by = new Map<string, number>();
  for (const o of orders) by.set(missReason(o), (by.get(missReason(o)) ?? 0) + 1);
  return [...by].map(([reason, n]) => ({ reason, n })).sort((a, b) => b.n - a.n);
}

function MissesView({ misses }: { misses: Order[] }) {
  const counts = missCounts(misses);
  return (
    <div className="space-y-3">
      <BarRows rows={counts.map((c) => ({ label: c.reason, n: c.n }))} />
      <div className="overflow-x-auto">
        <table className="w-full min-w-[44rem] text-xs tabular-nums">
          <thead><tr className="text-left text-slate-500">
            {["Time", "Market", "Side", "Reason"].map((h) => <th key={h} scope="col" className="pb-1 pr-2 font-medium">{h}</th>)}
            {["Decided at", "Live ask"].map((h) => <th key={h} scope="col" className="pb-1 pr-2 text-right font-medium">{h}</th>)}
          </tr></thead>
          <tbody>
            {misses.map((o, i) => (
              <tr key={String(o.id ?? `${o.ticker}-${i}`)} className="border-t border-slate-800/70" title={o.last_error ?? undefined}>
                <td className="py-1 pr-2 text-slate-400">{et(o.created_at)}</td>
                <td className="py-1 pr-2 font-semibold text-white">{o.ticker}</td>
                <td className="py-1 pr-2 text-slate-200">{o.side.toUpperCase()}</td>
                <td className="py-1 pr-2 text-slate-200">{missReason(o)}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{cents(o.frozen_quote)}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{cents(o.live_ask)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** "KXBRENT15M-26NOV250130-30" + side + fill -> "Brent 15m · 01:30 · YES 30¢". */
export function marketName(o: Order): string {
  const m = /^KX([A-Z]+)(\d+[MH])?$/.exec(o.series ?? "");
  // Short symbols (WTI) stay upper-case; longer ones read as words (Brent).
  const base = m ? (m[1].length <= 3 ? m[1] : m[1][0] + m[1].slice(1).toLowerCase()) : o.series || o.ticker;
  const name = m?.[2] ? `${base} ${m[2].toLowerCase()}` : base;
  const t = /-\d{2}[A-Z]{3}\d{2}(\d{2})(\d{2})/.exec(o.ticker);
  const at = t ? ` · ${t[1]}:${t[2]}` : "";
  const px = o.fill_price == null ? "" : ` ${(o.fill_price * 100).toFixed(0)}¢`;
  return `${name}${at} · ${o.side.toUpperCase()}${px}`;
}

/** Cumulative realized P&L, one step per settled order in window-close order.
 * Fewer than two points is no curve: the card says so instead of a flat line. */
/** Cumulative P&L as straight segments from a $0 start, a dot per settled trade,
 * a dashed zero line and the end value labelled. Percent coordinates keep the dots round. */
export function pnlCurve(orders: Order[]): { t: string; cum: number }[] {
  let cum = 0;
  return orders
    .filter((o) => o.pnl != null)
    .sort((a, b) => String(a.window_close ?? a.created_at ?? "").localeCompare(String(b.window_close ?? b.created_at ?? "")))
    .map((o) => ({ t: String(o.window_close ?? o.created_at ?? ""), cum: (cum += o.pnl as number) }));
}

/** One results table: best P&L first, five rows, Show all for the rest. */
function ResultTable({ title, head, rows }: { title: string; head: string; rows: Tally[] }) {
  const [all, setAll] = useState(false);
  const sorted = [...rows].sort((a, b) => b.pnl - a.pnl);
  const shown = all ? sorted : sorted.slice(0, PEEK);
  const th = "pb-1 text-right font-normal";
  return (
    <section aria-label={title} className="rounded-xl border border-slate-800 p-3">
      <h4 className="mb-2 text-xs font-semibold text-slate-300">{title}</h4>
      <table className="w-full text-xs tabular-nums">
        <thead><tr className="text-left text-[11px] text-slate-500">
          <th className="pb-1 font-normal">{head}</th>
          <th className={th} title="Filled orders">Trades</th>
          <th className={th} title="Winners over settled trades">Won</th>
          <th className={th} title="Settled P&L after fees">P&amp;L</th>
          <th className={th} title="Settled P&L per settled trade">Per trade</th>
        </tr></thead>
        <tbody>
          {shown.map((r) => {
            const v = r.settled ? r.pnl : null;
            return (
              <tr key={r.rule} className="border-t border-slate-800/60">
                <td className="py-1 pr-2 text-slate-300">{r.rule}</td>
                <td className="py-1 text-right text-slate-300">{r.fills}</td>
                <td className="py-1 text-right text-slate-300">{r.settled ? `${r.won}/${r.settled}` : "—"}</td>
                <td className={`py-1 text-right font-semibold ${tone(v)}`}>{signed(v)}</td>
                <td className={`py-1 text-right ${tone(v)}`}>{signed(v == null ? null : v / r.settled)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {sorted.length > PEEK && (
        <button type="button" onClick={() => setAll((x) => !x)} aria-expanded={all}
                className="mt-1 text-xs font-medium text-slate-400 hover:text-white">
          {all ? "Show fewer" : `Show all ${sorted.length}`}
        </button>
      )}
    </section>
  );
}

const DAY = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric" });

/** The Performance card opened: the account value in detail, the pilot's figures,
 *  and where the money is made, by rule and by market. */
const withMs = (curve: { t: string; usd: number }[]) => curve.map((p) => ({ ...p, ms: Date.parse(p.t) }));

/** Midnight-ET ticks, one per day the curve spans. */
function dayTicks(curve: { ms: number }[]): number[] {
  if (curve.length < 2) return [];
  const out: number[] = [];
  const seen = new Set<string>();
  for (let ms = curve[0].ms; ms <= curve[curve.length - 1].ms; ms += 3_600_000) {
    const d = DAY.format(new Date(ms));
    if (!seen.has(d)) { seen.add(d); out.push(ms); }
  }
  return out;
}

export const VALUE_RANGES = ["Today", "1W", "1M", "All"] as const;
export type ValueRange = (typeof VALUE_RANGES)[number];
const HOUR = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });

/** The value curve from the range's start (midnight ET for Today), keeping the
 * last point before it so the line starts at the value carried in. */
export function valueInRange(curve: { t: string; usd: number }[], range: ValueRange, now: Date = new Date()) {
  if (range === "All") return curve;
  let since: number;
  if (range === "Today") {
    const etNow = new Date(now.toLocaleString("en-US", { timeZone: "America/New_York" }));
    since = now.getTime() - (etNow.getTime() - new Date(etNow).setHours(0, 0, 0, 0));
  } else {
    since = now.getTime() - (range === "1W" ? 7 : 30) * 86_400_000;
  }
  const first = curve.findIndex((pt) => new Date(pt.t).getTime() >= since);
  if (first === -1) return curve.slice(-1);
  return curve.slice(Math.max(0, first - 1));
}

export function PerformanceDetail({ pilot, range = "All", onRange }: {
  pilot: KalshiLivePilot; range?: ValueRange; onRange?: (r: ValueRange) => void;
}) {
  const curve = useMemo(() => withMs(valueInRange(pilot.value_curve ?? [], range)), [pilot.value_curve, range]);
  const tick = range === "Today" ? HOUR : DAY;
  const axis = { fill: "#64748b", fontSize: 11 };
  return (
    <div className="space-y-3">
      {onRange && <div className="flex justify-end"><Segments<ValueRange> label="Chart range" options={VALUE_RANGES} value={range} onChange={onRange} /></div>}
      <div className="h-56 sm:h-64" role="img" aria-label="Live account value over time">
        {curve.length < 2 ? <p className="text-xs text-slate-500">Not enough points to chart yet.</p> : (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={curve} margin={{ top: 8, right: 12, bottom: 4, left: 4 }}>
              <CartesianGrid vertical={false} stroke="#1e293b" strokeDasharray="3 3" />
              <XAxis dataKey="ms" type="number" scale="time" domain={["dataMin", "dataMax"]}
                     ticks={range === "Today" ? undefined : dayTicks(curve)}
                     tickFormatter={(ms: number) => tick.format(new Date(ms))} minTickGap={24} tick={axis} stroke="#334155" />
              <YAxis domain={["auto", "auto"]} tickFormatter={(v: number) => `$${v.toFixed(0)}`} width={40} tick={axis} stroke="#334155" />
              <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }}
                       labelFormatter={(ms) => et(new Date(Number(ms)).toISOString())} formatter={(v) => [money(Number(v)), "Account value"]} />
              <Line type="stepAfter" dataKey="usd" stroke="#34d399" strokeWidth={2} dot={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>
      <LivePilotCard pilot={pilot} />
      <div className="grid gap-3 lg:grid-cols-2">
        <ResultTable title="By rule" head="Rule" rows={byRule(pilot.orders)} />
        <ResultTable title="By market" head="Market" rows={byMarket(pilot.orders)} />
      </div>
    </div>
  );
}

/** Kalshi's two main cards, in the same frame as the paper books: Performance
 * (the pilot's P&L curve and progress) and Positions (open positions and recent
 * fills). No Trade card. */
export function KalshiMain({ k, open: open_ }: { k: KalshiRead; open?: "performance" | "positions" }) {
  const [range, setRange] = useState<ValueRange>("All");
  const p = k.pilot;
  if (!p) return null;
  const orders = p.orders;
  const gate = p.gates;
  const curve = pnlCurve(orders);
  const fills = orders.filter((o) => o.contracts_filled > 0);
  const misses = orders.filter((o) => o.contracts_filled <= 0 && o.status !== "pending");
  const won = fills.filter((o) => o.pnl != null && o.pnl > 0).length;
  const lost = fills.filter((o) => o.pnl != null && o.pnl <= 0).length;
  const open = fills.filter((o) => o.pnl == null).length;
  const settledPnl = curve.length ? curve[curve.length - 1].cum : null;
  const valueCurve = withMs(valueInRange(p.value_curve ?? [], range));
  const accountValue = p.balance == null ? null : p.balance + (p.positions_usd ?? 0);
  return (
    <div className="grid flex-1 gap-2 lg:grid-cols-2">
      <DashCard title="Performance" value={money(accountValue)}
                sub={<>account value · <span className={tone(p.pnl_since_start)}>{signed(p.pnl_since_start)}</span> P&amp;L since start</>}
                meta={<span className={REAL_MONEY_BADGE}>REAL MONEY</span>}
                hint="The live pilot's scoreboard: P&L, fills and the two gates it must clear"
                defaultOpen={open_ === "performance"} detailTitle="Live pilot"
                detail={<PerformanceDetail pilot={p} range={range} onRange={setRange} />}>
        <div className="relative z-10 mb-1 flex justify-end">
          <Segments<ValueRange> label="Performance range" options={VALUE_RANGES} value={range} onChange={setRange} />
        </div>
        <div className="relative min-h-[150px] flex-1"
             title="The live account's value: cash plus open positions at market (cash only before Dec 8).">
          <div className="absolute inset-0">
            <Spark data={valueCurve} height="100%" grid x="ms" curve="stepAfter" live={{ key: "usd", pulse: p.state === "live" }}
                   lines={[{ key: "usd", color: "#34d399", width: 2 }]} />
          </div>
        </div>
        <div className="mt-2 grid grid-cols-3 gap-x-3 gap-y-2">
          <Meter label="Fill rate" now={p.fills} of={p.decisions} text={`${p.fills}/${p.decisions}`}
                 hint="Orders that filled, over orders decided" />
          <Meter label="Execution gate" now={gate.execution.fills} of={gate.execution.bar}
                 text={`${gate.execution.fills}/${gate.execution.bar}`} hint={`Needs ${gate.execution.bar} fills · ${gate.execution.state}`} bar="bg-sky-400" />
          <Meter label="Edge gate" now={gate.edge.settled} of={gate.edge.bar}
                 text={`${gate.edge.settled}/${gate.edge.bar}`} hint={`Needs ${gate.edge.bar} settled trades · ${gate.edge.state}`} bar="bg-sky-400" />
        </div>
      </DashCard>
      <div className="flex min-w-0 flex-col gap-2">
      <DashCard title="Trades" value={fills.length} sub={`${won} won · ${lost} lost · ${open} open`}
                meta={<span className={`tabular-nums ${tone(settledPnl)}`}>{signed(settledPnl)}</span>}
                hint="Every filled order and its P&L, newest first. Open for all of them, skipped orders included."
                defaultOpen={open_ === "positions"} detailTitle={`Live trades · ${fills.length}`}
                detail={orders.length ? <TradesView orders={orders} /> : undefined}>
        {fills.length ? (
          <PeekRows rows={fills.slice(0, PEEK).map((o, i) => ({
            key: String(o.id ?? `${o.ticker}-${i}`), label: marketName(o),
            value: o.pnl == null ? "open" : signed(o.pnl), valueClass: o.pnl == null ? "text-slate-400" : tone(o.pnl),
          }))} />
        ) : (
          <p className="text-xs text-slate-400">
            No fills yet. Live since {et(LIVE_SINCE)}: the lane only buys when the oil &amp; gas rule clears its 10-point bar.
          </p>
        )}
        {fills.length > PEEK && <p className="mt-1 text-xs text-slate-400">Show all {fills.length}</p>}
      </DashCard>
      <DashCard title="Didn't fill" value={misses.length}
                sub={orders.length ? `${pct(misses.length / orders.length)} of ${orders.length} orders` : "—"}
                hint="Orders that were skipped, missed or refused, counted by reason. Open for every one."
                detailTitle={`Didn't fill · ${misses.length}`}
                detail={misses.length ? <MissesView misses={misses} /> : undefined}>
        {misses.length ? <BarRows rows={missCounts(misses).slice(0, PEEK).map((c) => ({ label: c.reason, n: c.n }))} />
          : <p className="text-xs text-slate-500">Every order filled.</p>}
      </DashCard>
      </div>
    </div>
  );
}
