import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ChevronDown } from "lucide-react";

import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { DashCard, MiniBars, Spark } from "@/pages/portfolio/shared";
import { FifteenBoard, Scoreboard, signed, toneOf, usdPlain, type Board, type ExtraSection, type ServedTrial } from "@/pages/strategies/Scoreboard";

import { FifteenDeclineMonitor, type DeclineRow } from "@/components/FifteenDeclineMonitor";
import { FifteenSettlements } from "@/components/FifteenSettlements";
import { SniperRecord } from "@/components/SniperRecord";
import { StrikeRecordLine } from "@/components/StrikeRecordLine";
import { sessionToken } from "@/components/RequireAdmin";
import { TradesView } from "@/pages/KalshiLiveBook";
import { GET_JSON_TIMEOUT_MS, getJson } from "@/lib/getJson";
import type { KalshiDemoPayload } from "@/lib/kalshiDemo";

/** One read per endpoint; a failed read stays null and its tile says the record is unavailable. */
function useJson<T>(url: string, onDone?: () => void): T | null {
  const [data, setData] = useState<T | null>(null);
  useEffect(() => {
    let stop = false;
    getJson<T>(url).then((d) => { if (!stop) setData(d); }).catch(() => undefined)
      .finally(() => { if (!stop) onDone?.(); });
    return () => { stop = true; };
  }, [url]);  // eslint-disable-line react-hooks/exhaustive-deps
  return data;
}

type Stage = "Live paper account" | "Paper record" | "Picks only" | "Retired" | "Paused";
const STAGE_TONE: Record<Stage, string> = {
  "Live paper account": "border-emerald-500/50 text-emerald-300",
  "Paper record": "border-sky-500/50 text-sky-300",
  "Picks only": "border-slate-600 text-slate-300",
  Retired: "border-slate-700 text-slate-500",
  Paused: "border-amber-500/50 text-amber-300",
};

const cent1 = (v: number) => `${signed(v * 100)}¢`;
const cents = (v: number) => `${cent1(v)} a contract`;
const pts1 = (v: number) => `${signed(v * 100)} pts`;
const usd = (v: number) => `${v >= 0 ? "+" : "−"}$${Math.abs(v).toFixed(2)}`;

interface GapCategoryLedger { closed: number; realized: number; win_rate: number | null; median_pnl: number | null }
interface GapPosition { ticker: string; category: string; side: string; model_at_entry: number;
                        entry_price: number; gap_pts: number; contracts: number;
                        exit_state: string | null; exit_reason?: string | null; pnl?: number | null;
                        settles_at?: string }
/** How a gap position ended, in the order the post-mortem reads them. */
const GAP_EXIT_LABELS: [string, string][] = [
  ["gap_closed", "Gap closed"], ["model_moved", "Model moved"],
  ["near_settlement", "Under an hour left"], ["settlement", "Held to settlement"],
];
const gapExitLabel = (reason: string | null | undefined): string =>
  GAP_EXIT_LABELS.find(([k]) => k === reason)?.[1] ?? (reason ? reason.replace(/_/g, " ") : "—");
interface SeriesStats { n: number; net_per_contract: number | null; win_rate: number | null;
                        total?: number; low95?: number | null; windows?: number }
interface FifteenTrade { series: string; target: string; frozen_at: string; side: "yes" | "no";
                         cost: number; model: number; outcome: number; pnl: number }
interface OffsetStat { offset_min: number; windows: number; priced: number; mean_edge_net: number | null;
                       n: number; net_per_contract: number | null; win_rate: number | null }
interface FifteenPayload {
  prereg_at?: string; ready_trades?: number;
  forward?: SeriesStats; replay?: SeriesStats; pending?: number; recent?: FifteenTrade[];
  by_series?: Record<string, SeriesStats>;
  by_session?: { open: SeriesStats; closed: SeriesStats };
  gate?: { forward?: SeriesStats; by_series?: Record<string, SeriesStats> };
  bar?: { basis: string; trades: number; ready_trades: number; ready: boolean; low95: number | null; windows?: number; pending?: number };
  decisions?: { recorded: number; buy: number; skip: number; by_reason: Record<string, number> };
  offsets?: { by_offset: OffsetStat[] };
  // Per ET day and market, all six series: live rule, blend, vol-regime challenger.
  decline?: DeclineRow[];
  volregime?: { fresh?: { trades: number; net_per_contract: number | null; low95: number | null; clustered_low95: number | null };
                paired?: { windows: number; delta_per_window: number | null; low95: number | null; clustered_low95: number | null } };
  // The metals family (2026-11-09 preregistration): its own record block in
  // the same shape, counted entirely apart from the oil family's above.
  metals?: { prereg_at?: string; ready_trades?: number;
             by_series?: Record<string, SeriesStats>;
             gate?: { forward?: SeriesStats; by_series?: Record<string, SeriesStats> } };
  // The redesign board (2026-11-19): the fifteen family grouped by
  // commodity, every model ranked, a simulated account under each.
  board?: Board;
}

const REASON_LABELS: [string, string][] = [
  ["no_edge", "no edge"], ["no_quote", "no quote"], ["no_prediction", "no prediction"],
  ["stale_tape", "stale tape"], ["halt", "halt"],
];

function etShort(iso: string): string {
  return new Date(iso).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** A diverging bar for a signed value: fills right of centre when positive, left when negative. */
function SignedBar({ value, maxAbs, thin = false }: { value: number | null; maxAbs: number; thin?: boolean }) {
  const w = value == null ? 0 : Math.min(50, (Math.abs(value) / Math.max(maxAbs, 1e-9)) * 50);
  return (
    <div className={`relative ${thin ? "h-1.5" : "h-2.5"} min-w-0 flex-1 overflow-hidden rounded-sm bg-slate-800`} aria-hidden="true">
      <div className="absolute inset-y-0 left-1/2 w-px bg-slate-600" />
      {value != null && w > 0 && (
        <div
          className={`absolute inset-y-0 ${value >= 0 ? "bg-emerald-400/80" : "bg-rose-400/80"}`}
          style={value >= 0 ? { left: "50%", width: `${w}%` } : { right: "50%", width: `${w}%` }}
        />
      )}
    </div>
  );
}

/** A 0–1 share as a filled proportion bar (hit rates, hits of settled). */
function ShareBar({ share, tone = "bg-sky-400/80" }: { share: number | null; tone?: string }) {
  return (
    <div className="h-2.5 min-w-0 flex-1 overflow-hidden rounded-sm bg-slate-800" aria-hidden="true">
      {share != null && <div className={`h-full ${tone}`} style={{ width: `${Math.max(0, Math.min(100, share * 100))}%` }} />}
    </div>
  );
}

type WhereCell = { n: number; cents: number; low95: number | null } | null;
type WherePayload = {
  label?: string; generated_at?: string; sample_note?: string;
  data_so_far?: { source: string; series: string; settled_windows: number; days: number; trades: number }[];
  views?: { all?: {
    features?: { minute?: { bucket: string; cells: Record<string, Record<string, WhereCell>> }[] };
    paired_vs_5?: { minute: number; series: string; source: string; n_windows: number; cents: number; low95: number | null }[];
  } };
};

/** Step A study block: where the 15-minute models work, forward and
 * replay side by side (never pooled together). Renders nothing until
 * the study runner has written its report. */
function FifteenWhereBlock() {
  const where = useJson<WherePayload>("/api/oil/fifteen-where");
  const all = where?.views?.all;
  if (!where || !all || !(where.data_so_far ?? []).length) return null;
  const minutes = (all.features?.minute ?? []).map((r) => ({
    bucket: r.bucket, forward: r.cells?.POOLED?.forward ?? null, replay: r.cells?.POOLED?.replay ?? null,
  }));
  const paired = (all.paired_vs_5 ?? []).filter((p) => p.series === "POOLED");
  const cellText = (c: WhereCell) => (c ? `${c.cents.toFixed(1)}¢ (${c.n})` : "—");
  return (
    <SubDetails title="Where the models work — Step A study (in-sample)">
      <p className="text-xs text-slate-400">
        Net cents per trade after the fee, forward record and history replay side by side, cells under
        30 trades blanked. {where.sample_note ?? ""}
      </p>
      <p className="mt-1 text-xs tabular-nums text-slate-500">
        {(where.data_so_far ?? []).map((d) =>
          `${d.source} ${d.series.replace("KX", "").replace("15M", "")}: ${d.settled_windows} windows / ${d.days} days / ${d.trades} trades`).join(" · ")}
      </p>
      {paired.length > 0 && (
        <table aria-label="Paired entry minute versus minute 5" className="mt-3 w-full max-w-xl text-xs tabular-nums">
          <thead><tr className="text-left text-slate-500">
            <th className="pb-1 pr-3 font-medium">Minute vs 5</th>
            <th className="pb-1 pr-3 font-medium text-right">Forward ¢/window</th>
            <th className="pb-1 pr-3 font-medium text-right">low95</th>
            <th className="pb-1 pr-3 font-medium text-right">Replay ¢/window</th>
            <th className="pb-1 font-medium text-right">low95</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-800/70 text-slate-300">
            {paired.filter((p) => p.source === "forward").map((f) => {
              const r = paired.find((p) => p.source === "replay" && p.minute === f.minute);
              return (
                <tr key={f.minute}>
                  <td className="py-1 pr-3">{f.minute}</td>
                  <td className="py-1 pr-3 text-right">{f.cents.toFixed(1)} ({f.n_windows})</td>
                  <td className="py-1 pr-3 text-right">{f.low95 == null ? "—" : f.low95.toFixed(1)}</td>
                  <td className="py-1 pr-3 text-right">{r ? `${r.cents.toFixed(1)} (${r.n_windows})` : "—"}</td>
                  <td className="py-1 text-right">{r?.low95 == null ? "—" : r.low95.toFixed(1)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {minutes.length > 0 && (
        <table aria-label="Per-minute record by source" className="mt-3 w-full max-w-xl text-xs tabular-nums">
          <thead><tr className="text-left text-slate-500">
            <th className="pb-1 pr-3 font-medium">Entry minute</th>
            <th className="pb-1 pr-3 font-medium text-right">Forward ¢/trade (n)</th>
            <th className="pb-1 font-medium text-right">Replay ¢/trade (n)</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-800/70 text-slate-300">
            {minutes.map((m) => (
              <tr key={m.bucket}>
                <td className="py-1 pr-3">{m.bucket}</td>
                <td className="py-1 pr-3 text-right">{cellText(m.forward)}</td>
                <td className="py-1 text-right">{cellText(m.replay)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </SubDetails>
  );
}

type BoardStats = { n: number; cents?: number; ci95_cents?: number | null; usd?: number; win_rate?: number };
type SchedulePolicy = { backdated: BoardStats; forward: BoardStats; by_day: Record<string, number>;
                        picks_today: Record<string, string[]> | string };
type MetalsRising = { from: string; all: BoardStats; kept: BoardStats; skipped: BoardStats;
                      skipped_band?: { verdict: "promote" | "drop" | "inconclusive"; trades_at: number | null } };
type Band = { verdict: "promote" | "drop" | "inconclusive"; trades_at: number | null };
type NewMarket = { series: string; label: string; side50: BoardStats & { band?: Band }; trend: BoardStats & { band?: Band } };
type NewMarkets = { from: string; markets: NewMarket[] };
type ScheduleBoardPayload = { generated_at?: string; forward_from?: string; policies?: Record<string, SchedulePolicy>;
                              metals_rising?: MetalsRising; new_markets?: NewMarkets };

// Eight versions need eight colours you can tell apart on slate: the live schedule keeps emerald.
const LINE_COLORS = ["#34d399", "#38bdf8", "#f472b6", "#fbbf24", "#a78bfa", "#fb923c", "#2dd4bf", "#e2e8f0"];
const ctsOf = (b: BoardStats) => (b.n === 0 || b.cents == null ? null : b.cents);
const usdOf = (b: BoardStats) => `${(b.usd ?? 0) >= 0 ? "+" : "−"}$${Math.abs(b.usd ?? 0).toFixed(2)}`;
const fmtC = (v: number | null) => (v == null ? "—" : `${signed(v)}¢`);
const SCHED_COLS = "grid grid-cols-[minmax(0,1fr)_4.5rem_4.5rem_4rem] items-center gap-x-2";
const TIP = { background: "#0f172a", border: "1px solid #334155", fontSize: 12 };

function StatBox({ label, value, tone, sub }: { label: string; value: string; tone?: string; sub: string }) {
  return (
    <div className="rounded-md bg-slate-950/60 px-2.5 py-2 ring-1 ring-slate-800">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`text-xl font-semibold tabular-nums sm:text-2xl ${tone ?? "text-slate-300"}`}>{value}</div>
      <div className="truncate text-[11px] text-slate-500">{sub}</div>
    </div>
  );
}

/** The schedule's full view (Kevin, 2026-12-14): a tall chart with one clearly coloured line per version;
 *  hovering a row or a line brings that version forward and dims the rest, and a click pins it and
 *  shows that version's own figures under the chart. */
function ScheduleDetail({ rows, since, forwardFrom }: { rows: [string, SchedulePolicy][]; since: string; forwardFrom?: string }) {
  const [hover, setHover] = useState<number | null>(null);
  const [pinned, setPinned] = useState<number | null>(null);
  const focus = hover ?? pinned;
  const live = rows[0][1];
  const liveRe = ctsOf(live.backdated);
  const days = [...new Set(rows.flatMap(([, p]) => Object.keys(p.by_day)))].sort();
  const sums = rows.map(() => 0);
  const cum = days.map((d) => Object.fromEntries([["d", d], ...rows.map(([, p], i) => [`p${i}`, +(sums[i] += p.by_day[d] ?? 0).toFixed(2)])]));
  const best = rows.slice(1).filter(([, p]) => ctsOf(p.backdated) != null)
    .sort(([, a], [, b]) => (ctsOf(b.backdated) ?? 0) - (ctsOf(a.backdated) ?? 0))[0];
  const bestGap = best && liveRe != null ? ctsOf(best[1].backdated)! - liveRe : null;
  const shown = pinned != null ? rows[pinned] : null;
  const toggle = (i: number) => setPinned((p) => (p === i ? null : i));
  const picksOf = (p: SchedulePolicy) => (typeof p.picks_today === "string" ? p.picks_today
    : Object.entries(p.picks_today).map(([k, v]) => `${k}: ${v.join(", ") || "sit out"}`).join(" · "));
  return (
    <div>
      <div className="grid grid-cols-3 gap-2">
        <StatBox label={`Live since ${since}`} value={fmtC(ctsOf(live.forward))} tone={toneOf(ctsOf(live.forward))}
                 sub={live.forward.n ? `a trade · ${live.forward.n} trades · ${usdOf(live.forward)}` : "no trades yet"} />
        <StatBox label="Replay, Nov 30 – Dec 11" value={fmtC(liveRe)} tone={toneOf(liveRe)}
                 sub={`a trade · ${live.backdated.n} trades · ${usdOf(live.backdated)}`} />
        <StatBox label="Best paper version" value={bestGap == null ? "—" : bestGap > 0 ? `${signed(bestGap)}¢` : "Live leads"}
                 tone={bestGap != null && bestGap > 0 ? "text-amber-300" : "text-emerald-300"}
                 sub={bestGap == null ? "no paper trades yet" : bestGap > 0 ? `${best![0]} beats live on the replay` : "no version beats it on the replay"} />
      </div>
      <div className="mt-3 h-64 sm:h-80" role="img" aria-label="Dollars summed by day, one line per version">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={cum} margin={{ top: 8, right: 12, bottom: 0, left: 0 }} onMouseLeave={() => setHover(null)}>
            <CartesianGrid stroke="#1e293b" vertical={false} />
            <XAxis dataKey="d" tickFormatter={(d: string) => d.slice(5)} stroke="#64748b" fontSize={11} minTickGap={20} />
            <YAxis tickFormatter={(v: number) => `$${v.toFixed(0)}`} stroke="#64748b" fontSize={11} width={40} />
            <Tooltip contentStyle={TIP} labelFormatter={(d: string) => d}
                     formatter={(v: number, key: string) => [`${v >= 0 ? "+" : "−"}$${Math.abs(v).toFixed(2)}`, rows[Number(key.slice(1))]?.[0] ?? key]} />
            {forwardFrom && <ReferenceLine x={forwardFrom} stroke="#64748b" strokeDasharray="4 4"
                                           label={{ value: "live from here", fill: "#94a3b8", fontSize: 11, position: "insideTopRight" }} />}
            <ReferenceLine y={0} stroke="#475569" />
            {rows.map((_, i) => (
              <Line key={i} type="monotone" dataKey={`p${i}`} dot={false} isAnimationActive={false}
                    stroke={LINE_COLORS[i % LINE_COLORS.length]}
                    strokeWidth={focus === i ? 3.5 : i === 0 && focus == null ? 2.75 : 1.75}
                    strokeOpacity={focus == null || focus === i ? 1 : 0.12}
                    activeDot={focus == null || focus === i ? { r: 4 } : false}
                    onMouseEnter={() => setHover(i)} onClick={() => toggle(i)} style={{ cursor: "pointer" }} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="text-[11px] text-slate-500">$ summed by day, one contract a trade. Hover a version to bring its line forward; click to pin it and see its figures.</p>
      {shown && (
        <section aria-label={`${shown[0]} figures`} className="mt-2 rounded-md border px-3 py-2"
                 style={{ borderColor: LINE_COLORS[pinned! % LINE_COLORS.length] }}>
          <p className="text-sm font-medium text-white">{shown[0]}</p>
          <div className="mt-1.5 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatBox label={`Since ${since}`} value={fmtC(ctsOf(shown[1].forward))} tone={toneOf(ctsOf(shown[1].forward))}
                     sub={shown[1].forward.n ? `${shown[1].forward.n} trades · ${usdOf(shown[1].forward)}` : "no trades yet"} />
            <StatBox label="Replay" value={fmtC(ctsOf(shown[1].backdated))} tone={toneOf(ctsOf(shown[1].backdated))}
                     sub={`${shown[1].backdated.n} trades · ${usdOf(shown[1].backdated)}`} />
            <StatBox label="Replay won" value={shown[1].backdated.win_rate == null ? "—" : `${Math.round(shown[1].backdated.win_rate * 100)}%`}
                     sub={shown[1].backdated.ci95_cents != null ? `range ±${shown[1].backdated.ci95_cents.toFixed(1)}¢ a trade` : "—"} />
            <StatBox label="vs live, replay" value={pinned === 0 || liveRe == null || ctsOf(shown[1].backdated) == null ? "—" : `${signed(ctsOf(shown[1].backdated)! - liveRe)}¢`}
                     tone={pinned === 0 || liveRe == null || ctsOf(shown[1].backdated) == null ? undefined : toneOf(ctsOf(shown[1].backdated)! - liveRe)}
                     sub="a trade" />
          </div>
          <p className="mt-1.5 text-xs text-slate-400">Today: {picksOf(shown[1])}</p>
        </section>
      )}
      <div className={`${SCHED_COLS} mt-3 px-1 text-[11px] text-slate-500`}>
        <span>Version</span><span className="text-right">Since {since}</span><span className="text-right">Replay</span><span className="text-right">vs live</span>
      </div>
      <ul className="space-y-1" onMouseLeave={() => setHover(null)}>
        {rows.map(([name, p], i) => {
          const re = ctsOf(p.backdated), fw = ctsOf(p.forward);
          const gap = i === 0 || re == null || liveRe == null ? null : re - liveRe;
          const dim = focus != null && focus !== i;
          return (
            <li key={name}>
              <button type="button" aria-pressed={pinned === i} onClick={() => toggle(i)}
                      onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
                      className={`${SCHED_COLS} w-full rounded-md px-1 py-2 text-left text-xs tabular-nums transition-opacity hover:bg-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 ${dim ? "opacity-30" : ""} ${pinned === i ? "bg-slate-900 ring-1 ring-slate-600" : ""}`}>
                <span className="flex min-w-0 items-center gap-2">
                  <span className="h-1 w-4 shrink-0 rounded-full" style={{ background: LINE_COLORS[i % LINE_COLORS.length] }} aria-hidden="true" />
                  <span className={`truncate ${i === 0 ? "font-medium text-white" : "text-slate-200"}`}>{name}</span>
                </span>
                <span className={`text-right text-sm font-semibold ${toneOf(fw) ?? "text-slate-500"}`}>{fmtC(fw)}</span>
                <span className={`text-right text-sm font-semibold ${toneOf(re) ?? "text-slate-500"}`}>{fmtC(re)}</span>
                <span className={`text-right ${gap == null ? "text-slate-500" : toneOf(gap)}`}>{gap == null ? "—" : `${signed(gap)}¢`}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** The nightly oil schedule scoreboard (tradehub.research.schedule_board, Kevin 2026-12-13): the live
 *  time-of-day schedule and every paper version of it, one contract a trade. */
function ScheduleBoardCard() {
  const board = useJson<ScheduleBoardPayload>("/api/oil/schedule-board");
  const rows = Object.entries(board?.policies ?? {});
  if (!rows.length) return null;
  const live = rows[0][1];
  const lead = live.forward.n > 0 ? live.forward : live.backdated;
  const liveRe = ctsOf(live.backdated);
  const since = board?.forward_from ? new Date(`${board.forward_from}T12:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "forward";
  let sum = 0;
  const spark = [...Object.keys(live.by_day)].sort().map((d) => ({ d, v: +(sum += live.by_day[d]).toFixed(2) }));
  return (
    <DashCard title="Oil schedule — live vs paper versions" meta={`${rows.length}`}
              value={lead.cents == null ? "—" : `${signed(lead.cents)}¢`} valueClass={toneOf(lead.cents) ?? "text-white"}
              sub={`a trade · ${live.forward.n > 0 ? `live, ${live.forward.n} trades since ${since}` : "replay (no live trades yet)"} · replay ${fmtC(liveRe)}`}
              detail={<ScheduleDetail rows={rows} since={since} forwardFrom={board?.forward_from} />}>
      {spark.length > 1 && <Spark data={spark} lines={[{ key: "v", color: LINE_COLORS[0], width: 2 }]} height={40} />}
    </DashCard>
  );
}

const RISING_VERDICT = {
  drop: "Skipped bets aren't worth trading: the skip earns its keep",
  promote: "Skipped bets make money: the skip would throw edge away",
  inconclusive: "Not enough bets yet to call it",
} as const;

/** Paper shadow (Kevin, 2026-12-16): skip a gold/silver NO when the perp rose over the last 15 minutes.
 *  Paper Nov 9-Dec 15: +1.8¢ a bet after a rise vs +15¢ otherwise; scored forward from Dec 16. */
export function MetalsRisingCard({ m }: { m: MetalsRising | undefined }) {
  if (!m) return null;
  const sk = ctsOf(m.skipped), kp = ctsOf(m.kept);
  const verdict = m.skipped_band?.verdict ?? "inconclusive";
  const rows: [string, BoardStats][] = [["All metals NO", m.all], ["Kept (fell or flat)", m.kept], ["Skipped (rose)", m.skipped]];
  return (
    <DashCard title="Metals: skip NO after a 15-min rise" meta="paper"
              value={sk == null ? "—" : `${signed(sk)}¢`} valueClass={toneOf(sk) ?? "text-white"}
              sub={m.all.n === 0 ? `Paper, scoring from ${m.from} · updates nightly` : `skipped bets, a contract · kept ${fmtC(kp)} · ${m.all.n} bets`}
              detail={
                <div className="space-y-3 text-sm">
                  <ul className="space-y-1">
                    {rows.map(([label, b]) => (
                      <li key={label} className="flex items-baseline justify-between gap-3 tabular-nums">
                        <span className="text-slate-300">{label}</span>
                        <span className="text-slate-500">{b.n} bets{b.win_rate == null ? "" : ` · ${Math.round(b.win_rate * 100)}% won`}</span>
                        <span className={`w-16 text-right font-semibold ${toneOf(ctsOf(b)) ?? "text-slate-500"}`}>{fmtC(ctsOf(b))}</span>
                      </li>
                    ))}
                  </ul>
                  <p className="text-slate-300">{RISING_VERDICT[verdict]}</p>
                  <p className="text-xs text-slate-500">Paper only, live trading unchanged. Before Dec 16 (n=206): +1.8¢ a bet after a rise vs +15¢ otherwise.</p>
                </div>
              } />
  );
}

const NEW_VERDICT = { promote: "edge", drop: "no edge", inconclusive: "" } as const;

/** Paper record of our two rules on four markets the live lane doesn't trade (Kevin, 2026-12-16). */
export function NewMarketsCard({ m }: { m: NewMarkets | undefined }) {
  if (!m?.markets?.length) return null;
  const spx = m.markets.find((x) => x.series === "KXINX15M") ?? m.markets[0];
  const best = ctsOf(spx.side50);
  const total = m.markets.reduce((a, x) => a + x.side50.n + x.trend.n, 0);
  const cell = (b: BoardStats & { band?: Band }) => (
    <span className={`w-24 text-right tabular-nums ${toneOf(ctsOf(b)) ?? "text-slate-500"}`}>
      {fmtC(ctsOf(b))}<span className="text-xs text-slate-500"> {b.n}{b.band && NEW_VERDICT[b.band.verdict] ? ` · ${NEW_VERDICT[b.band.verdict]}` : ""}</span>
    </span>
  );
  return (
    <DashCard title="New markets: S&P, JPY, EUR, platinum" meta="paper"
              value={best == null ? "—" : `${signed(best)}¢`} valueClass={toneOf(best) ?? "text-white"}
              sub={total === 0 ? `Paper, scoring from ${m.from} · updates nightly` : `S&P early rule, a contract · ${total} bets across all four`}
              detail={
                <div className="space-y-3 text-sm">
                  <div className="flex justify-between text-xs text-slate-500"><span>Market</span><span className="flex gap-3"><span className="w-24 text-right">Early 50%+</span><span className="w-24 text-right">Trend</span></span></div>
                  <ul className="space-y-1">
                    {m.markets.map((x) => (
                      <li key={x.series} className="flex items-baseline justify-between gap-3">
                        <span className="text-slate-300">{x.label}</span>
                        <span className="flex gap-3">{cell(x.side50)}{cell(x.trend)}</span>
                      </li>
                    ))}
                  </ul>
                  <p className="text-xs text-slate-500">Paper only, priced at the ask 1 s after each decision. A 3-day minute replay had S&P at +39¢ on just 5 bets (luck-sized); FX looked weak. Live only with Kevin's yes.</p>
                </div>
              } />
  );
}

const RESEARCH: { what: string; when: string }[] = [
  { what: "Crypto: final-minute lag between Kalshi's price and the settlement index", when: "first read Dec 20, test to Jan 3" },
  { what: "Crypto: Hyperliquid perp moves ahead of Kalshi's BTC/ETH book", when: "first read Dec 20, test to Jan 3" },
  { what: "Oil: skip fills right after the perp moved our way (paper, live only if it holds)", when: "scored nightly" },
  { what: "Oil: rerun the lag, fill and time-of-day studies on more data", when: "Jan 10" },
];

/** Every test that has its own card below, as Show all rows (Kevin, 2026-12-17: Show all is every test). */
export function extraTests(b: ScheduleBoardPayload | null): ExtraSection[] {
  const n = (x: BoardStats) => `${x.n} trades`;
  const m = b?.metals_rising;
  return [
    { title: "Oil schedule versions", rows: Object.entries(b?.policies ?? {}).map(([name, p]) =>
      ({ name, value: ctsOf(p.forward), note: `paper since ${b?.forward_from ?? "start"}, ${n(p.forward)} · replay ${fmtC(ctsOf(p.backdated))}` })) },
    { title: "Paper tests on new markets", rows: [
      ...(m ? [{ name: "Metals: skip NO after a 15-min rise", value: ctsOf(m.skipped), note: `skipped bets, ${n(m.skipped)} · kept ${fmtC(ctsOf(m.kept))}` }] : []),
      ...(b?.new_markets?.markets ?? []).flatMap((x) => [
        { name: `${x.label}, early 50%+`, value: ctsOf(x.side50), note: n(x.side50) },
        { name: `${x.label}, trend`, value: ctsOf(x.trend), note: n(x.trend) },
      ]) ] },
    { title: "Research in progress", rows: RESEARCH.map((r) => ({ name: r.what, value: null, note: r.when })) },
  ];
}

/** What the hub is testing next and when each reads (Kevin, 2026-12-13). Rules fixed before results. */
function ResearchCard() {
  return (
    <DashCard title="Research in progress" meta={`${RESEARCH.length}`} sub={`${RESEARCH[0].when} · ${RESEARCH[0].what}`}
              detail={
                <ul className="space-y-2">
                  {RESEARCH.map((r) => (
                    <li key={r.what} className="flex gap-3 text-sm">
                      <span className="w-36 shrink-0 tabular-nums text-slate-500">{r.when}</span>
                      <span className="text-slate-300">{r.what}</span>
                    </li>
                  ))}
                </ul>
              } />
  );
}

/** One market's gated-vs-raw bars for a fifteen tile: gated leads (it is the live rule), raw is the control. */
function SeriesBars({ labels, fifteen, lines }: {
  labels: string[]; fifteen: FifteenPayload | null;
  lines: Record<string, { record: string | null; tone?: string }>;
}) {
  const present = labels.filter((l) => fifteen?.gate?.by_series?.[l] || fifteen?.by_series?.[l]);
  if (!fifteen || present.length === 0) return null;
  const maxAbs = Math.max(0.01, ...present.flatMap((l) => [
    Math.abs(fifteen.gate?.by_series?.[l]?.net_per_contract ?? 0),
    Math.abs(fifteen.by_series?.[l]?.net_per_contract ?? 0),
  ]));
  return (
    <div className="space-y-3">
      {present.map((label) => {
        const g = fifteen.gate?.by_series?.[label];
        const r = fifteen.by_series?.[label];
        return (
          <div key={label}>
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-xs font-semibold text-slate-200">{label}</span>
              <span className="text-[11px] tabular-nums text-slate-400">
                {g && g.n > 0 ? `${g.n} gated` : "0 gated"}{r ? ` · ${r.n} raw` : ""}
              </span>
            </div>
            <div className="mt-1 flex items-center gap-2">
              <span className="w-9 shrink-0 text-[10px] uppercase tracking-wide text-slate-500">Gated</span>
              <SignedBar value={g?.net_per_contract ?? null} maxAbs={maxAbs} />
              <span className={`w-16 shrink-0 text-right text-xs tabular-nums ${toneOf(g?.net_per_contract) ?? "text-slate-400"}`}>
                {g?.net_per_contract == null ? "—" : `${signed(g.net_per_contract * 100)}¢`}
              </span>
            </div>
            <div className="mt-1 flex items-center gap-2">
              <span className="w-9 shrink-0 text-[10px] uppercase tracking-wide text-slate-500">Raw</span>
              <SignedBar value={r?.net_per_contract ?? null} maxAbs={maxAbs} thin />
              <span className={`w-16 shrink-0 text-right text-xs tabular-nums ${toneOf(r?.net_per_contract) ?? "text-slate-400"}`}>
                {r?.net_per_contract == null ? "—" : `${signed(r.net_per_contract * 100)}¢`}
              </span>
            </div>
            <p className={`mt-1 text-xs font-medium tabular-nums ${lines[label]?.tone ?? "text-slate-300"}`}>
              {lines[label]?.record ?? <span className="text-slate-500">Record unavailable</span>}
            </p>
          </div>
        );
      })}
    </div>
  );
}

interface TileSpec {
  id: string; name: string; stage: Stage; chipLabel?: string; muted?: boolean; defaultOpen?: boolean;
  /** The plain read where the strategy has a gate: true proven, false not yet; omitted when it has none. */
  proven?: boolean;
  visual: ReactNode; stats: ReactNode; children: ReactNode;
}

/** One strategy tile: visual + headline numbers at rest; every word of explanation lives in the expansion. */
function Tile({ spec }: { spec: TileSpec }) {
  return (
    <li id={spec.id} className={`scroll-mt-6 rounded-xl border border-slate-800 bg-slate-900/50 ${spec.muted ? "opacity-70" : ""}`}>
      <details className="group" open={spec.defaultOpen || undefined}>
        <summary className="cursor-pointer list-none p-4 [&::-webkit-details-marker]:hidden">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-white">{spec.name}</span>
            <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${STAGE_TONE[spec.stage]}`}>{spec.chipLabel ?? spec.stage}</span>
            {spec.proven != null && (
              <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${spec.proven ? "border-emerald-500/50 text-emerald-300" : "border-slate-600 text-slate-400"}`}>
                {spec.proven ? "Proven" : "Not proven yet"}
              </span>
            )}
            <span className="ml-auto inline-flex items-center gap-1 text-[11px] font-medium text-slate-400">
              Details <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" aria-hidden="true" />
            </span>
          </div>
          <div className="mt-3">{spec.visual}</div>
          <div className="mt-3">{spec.stats}</div>
        </summary>
        <div className="border-t border-slate-800 px-4 py-4">{spec.children}</div>
      </details>
    </li>
  );
}

/** One small titled expansion inside a tile — the split that replaced the single mega-dropdown. */
function SubDetails({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="group/sub border-t border-slate-800 py-3 first:border-t-0 first:pt-0 last:pb-0">
      <summary className="cursor-pointer list-none text-sm font-semibold text-slate-200 hover:text-white [&::-webkit-details-marker]:hidden">
        {title}
        <ChevronDown className="ml-1 inline h-3.5 w-3.5 text-slate-500 transition-transform group-open/sub:rotate-180" aria-hidden="true" />
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

/** The gap tracker's positions as a closed book reads them: how each trade ended, or that it is still open. */
function GapPositionsTable({ rows, open = false }: { rows: GapPosition[]; open?: boolean }) {
  return (
    <div className="-mx-4 overflow-x-auto px-4">
      <table className="w-full min-w-[34rem] text-left text-xs tabular-nums">
        <thead className="text-slate-500">
          <tr>
            <th scope="col" className="py-1 pr-3 font-medium">Contract</th>
            <th scope="col" className="py-1 pr-3 font-medium">Desk</th>
            <th scope="col" className="py-1 pr-3 font-medium">Side</th>
            <th scope="col" className="py-1 pr-3 text-right font-medium">Contracts</th>
            <th scope="col" className="py-1 pr-3 text-right font-medium">Entry</th>
            <th scope="col" className="py-1 pr-3 text-right font-medium">Entry gap</th>
            <th scope="col" className="py-1 font-medium">{open ? "State" : "Result"}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p) => (
            <tr key={p.ticker} className="border-t border-slate-800/80 text-slate-300">
              <td className="whitespace-nowrap py-1.5 pr-3 font-medium text-slate-100">{p.ticker}</td>
              <td className="py-1.5 pr-3 capitalize">{p.category}</td>
              <td className="py-1.5 pr-3">{p.side}</td>
              <td className="py-1.5 pr-3 text-right">{p.contracts}</td>
              <td className="py-1.5 pr-3 text-right">{Math.round(p.entry_price * 100)}¢</td>
              <td className="py-1.5 pr-3 text-right">{p.gap_pts.toFixed(1)} pts</td>
              <td className={`py-1.5 ${open ? "text-amber-300" : toneOf(p.pnl) ?? ""}`}>
                {open ? "open · resolving" : p.pnl == null ? "—" : `${usd(p.pnl)} · ${gapExitLabel(p.exit_reason).toLowerCase()}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A headline record line: the same composed string the glance list used to carry, kept whole. */
function RecordLine({ text, tone }: { text: string | null; tone?: string }) {
  return (
    <p className={`text-sm font-medium tabular-nums ${tone ?? "text-slate-200"}`}>
      {text ?? <span className="text-slate-500">Record unavailable</span>}
    </p>
  );
}

/** What we learned, newest first. Append a row here when a finding lands. */
const LEARNED: { date: string; text: string }[] = [
  { date: "2026-12-14", text: "Crypto 15-minute heavy favorites (90¢+) are priced fair: they won 95.4% against 95.4% paid on 18,754 new bets, and lose about 0.9¢ a bet after 1¢ slippage. Failed both the dev and second-look checks." },
  { date: "2026-12-13", text: "Crypto 15-minute markets: six months of models on Coinbase minute prices failed the locked holdout (−1.1¢ a trade). Kalshi's crypto prices are well calibrated; the test left is the final-minute index lag." },
  { date: "2026-12-13", text: "Oil fills right after the perp moved our way pay less: +3.6¢ against +14.2¢ a trade. They still win, so skipping them cuts total profit about 9%; the guard stays on paper until it proves itself." },
  { date: "2026-12-12", text: "Kalshi oil prices take in about 70% of a perp move within half a second, then stop; the edge is speed, and Kalshi's mid beats our model's price at every minute. 5–6 PM ET loses (−16.5¢)." },
  { date: "2026-12-07", text: "Oil news predicts how much the price moves, not which way." },
  { date: "2026-12-03", text: "Every 15-minute rule is now judged the same way: its likely range must clear +2¢ at the end of a day, counting from Dec 3. Read on past days, the oil rule 'Model favors the side' would have passed on Nov 30 and slipped back the next day, so a pass is a proposal to check, not proof." },
  { date: "2026-12-03", text: "Kalshi oil prices move before Hyperliquid's quote reaches us, so there is no lag to trade. A stop-loss would sell close to its price, but it isn't shown to make money: −2.4¢ a contract against holding across all windows, +2.6¢ (−3 to +8) on the oil rule's own picks." },
  { date: "2026-12-02", text: "Newer tests are judged by their band, not a fixed trade count. A true 10¢ edge takes about 330 trades to confirm alone, and about 610 among 47 models." },
  { date: "2026-12-01", text: "On every settled window, no 15-minute model is clearly better or worse than Kalshi's own price. Paper profits also assume prices that move within the minute, so side50 oil is now tested a minute late at the real ask." },
  { date: "2026-11-24", text: "Natural gas paused on the live pilot: the gas model reads the Hyperliquid perp while Kalshi settles on Pyth. Since Nov 10, 22 gas trades lost while the perp said they won, and 1 went the other way." },
  { date: "2026-11-24", text: "Oil trades that agreed with the last 15-minute move did better on held-out data (+10.8¢ vs +0.4¢ a contract). Now on trial as oil-trend-agree-v1." },
  { date: "2026-11-20", text: "The v2-oil shadow was killed." },
  { date: "2026-11-20", text: "Sports were removed from the hub." },
];

/** The live schedule (tradehub/kalshi_live_lane.py SCHEDULE, #709). */
const SCHEDULE_TEXT = "Schedule (ET): midnight–6 AM trend-agree YES · 6 AM–noon trend-agree NO · noon–6 PM side50 NO · 6 PM–midnight side50 YES. Nothing trades around the 5–6 PM halt.";

const REAL_MONEY = <span className="rounded border border-rose-500/40 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">REAL MONEY</span>;

/** The real-money pilot: admin sees the figures (the same admin read the Kalshi live book makes),
 * everyone else one line. */
function PilotCard() {
  const [pilot, setPilot] = useState<KalshiDemoPayload["live_pilot"]>(null);
  useEffect(() => {
    let stop = false;
    sessionToken()
      .then((token) => getJson<KalshiDemoPayload>("/api/kalshi-demo", GET_JSON_TIMEOUT_MS,
        token ? { Authorization: `Bearer ${token}` } : undefined))
      .then((d) => { if (!stop) setPilot(d.live_pilot ?? null); })
      .catch(() => undefined);
    return () => { stop = true; };
  }, []);
  const full = pilot && !("admin_only" in pilot) && pilot.state !== "unavailable" ? pilot : null;
  const cell = (label: string, value: string, cls = "text-white") => (
    <div><dt className="text-[11px] text-slate-500">{label}</dt><dd className={`text-sm font-semibold tabular-nums ${cls}`}>{value}</dd></div>
  );
  const money = (v: number | null | undefined) => (v == null ? "—" : usd(v));
  const status = full ? (full.halted ? `Halted — ${full.halt_reason ?? "halted"}` : full.state === "live" ? "Running" : "Not enabled") : null;
  // The settled orders' P&L, oldest first, summed: the pilot's cumulative record (admin only).
  let run = 0;
  const cum = (full?.orders ?? []).filter((o) => o.pnl != null)
    .sort((a, b) => String(a.window_close ?? a.created_at).localeCompare(String(b.window_close ?? b.created_at)))
    .map((o) => ({ pnl: (run += o.pnl ?? 0) }));
  const wins = (full?.orders ?? []).filter((o) => o.pnl != null && o.pnl > 0).length;
  const blurb = "A $10 live pilot trades WTI & Brent 15-minute markets with real money, one rule and side per block of the day. Figures are admin-only.";
  const link = (
    <Link to="/portfolio?book=kalshi" className="relative z-10 inline-flex items-center gap-1 text-xs text-emerald-300 hover:text-emerald-200">
      Kalshi live book <ArrowRight className="h-3 w-3" aria-hidden="true" />
    </Link>
  );
  return (
    <DashCard title="Kalshi live" meta={REAL_MONEY} className="border-rose-500/30"
              value={full ? (full.balance == null ? "—" : usdPlain(full.balance)) : "Admin only"}
              valueClass={full ? "text-white" : "text-slate-400"}
              sub={full ? <><span className={toneOf(full.pnl_since_start)}>{money(full.pnl_since_start)}</span> since start · <span className={full.halted ? "text-rose-300" : undefined}>{status}</span></> : <span className="hidden sm:inline">{blurb}</span>}
              hint="The time-of-day oil schedule on WTI & Brent, live on a real Kalshi account. Open for the schedule, every trade and its P&L."
              detail={
                <div className="space-y-3">
                  <p className="text-xs text-slate-400">{SCHEDULE_TEXT}</p>
                  {full ? (
                    <>
                      <p className={`text-sm font-medium ${full.halted ? "text-rose-300" : "text-slate-400"}`}>{status}</p>
                      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        {cell("Balance", full.balance == null ? "—" : usdPlain(full.balance))}
                        {cell("P&L since start", money(full.pnl_since_start), toneOf(full.pnl_since_start))}
                        {cell("Fills", `${full.fills} of ${full.decisions}`)}
                        {cell("Live vs paper / contract", `${money(full.live_net_per_contract)} vs ${money(full.paper_net_per_contract)}`)}
                      </dl>
                      {cum.length > 1 && <Spark data={cum} lines={[{ key: "pnl", color: run >= 0 ? "#34d399" : "#fb7185" }]} height={120} />}
                      <TradesView orders={full.orders} />
                    </>
                  ) : <p className="text-sm text-slate-400">{blurb}</p>}
                  {link}
                </div>
              }>
      {full ? (
        <>
          <Spark data={cum} lines={[{ key: "pnl", color: run >= 0 ? "#34d399" : "#fb7185" }]} height={40} />
          <p className="mt-1 hidden text-xs tabular-nums text-slate-400 sm:block">{full.fills} trades · {wins} won · <span className={toneOf(run)}>{money(run)}</span> settled</p>
        </>
      ) : null}
      <div className="mt-1 hidden sm:block">{link}</div>
    </DashCard>
  );
}

/**
 * Strategies (Kevin, 2026-11-05; split per market 2026-11-09; visual tiles 2026-11-09): every rule
 * that trades or paper-trades as a tile — its record drawn (bars, curves) with a few headline
 * numbers, and every sentence of explanation under the tile's expansion. The 15-minute oil & gas
 * expansion is itself split into small titled blocks (rule, settlements, record, decisions,
 * timing, sessions, shadow), each fact stated once — the single mega-dropdown repeated itself
 * (Kevin, 2026-11-09). The gap tracker, paused 2026-11-09, sits with the muted entries at the
 * bottom as a closed book: the final record on the tile, the post-mortem in its one expansion.
 * The market pages keep the live reads; the Track record keeps whether the reads are right;
 * this page keeps whether trading on them pays.
 * Live row (Kevin, 2026-12-13): the real-money pilot and its schedule's paper versions. One scoreboard
 * (Kevin, 2026-12-03): then every 15-minute rule in one table on one
 * scale, judged by the same band (pages/strategies/Scoreboard), then everything else behind a click.
 */
/** `embedded`: drawn inside Strategy Lab's Prediction markets tab, which owns the page title. */
export default function Strategies({ embedded = false }: { embedded?: boolean } = {}) {
  const [fifteenDone, setFifteenDone] = useState(false);
  const fifteen = useJson<FifteenPayload>("/api/oil/fifteen-rule", () => setFifteenDone(true));
  const board = useJson<ScheduleBoardPayload>("/api/oil/schedule-board");
  const strike = useJson<{ settled?: number; hits?: number; hit_rate?: number | null; net_per_contract?: number | null;
                           by_segment?: Record<string, { settled: number; hits: number; net_per_contract: number | null }> }>("/api/oil/itm-record");
  const gaps = useJson<{ as_of?: string | null; entries_paused?: boolean;
                         grade?: { oil?: { n: number; brier_delta: number | null };
                                   crypto?: { n: number; brier_delta: number | null } };
                         ledger?: { bankroll: number; resolved: number; open: number };
                         open_positions?: GapPosition[];
                         closed_positions?: GapPosition[];
                         ledger_by_category?: Record<string, GapCategoryLedger> }>("/api/gaps/desk");
  const sniper = useJson<{ overall?: { count: number; hit_rate: number } }>("/api/crypto/sniper-verdict");
  const served = useJson<{ trials?: ServedTrial[] }>("/api/strategies/trials");


  // One market's line for the 15-minute rule: the gated record leads (it is the live rule);
  // a market with no gated trades yet falls back to its raw record and says so.
  const fifteenRecord = (label: string): { record: string | null; tone?: string } => {
    const g = fifteen?.gate?.by_series?.[label];
    const r = fifteen?.by_series?.[label];
    if (!fifteen || (!g && !r)) return { record: null };
    if (g && g.n > 0) {
      return { record: `${g.n} gated trades · ${g.net_per_contract == null ? "—" : cents(g.net_per_contract)} · ${g.win_rate == null ? "—" : `${Math.round(g.win_rate * 100)}% win`}`,
               tone: toneOf(g.net_per_contract) };
    }
    if (r) {
      return { record: `${g ? "0 gated trades · " : ""}raw ${r.n} trade${r.n === 1 ? "" : "s"} · ${r.net_per_contract == null ? "—" : cents(r.net_per_contract)}`,
               tone: toneOf(r.net_per_contract) };
    }
    return { record: null };
  };
  // The metals family's line: same shape as fifteenRecord, read from the
  // metals block — and before its first settled gated trade the line says
  // so, instead of borrowing a number from anywhere else.
  const metalsRecord = (label: string): { record: string | null; tone?: string } => {
    const m = fifteen?.metals;
    if (!m) return { record: null };
    const g = m.gate?.by_series?.[label];
    const r = m.by_series?.[label];
    if (g && g.n > 0) {
      return { record: `${g.n} gated trades · ${g.net_per_contract == null ? "—" : cents(g.net_per_contract)} · ${g.win_rate == null ? "—" : `${Math.round(g.win_rate * 100)}% win`}`,
               tone: toneOf(g.net_per_contract) };
    }
    if (r && r.n > 0) {
      return { record: `${g ? "0 gated trades · " : ""}raw ${r.n} trade${r.n === 1 ? "" : "s"} · ${r.net_per_contract == null ? "—" : cents(r.net_per_contract)}`,
               tone: toneOf(r.net_per_contract) };
    }
    return { record: "Accruing — no settled gated trades yet" };
  };

  // One desk's line for the gap tracker: the server's per-desk ledger leads — it is computed
  // over every closed position, while the payload's closed-positions page is capped, so the
  // page is only a fallback for a payload that predates the ledger. (The $10k pot is shared
  // and stays combined in the desk below; the trades carry their market and split exactly.)
  const gapStats = (category: string): GapCategoryLedger | null => {
    if (!gaps) return null;
    const led = gaps.ledger_by_category?.[category];
    if (led && led.closed > 0) return led;
    const pnls = (gaps.closed_positions ?? []).filter((p) => p.category === category && p.pnl != null)
      .map((p) => p.pnl ?? 0).sort((a, b) => a - b);
    if (pnls.length === 0) return null;
    const sum = pnls.reduce((a, v) => a + v, 0);
    const won = pnls.filter((v) => v > 0).length;
    const median = pnls.length % 2 === 1 ? pnls[(pnls.length - 1) / 2]
      : (pnls[pnls.length / 2 - 1] + pnls[pnls.length / 2]) / 2;
    return { closed: pnls.length, realized: sum, win_rate: won / pnls.length, median_pnl: median };
  };
  const gapRecord = (category: string): { record: string | null; tone?: string } => {
    const led = gapStats(category);
    if (!led) return { record: null };
    if (led.win_rate == null || led.median_pnl == null) return { record: null };
    return { record: `${led.closed} closed · ${usd(led.realized)} realized · ${Math.round(led.win_rate * 100)}% won · typical trade ${usd(led.median_pnl)}`,
             tone: toneOf(led.realized) };
  };

  // How one desk's closed trades ended, grouped by exit reason. The payload's closed page
  // holds the whole book here: the tracker is paused, so only the still-open positions can
  // still join it, and they cannot push it past the page.
  const exitBreakdown = (category: string): { key: string; label: string; n: number; pnl: number }[] => {
    const byReason = new Map<string, { n: number; pnl: number }>();
    for (const p of gaps?.closed_positions ?? []) {
      if (p.category !== category || p.pnl == null) continue;
      const key = p.exit_reason ?? "unknown";
      const cur = byReason.get(key) ?? { n: 0, pnl: 0 };
      cur.n += 1;
      cur.pnl += p.pnl;
      byReason.set(key, cur);
    }
    const known = GAP_EXIT_LABELS.filter(([k]) => byReason.has(k))
      .map(([k, label]) => ({ key: k, label, ...byReason.get(k)! }));
    const rest = [...byReason.entries()].filter(([k]) => !GAP_EXIT_LABELS.some(([kk]) => kk === k))
      .map(([k, v]) => ({ key: k, label: gapExitLabel(k), ...v }));
    return [...known, ...rest];
  };

  const OIL_LABELS = ["WTI", "Brent", "Natural gas"];
  const METAL_LABELS = ["Gold", "Silver", "Copper"];
  // The oil tile's detail blocks, all read from the same payload: the gated record leads,
  // the raw record is its control.
  const gateFwd = fifteen?.gate?.forward ?? null;
  const rawFwd = fifteen?.forward ?? null;
  const liveBar = fifteen?.bar ?? null;
  const readyN = fifteen?.ready_trades ?? 300;
  const barPct = liveBar ? Math.min(100, (liveBar.trades / readyN) * 100) : 0;
  const pricedOffsets = (fifteen?.offsets?.by_offset ?? []).filter((o) => o.priced > 0);
  const bestOffset = pricedOffsets
    .filter((o) => o.n >= 10 && o.net_per_contract != null)
    .sort((a, b) => (b.net_per_contract ?? 0) - (a.net_per_contract ?? 0))[0];
  const gapOil = gapStats("oil"), gapCrypto = gapStats("crypto");
  const gapMaxAbs = Math.max(0.01, Math.abs(gapOil?.realized ?? 0), Math.abs(gapCrypto?.realized ?? 0));
  const gapTotalRealized = (gapOil || gapCrypto) ? (gapOil?.realized ?? 0) + (gapCrypto?.realized ?? 0) : null;
  const gapClosedTotal = (gapOil || gapCrypto) ? (gapOil?.closed ?? 0) + (gapCrypto?.closed ?? 0) : null;
  // The pause lane's switch, read off the desk payload: entries are paused unless the payload
  // says otherwise (Kevin paused the desk 2026-11-09; the flag confirms it once that lane lands).
  const gapPaused = gaps?.entries_paused !== false;
  const gapOpen = gaps?.open_positions ?? [];
  const gapOilExits = exitBreakdown("oil"), gapCryptoExits = exitBreakdown("crypto");
  const gapDelta = (d: number | null | undefined) => (d == null ? null : `${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(3)}`);
  const cryptoMoved = gapCryptoExits.find((r) => r.key === "model_moved") ?? null;
  const oilGapClosed = gapOilExits.find((r) => r.key === "gap_closed") ?? null;
  const oilSettled = gapOilExits.find((r) => r.key === "settlement") ?? null;
  const strikeShare = strike?.settled ? (strike.hits ?? 0) / strike.settled : null;

  // Everything behind the scoreboard: the rule, its trade record, timing, hours and every model by market.
  const fifteenDetail = (
      <section aria-label="15-minute rules by market">
        <div className="pb-3">
          <p className="text-sm text-slate-300">
            Five minutes into each 15-minute window, buy the side the model beats by 10+ points after
            Kalshi's fee; hold to the close. Nothing trades around the 4:45–6:30 PM ET futures halt.
          </p>
          <p className="mt-2 text-sm text-slate-400">
            The main rule runs on oil, natural gas, gold, silver and copper. Every other 15-minute rule changes
            one thing about it and is a paper test: none of them trades.
          </p>
        </div>
        <SubDetails title="Settlements scoring — the forecasts vs Kalshi's price">
          <FifteenSettlements />
        </SubDetails>
        {fifteen && (
          <SubDetails title="The trade record">
            <p className="mb-2 text-xs text-slate-400">Oil and gas together. Gated is the main rule; raw is the first version, before Kalshi's fee counted against the edge.</p>
            {gateFwd && gateFwd.n > 0 ? (
              <div className="flex flex-wrap items-baseline gap-x-6 gap-y-1 tabular-nums">
                <span className={`text-lg font-semibold ${toneOf(gateFwd.net_per_contract) ?? "text-slate-200"}`}>
                  {gateFwd.net_per_contract == null ? "—" : cents(gateFwd.net_per_contract)}
                </span>
                <span className="text-sm text-slate-400">
                  win rate {gateFwd.win_rate == null ? "—" : `${Math.round(gateFwd.win_rate * 100)}%`}
                  {gateFwd.total != null && <> · {gateFwd.total >= 0 ? "+" : "−"}${Math.abs(gateFwd.total).toFixed(2)} on one contract each</>}
                </span>
              </div>
            ) : (
              <p className="text-sm text-slate-400">
                No forward trades yet{fifteen.prereg_at ? <>. The record starts {etShort(fifteen.prereg_at)} ET</> : ""}.
              </p>
            )}
            {liveBar && (
              <div className="mt-2">
                <div className="h-1.5 max-w-sm rounded-full bg-slate-800" role="img" aria-label={`${liveBar.trades} of ${readyN} settled gated trades`}>
                  <div className="h-full rounded-full bg-emerald-400/80" style={{ width: `${barPct}%` }} />
                </div>
                <p className="mt-1 text-xs text-slate-400">
                  {liveBar.trades} of {readyN} settled gated trades{liveBar.windows != null ? ` in ${liveBar.windows} separate 15-minute windows` : ""}. The old bar, before the band replaced it: {readyN} trades and still ahead at the
                  low end of its 95% range{liveBar.low95 != null ? ` (now ${cent1(liveBar.low95)})` : ""}.{liveBar.ready ? " It has cleared that bar." : ""}
                  {(liveBar.pending ?? 0) > 0 ? ` ${liveBar.pending} waiting to settle.` : ""}
                </p>
              </div>
            )}
            {rawFwd && rawFwd.n > 0 && (
              <p className="mt-2 text-xs text-slate-400">
                On the original gross-edge record, kept as a control: {rawFwd.n} trades, {rawFwd.net_per_contract == null ? "—" : cents(rawFwd.net_per_contract)}, win rate {rawFwd.win_rate == null ? "—" : `${Math.round(rawFwd.win_rate * 100)}%`}.
              </p>
            )}
            {(fifteen.recent ?? []).length > 0 && (
              <table className="mt-3 w-full max-w-xl text-xs tabular-nums">
                <thead><tr className="text-left text-slate-500">
                  <th className="pb-1 pr-3 font-medium">Window</th><th className="pb-1 pr-3 font-medium">Market</th>
                  <th className="pb-1 pr-3 font-medium">Bought</th><th className="pb-1 text-right font-medium">Result</th>
                </tr></thead>
                <tbody className="divide-y divide-slate-800/70 text-slate-300">
                  {(fifteen.recent ?? []).slice(0, 6).map((t) => (
                    <tr key={`${t.series}-${t.target}`}>
                      <td className="py-1 pr-3">{etShort(t.frozen_at)}</td>
                      <td className="py-1 pr-3">{t.series}</td>
                      <td className="py-1 pr-3">{t.side.toUpperCase()} at {Math.round(t.cost * 100)}¢ (model {Math.round((t.side === "yes" ? t.model : 1 - t.model) * 100)}%)</td>
                      <td className={`py-1 text-right ${t.pnl >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{cent1(t.pnl)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {fifteen.replay && (
              <p className="mt-2 text-xs text-slate-500">
                Replay before the rule was fixed: {fifteen.replay.n} trades, {fifteen.replay.net_per_contract == null ? "—" : cents(fifteen.replay.net_per_contract)}. Fills at the quoted price are assumed; paper only.
              </p>
            )}
          </SubDetails>
        )}
        {fifteen && (
          <SubDetails title="Each market, gated and raw">
            <div className="grid gap-4 sm:grid-cols-2">
              <SeriesBars labels={OIL_LABELS} fifteen={fifteen} lines={Object.fromEntries(OIL_LABELS.map((l) => [l, fifteenRecord(l)]))} />
              {fifteen.metals && <SeriesBars labels={METAL_LABELS} fifteen={fifteen.metals} lines={Object.fromEntries(METAL_LABELS.map((l) => [l, metalsRecord(l)]))} />}
            </div>
          </SubDetails>
        )}
        {fifteen?.board?.commodities?.length ? (
          <SubDetails title="Every rule, market by market">
            <section aria-label="15-minute models by commodity"><FifteenBoard board={fifteen.board} /></section>
          </SubDetails>
        ) : null}
        <FifteenWhereBlock />
        {fifteen?.decline && (
          <SubDetails title="Day by day — v1 rule, blend and vol-regime challenger">
            <FifteenDeclineMonitor rows={fifteen.decline} />
            <p className="mt-1 text-xs text-slate-400">
              All six 15-minute markets, the last two weeks of whole ET days: settled trades and P&amp;L per trade after
              fees. The v1 rule is the live gate for oil and gas and a record only for metals; the blend and the
              vol-regime challenger are paper shadows. Each model's own record is in the scoreboard.
            </p>
          </SubDetails>
        )}
        {fifteen?.decisions && fifteen.decisions.recorded > 0 && (
          <SubDetails title="Decisions — every window gets one">
            <p className="text-xs text-slate-400">
              {fifteen.decisions.recorded} windows on record: {fifteen.decisions.buy} buys, {fifteen.decisions.skip} skipped
              {REASON_LABELS.some(([k]) => fifteen.decisions!.by_reason[k]) &&
                ` (${REASON_LABELS.filter(([k]) => fifteen.decisions!.by_reason[k]).map(([k, label]) => `${label} ${fifteen.decisions!.by_reason[k]}`).join(", ")})`}
              .
            </p>
          </SubDetails>
        )}
        {pricedOffsets.length > 0 && (
          <SubDetails title="Entry timing — what entering at each minute has paid">
            <table aria-label="Entry timing by minute" className="w-full max-w-xl text-xs tabular-nums">
              <thead><tr className="text-left text-slate-500">
                <th className="pb-1 pr-3 font-medium">Minute</th>
                <th className="pb-1 pr-3 font-medium text-right">Windows priced</th>
                <th className="pb-1 pr-3 font-medium text-right">Entries</th>
                <th className="pb-1 pr-3 font-medium text-right">Per contract</th>
                <th className="pb-1 pr-3 font-medium text-right">Win rate</th>
                <th className="pb-1 font-medium text-right">Edge on offer</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-300">
                {pricedOffsets.map((o) => (
                  <tr key={o.offset_min} className={bestOffset && o.offset_min === bestOffset.offset_min ? "text-slate-100" : undefined}>
                    <td className="py-1 pr-3 text-slate-200">
                      {o.offset_min}
                      {bestOffset && o.offset_min === bestOffset.offset_min ? <span className="text-emerald-300"> · best so far</span> : null}
                    </td>
                    <td className="py-1 pr-3 text-right">{o.priced}</td>
                    <td className="py-1 pr-3 text-right">{o.n}</td>
                    <td className="py-1 pr-3 text-right">{o.net_per_contract == null ? "—" : cent1(o.net_per_contract)}</td>
                    <td className="py-1 pr-3 text-right">{o.win_rate == null ? "—" : `${Math.round(o.win_rate * 100)}%`}</td>
                    <td className="py-1 text-right">{o.mean_edge_net == null ? "—" : pts1(o.mean_edge_net)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-1 text-xs text-slate-400">
              Each row replays the gate at that minute of the window on settled windows — the same window can
              appear in several rows, so read it as "what this minute has paid", not as separate trades.
              Minutes 0 and 15 have almost no priced rows: the tape recorder starts and stops at the window's edges.
            </p>
            {bestOffset && (
              <p className="mt-1 text-xs text-slate-400">
                Best entry minute so far: minute {bestOffset.offset_min} of the window ({bestOffset.n} priced entries, {cent1(bestOffset.net_per_contract ?? 0)} a contract after fees).
              </p>
            )}
          </SubDetails>
        )}
        {fifteen?.by_session && (
          <SubDetails title="Trading hours vs closed hours">
            <table className="w-full max-w-md text-xs tabular-nums">
              <thead><tr className="text-left text-slate-500">
                <th className="pb-1 pr-3 font-medium"></th>
                <th className="pb-1 pr-3 font-medium text-right">Trades</th>
                <th className="pb-1 pr-3 font-medium text-right">Per contract</th>
                <th className="pb-1 text-right font-medium">Win rate</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-300">
                <tr>
                  <td className="py-1 pr-3 text-slate-200">When futures were trading</td>
                  <td className="py-1 text-right">{fifteen.by_session.open.n}</td>
                  <td className="py-1 text-right">{fifteen.by_session.open.net_per_contract == null ? "—" : cent1(fifteen.by_session.open.net_per_contract)}</td>
                  <td className="py-1 text-right">{fifteen.by_session.open.win_rate == null ? "—" : `${Math.round(fifteen.by_session.open.win_rate * 100)}%`}</td>
                </tr>
                <tr>
                  <td className="py-1 pr-3 text-slate-200">When futures were closed</td>
                  <td className="py-1 text-right">{fifteen.by_session.closed.n}</td>
                  <td className="py-1 text-right">{fifteen.by_session.closed.net_per_contract == null ? "—" : cent1(fifteen.by_session.closed.net_per_contract)}</td>
                  <td className="py-1 text-right">{fifteen.by_session.closed.win_rate == null ? "—" : `${Math.round(fifteen.by_session.closed.win_rate * 100)}%`}</td>
                </tr>
              </tbody>
            </table>
            <p className="mt-1 text-xs text-slate-400">A real edge should hold while futures trade; wins only in closed hours can come from stale prices.</p>
          </SubDetails>
        )}
      </section>
  );

  const tiles: TileSpec[] = [
    {
      id: "hourly-picks", name: "WTI hourly strike", stage: "Paper record",
      visual: (
        <div className="flex items-center gap-2">
          <span className="w-14 shrink-0 text-[11px] text-slate-400">Hit rate</span>
          <ShareBar share={strikeShare} tone={(strike?.net_per_contract ?? 0) >= 0 ? "bg-emerald-400/80" : "bg-rose-400/80"} />
          <span className="w-12 shrink-0 text-right text-xs tabular-nums text-slate-200">
            {strike?.settled ? `${Math.round(((strike.hits ?? 0) / strike.settled) * 100)}%` : "—"}
          </span>
        </div>
      ),
      stats: (
        <RecordLine
          text={strike?.settled == null ? null
            : `${strike.hits} of ${strike.settled} hit${strike.net_per_contract == null ? "" : ` · ${cents(strike.net_per_contract)}`}`}
          tone={toneOf(strike?.net_per_contract)}
        />
      ),
      children: (
        <section aria-label="WTI hourly best strike">
          <p className="text-sm text-slate-400">
            Before each hourly WTI settlement on Kalshi, record the strike the model beats by the most, but only when its calibrated chance clears the price you can actually pay by 15 or more points; snapshots land thirty and ten minutes out. The model's raw chances have run about 13 points hot, so they are corrected against its own settled history first. Recorded, never traded.
          </p>
          <p className="mt-2 text-sm text-slate-400">
            The live pick is on the <Link to="/oil" className="text-emerald-300 hover:text-emerald-200">Commodities page</Link>; this is how the picks have done.
          </p>
          {strike?.settled != null && strike.settled > 0 && strike.net_per_contract != null && (
            <p className="mt-1 text-sm text-slate-400">
              {strike.net_per_contract < 0
                ? "The graded picks are behind: on the picks so far, the model's stated chances run hotter than its hits — it claims more edge than it has."
                : "The graded picks are ahead so far."}
            </p>
          )}
          <StrikeRecordLine />
        </section>
      ),
    },
    {
      id: "sniper", name: "Crypto sniper", stage: "Retired", muted: true,
      visual: (
        <div className="flex items-center gap-2">
          <span className="w-14 shrink-0 text-[11px] text-slate-400">Hit rate</span>
          <ShareBar share={sniper?.overall?.hit_rate ?? null} tone="bg-slate-400/80" />
          <span className="w-12 shrink-0 text-right text-xs tabular-nums text-slate-200">
            {sniper?.overall ? `${Math.round(sniper.overall.hit_rate * 100)}%` : "—"}
          </span>
        </div>
      ),
      stats: (
        <RecordLine text={sniper?.overall ? `${sniper.overall.count.toLocaleString()} graded · ${Math.round(sniper.overall.hit_rate * 100)}% hit` : null} />
      ),
      children: (
        <section aria-label="Crypto sniper">
          <p className="text-sm text-slate-400">
            Next-hour BTC and ETH calls on the Kalshi demo account; the worker stopped June 2, 2026.
          </p>
          <h2 className="mt-4 text-lg font-semibold text-white">Crypto sniper, retired</h2>
          <SniperRecord />
        </section>
      ),
    },
    {
      // Paused 2026-11-09 and demoted out of the live grid: the tile is the final
      // record, and its one expansion is the post-mortem, not a desk.
      id: "gap-tracker", name: "Kalshi gap tracker", stage: gapPaused ? "Paused" : "Paper record",
      chipLabel: gapPaused ? "Paused · Nov 9, 2026" : undefined, muted: gapPaused,
      visual: (
        <div className="space-y-3">
          {([["Oil", gapOil], ["Crypto", gapCrypto]] as const).map(([label, led]) => (
            <div key={label} className="flex items-center gap-2">
              <span className="w-14 shrink-0 text-[11px] text-slate-400">{label}</span>
              <SignedBar value={led?.realized ?? null} maxAbs={gapMaxAbs} />
              <span className={`w-24 shrink-0 text-right text-xs tabular-nums ${toneOf(led?.realized) ?? "text-slate-400"}`}>
                {led ? usd(led.realized) : "—"}
              </span>
            </div>
          ))}
        </div>
      ),
      stats: (
        <div>
          <p className="text-sm tabular-nums text-slate-300">
            <span className={`text-xl font-semibold ${toneOf(gapTotalRealized) ?? "text-slate-200"}`}>
              {gapTotalRealized == null ? "—" : usd(gapTotalRealized)}
            </span>
            {" realized · the final record"}
          </p>
          <p className="mt-1 text-xs tabular-nums text-slate-400">
            {gapClosedTotal == null
              ? "Record unavailable"
              : `${gapClosedTotal} closed${gaps?.ledger ? ` · pot ${usdPlain(gaps.ledger.bankroll)} of $10,000` : ""}${gapOpen.length > 0 ? ` · ${gapOpen.length} open, resolving` : ""}`}
          </p>
          {gaps?.as_of && <p className="mt-0.5 text-xs text-slate-500">As of {etShort(gaps.as_of)} ET</p>}
        </div>
      ),
      children: (
        <section aria-label="Kalshi gap tracker — the record">
          <p className="text-sm text-slate-400">
            Paused on Kevin's call, Nov 9, 2026. It takes no new trades;{" "}
            {gapOpen.length > 0
              ? <>the {gapOpen.length} position{gapOpen.length === 1 ? "" : "s"} still open run{gapOpen.length === 1 ? "s" : ""} to the old exits, and then the book is final.</>
              : "every position has resolved, and the book is final."}
          </p>
          {gaps?.grade && (gaps.grade.oil?.brier_delta != null || gaps.grade.crypto?.brier_delta != null) && (
            <p className="mt-2 text-sm text-slate-400">
              Why it was paused: on the paired forecasts, each desk's fair values graded worse than Kalshi's
              own price — Brier worse by {gapDelta(gaps.grade.oil?.brier_delta)} on oil and {gapDelta(gaps.grade.crypto?.brier_delta)} on
              crypto (model minus market; positive is worse). A gap measured against a price that forecasts
              better than the model is mostly the model's own error, and the record below is what that cost.
            </p>
          )}
          {cryptoMoved && gapCrypto && (
            <p className="mt-2 text-sm text-slate-400">
              Crypto's exits churned: {cryptoMoved.n} of its {gapCrypto.closed} trade{gapCrypto.closed === 1 ? "" : "s"} ended because the model
              moved, not because the gap closed ({usd(cryptoMoved.pnl)}) — it kept repricing its own fair value
              and paying to leave.
            </p>
          )}
          {oilGapClosed && (
            <p className="mt-2 text-sm text-slate-400">
              Oil's gap-closed exits were the one working piece: {oilGapClosed.n} trade{oilGapClosed.n === 1 ? "" : "s"}, {usd(oilGapClosed.pnl)}
              {oilSettled ? <>. Against them, {oilSettled.n} position{oilSettled.n === 1 ? "" : "s"} held to settlement cost {usd(oilSettled.pnl)} — more than the working piece made</> : ""}.
            </p>
          )}
          <p className="mt-2 text-sm text-slate-400">
            The WTI hourly lane never fired: by the pause it had read 2,013 snapshots of the hourly series and
            flagged none — the entry gate demanded 2+ hours to settlement, which an hourly contract's tradable
            life never offers.
          </p>
          <p className="mt-2 text-sm text-slate-400">
            What it was: it bought Brent and WTI, Bitcoin and Ethereum hourly and daily contracts when the
            model's chance beat the price it could actually pay by 8+ points, with the fee outside the entry
            test — fees came out of the trade's P&L, not the test — only with 2+ hours to settlement and a book
            deep enough to exit in full, one trade per event. It exited when the gap narrowed to 2 points, the
            model moved more than 5 points from entry, or under an hour was left.
          </p>
          <div className="mt-3 space-y-1">
            {([["Oil", gapRecord("oil")], ["Crypto", gapRecord("crypto")]] as const).map(([label, line]) => (
              <div key={label} className="flex items-baseline gap-2">
                <span className="w-14 shrink-0 text-sm text-slate-400">{label}</span>
                <RecordLine text={line.record} tone={line.tone} />
              </div>
            ))}
          </div>
          {(gapOilExits.length > 0 || gapCryptoExits.length > 0) && (
            <div className="mt-4">
              <h3 className="mb-1 text-xs font-medium text-slate-300">How the trades ended</h3>
              <div className="-mx-4 overflow-x-auto px-4">
                <table className="w-full min-w-[26rem] text-left text-xs tabular-nums">
                  <thead className="text-slate-500">
                    <tr>
                      <th scope="col" className="py-1 pr-3 font-medium">Desk</th>
                      <th scope="col" className="py-1 pr-3 font-medium">Exit</th>
                      <th scope="col" className="py-1 pr-3 text-right font-medium">Trades</th>
                      <th scope="col" className="py-1 text-right font-medium">P&amp;L</th>
                    </tr>
                  </thead>
                  <tbody>
                    {([["Oil", gapOilExits], ["Crypto", gapCryptoExits]] as const).flatMap(([label, rows]) =>
                      rows.map((r) => (
                        <tr key={`${label}-${r.key}`} className="border-t border-slate-800/80 text-slate-300">
                          <td className="py-1.5 pr-3">{label}</td>
                          <td className="py-1.5 pr-3">{r.label}</td>
                          <td className="py-1.5 pr-3 text-right">{r.n}</td>
                          <td className={`py-1.5 text-right ${toneOf(r.pnl) ?? ""}`}>{usd(r.pnl)}</td>
                        </tr>
                      )))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          {gapOpen.length > 0 && (
            <div className="mt-4">
              <h3 className="mb-1 text-xs font-medium text-slate-300">Still open — resolving under the old exits</h3>
              <GapPositionsTable rows={gapOpen} open />
            </div>
          )}
          {(gaps?.closed_positions ?? []).length > 0 && (
            <div className="mt-4">
              <h3 className="mb-1 text-xs font-medium text-slate-300">Closed trades</h3>
              <GapPositionsTable rows={gaps?.closed_positions ?? []} />
            </div>
          )}
        </section>
      ),
    },
  ];

  const RETIRED = new Set(["hourly-picks", "sniper", "gap-tracker"]);
  return (
    <div className={embedded ? "" : "mx-auto max-w-7xl px-4 py-3 sm:py-5 md:px-6"}>
      {!embedded && <h1 className="text-xl font-bold sm:text-2xl tracking-tight text-white">Strategies</h1>}
      <section aria-label="Live" className="mt-3">
        <div className="grid gap-2 sm:grid-cols-2 sm:gap-3">
          <PilotCard />
          <ScheduleBoardCard />
        </div>
      </section>

      <Scoreboard board={fifteen?.board} others={served?.trials ?? []} extra={extraTests(board)} loading={!fifteenDone} />

      <div className="mt-2 grid min-w-0 grid-cols-2 gap-2 sm:mt-3 sm:grid-cols-3 sm:gap-3 [&>*:first-child]:col-span-2 sm:[&>*:first-child]:col-span-1">
        <DashCard title="How the 15-minute rule trades" sub="Rule, trade record, timing, every market"
                  detail={fifteenDetail} />
        <ResearchCard />
        <MetalsRisingCard m={board?.metals_rising} />
        <NewMarketsCard m={board?.new_markets} />
        <DashCard title="What we learned" meta={`${LEARNED.length}`} sub={`${LEARNED[0].date} · ${LEARNED[0].text}`}
                  detail={
                    <ul className="space-y-2">
                      {LEARNED.map((f) => (
                        <li key={`${f.date}-${f.text.slice(0, 20)}`} className="flex gap-3 text-sm">
                          <span className="shrink-0 tabular-nums text-slate-500">{f.date}</span>
                          <span className="text-slate-300">{f.text}</span>
                        </li>
                      ))}
                    </ul>
                  } />
        <DashCard title="Retired & paused" meta={`${RETIRED.size}`}
                  sub={tiles.filter((t) => RETIRED.has(t.id)).map((t) => t.name).join(" · ")}
                  detail={
                    <ul aria-label="Retired strategies" className="grid items-start gap-3 sm:grid-cols-2">
                      {tiles.filter((t) => RETIRED.has(t.id)).map((spec) => <Tile key={spec.id} spec={spec} />)}
                    </ul>
                  } />
      </div>
    </div>
  );
}
