import { useEffect, useState } from "react";

import { sessionToken } from "@/components/RequireAdmin";
import { TradingToggle } from "@/components/TradingToggle";
import { GET_JSON_TIMEOUT_MS, getJson } from "@/lib/getJson";
import { fmtUsd, tone } from "@/lib/paperPortfolio";
import { DashCard, Fig, PEEK, PeekRows, REFRESH_MS } from "@/pages/portfolio/shared";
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

export function OrdersTable({ orders }: { orders: KalshiLivePilot["orders"] }) {
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="w-full min-w-[56rem] text-xs tabular-nums">
        <thead><tr className="text-left text-slate-500">
          {["Time", "Market", "Side", "Status"].map((h) => <th key={h} scope="col" className="pb-1 pr-2 font-medium">{h}</th>)}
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
  const rows: [string, string, string?, string?][] = [
    ["Live balance", money(p.balance), undefined, "Cash in the live Kalshi account."],
    ["P&L since start", signed(p.pnl_since_start), tone(p.pnl_since_start), "Live profit or loss since the pilot began."],
    ["State", p.halted ? `Halted — ${p.halt_reason ?? "halted"}` : p.state === "live" ? "Running" : "Not enabled",
      p.halted ? "text-rose-300" : undefined, "Whether the pilot is trading, halted by a stop, or not enabled."],
    ["Running rule", p.rule ? p.rule.name : "—", undefined, p.rule ? `${p.rule.detail} Since ${p.rule.since}.` : "The rule the live lane trades."],
    ["Fill rate", `${p.fills}/${p.decisions} · ${pct(p.fill_rate)}`, undefined, "Orders that filled, over orders the rule decided to place."],
    ["Settled trades", String(p.settled), undefined, "Positions that have resolved yes or no."],
    ["Daily stop", money(p.daily_stop_usd), undefined, "The day's loss at which the pilot halts itself."],
    ["Floor", money(p.floor_usd), undefined, "The balance below which the pilot stops trading."],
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
    </section>
  );
}

const nice = (v: string) => v.replace(/_/g, " ");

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
      <ul className="grid gap-x-6 gap-y-1 text-xs tabular-nums sm:grid-cols-2">
        {counts.map((c) => (
          <li key={c.reason} className="flex justify-between gap-2 border-b border-slate-800/70 py-1">
            <span className="text-slate-200">{c.reason}</span>
            <span className="text-slate-400">{c.n} · {Math.round((100 * c.n) / misses.length)}%</span>
          </li>
        ))}
      </ul>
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
function PnlChart({ curve }: { curve: { t: string; cum: number }[] }) {
  const vals = [0, ...curve.map((c) => c.cum)];
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo || 1) * 0.2;
  const y = (v: number) => 10 + (1 - (v - lo + pad) / (hi - lo + 2 * pad)) * 80;
  const ms = curve.map((c) => Date.parse(c.t));
  const span = ms[ms.length - 1] - ms[0];
  // The start sits at the first trade's time; with no time spread, space points evenly.
  const x = (i: number) => 4 + (span > 0 ? (ms[i] - ms[0]) / span : i / Math.max(1, curve.length - 1)) * 80;
  const pts = [{ x: x(0), y: y(0) }, ...curve.map((c, i) => ({ x: x(i), y: y(c.cum) }))];
  const end = curve[curve.length - 1].cum;
  const color = end >= 0 ? "#34d399" : "#fb7185";
  return (
    <svg role="img" aria-label={`Cumulative realized P&L, ending ${fmtUsd(end, { signed: true })}`} className="h-full w-full">
      {[10, 36.7, 63.3, 90].map((g) => <line key={g} x1="0%" x2="100%" y1={`${g}%`} y2={`${g}%`} stroke="#1e293b" strokeDasharray="3 3" />)}
      <line x1="0%" x2="100%" y1={`${y(0)}%`} y2={`${y(0)}%`} stroke="#64748b" strokeDasharray="4 3" />
      <text x="1%" y={`${y(0) - 2}%`} fontSize="10" fill="#64748b">$0</text>
      {pts.slice(1).map((p, i) => (
        <line key={i} x1={`${pts[i].x}%`} y1={`${pts[i].y}%`} x2={`${p.x}%`} y2={`${p.y}%`} stroke={color} strokeWidth="2" />
      ))}
      {pts.slice(1).map((p, i) => <circle key={i} cx={`${p.x}%`} cy={`${p.y}%`} r="3" fill={color} />)}
      <text x={`${pts[pts.length - 1].x + 2}%`} y={`${pts[pts.length - 1].y}%`} dy="0.35em" fontSize="12" fontWeight="600" fill={color}>
        {fmtUsd(end, { signed: true })}
      </text>
    </svg>
  );
}

export function pnlCurve(orders: Order[]): { t: string; cum: number }[] {
  let cum = 0;
  return orders
    .filter((o) => o.pnl != null)
    .sort((a, b) => String(a.window_close ?? a.created_at ?? "").localeCompare(String(b.window_close ?? b.created_at ?? "")))
    .map((o) => ({ t: String(o.window_close ?? o.created_at ?? ""), cum: (cum += o.pnl as number) }));
}

/** Kalshi's two main cards, in the same frame as the paper books: Performance
 * (the pilot's P&L curve and progress) and Positions (open positions and recent
 * fills). No Trade card. */
export function KalshiMain({ k, open: open_ }: { k: KalshiRead; open?: "performance" | "positions" }) {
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
  return (
    <div className="grid flex-1 gap-2 lg:grid-cols-3">
      <DashCard title="Performance" value={signed(p.pnl_since_start)} valueClass={tone(p.pnl_since_start)}
                sub="P&L since start" meta={<span className={REAL_MONEY_BADGE}>REAL MONEY</span>}
                hint="The live pilot's scoreboard: P&L, fills and the two gates it must clear"
                defaultOpen={open_ === "performance"} detailTitle="Live pilot" detail={<LivePilotCard pilot={p} />}>
        <div className="relative min-h-[150px] flex-1">
          {curve.length >= 2 ? (<>
            <div className="absolute inset-0">
              <PnlChart curve={curve} />
            </div>
            <span className="absolute bottom-0 left-0 text-[10px] text-slate-500"
                  title="Realized P&L of every settled trade, net of fees.">
              every settled trade · {curve.length}
            </span>
          </>) : (
            <div className="absolute inset-0 flex flex-col items-center justify-center text-slate-500">
              <span className="text-2xl">—</span>
              <span className="text-xs">graph starts after 2 settled trades</span>
            </div>
          )}
        </div>
        <dl className="mt-2 grid grid-cols-3 gap-x-3 gap-y-2">
          <Fig label="Live balance" value={money(p.balance)} />
          <Fig label="Fill rate" value={`${p.fills}/${p.decisions} · ${pct(p.fill_rate)}`} hint="Orders that filled, over orders decided" />
          <Fig label="Settled trades" value={String(p.settled)} />
          <Fig label="Live net / contract" value={signed(p.live_net_per_contract)} className={tone(p.live_net_per_contract)} />
          <Fig label="Execution gate" value={`${gate.execution.state} · ${gate.execution.fills}/${gate.execution.bar}`} hint="Needs 50 fills" />
          <Fig label="Edge gate" value={`${gate.edge.state} · ${gate.edge.settled}/${gate.edge.bar}`} hint="Needs 150 settled trades" />
        </dl>
      </DashCard>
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
        <PeekRows empty="Every order filled." rows={missCounts(misses).slice(0, PEEK).map((c) => ({
          key: c.reason, label: c.reason, value: c.n, valueClass: "text-slate-300",
        }))} />
      </DashCard>
    </div>
  );
}
