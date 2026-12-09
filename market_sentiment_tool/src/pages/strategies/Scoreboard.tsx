import { useEffect, useState } from "react";
import { Bar, BarChart, Cell, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { FullView } from "@/components/Panel";
import { Fig, PEEK } from "@/pages/portfolio/shared";

export const signed = (v: number, digits = 1) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(digits)}`;
export const usdPlain = (v: number) => `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
export const toneOf = (v: number | null | undefined) => (v == null ? undefined : v >= 0 ? "text-emerald-300" : "text-rose-300");

interface BoardAccount { start: number; balance: number; drawdown: number; bust: boolean;
                         curve: number[]; trades_taken: number }
export interface BoardModel { version: string; label: string; series: string; trades: number;
                              net_cents: number | null; low95: number | null; paired_low95: number | null;
                              fill_short: number; too_few: boolean; weight?: number;
                              /** Anytime-valid band (cents), family-widened, with the shrunk edge and P(edge>0) the
                               * board ranks by. null = under five days of trades; absent on old payloads. */
                              edge?: { band_lo: number; band_hi: number; verdict: string; family: number;
                                       shrunk_cents?: number; p_edge?: number } | null;
                              band_rule?: boolean;
                              /** The main rule only: its lasting band verdict on this market (a test's is in board.verdicts). */
                              verdict?: string;
                              progress: { n: number; needed: number;
                                          legs: { n: boolean; low95: boolean; paired: boolean } };
                              account: BoardAccount;
                              /** Winning trades; absent on old payloads. */
                              wins?: number;
                              /** [ET day, trades, cents a contract summed] per day; absent on old payloads. */
                              daily?: [string, number, number][] }
interface BoardAccuracy { minute: number; windows: number; model_brier: number; market_brier: number;
                          diff_lo: number; diff_hi: number; skill_pct: number | null; read: string;
                          /** [ET day, windows, Kalshi Brier minus model Brier]: above 0 = the model was
                           * more accurate that day. Absent on old payloads. */
                          daily?: [string, number, number][] }
interface BoardCard { series: string; commodity: string; models: BoardModel[]; pooled?: boolean;
                      /** Model vs Kalshi on every settled window (not just trades); absent on old payloads. */
                      accuracy?: BoardAccuracy | null }
/** verdicts: the scorer's lasting verdict per test ("eligible" or "killed"); absent = still testing. */
export interface Board { commodities: BoardCard[]; account_start: number; verdicts?: Record<string, "eligible" | "killed"> }
export interface ServedTrial { id: string; name: string; tests: string; n: number | null; needed: number; unit: string;
                               score: number | null; score_label: string | null;
                               status: "recording" | "eligible" | "killed" | "no_read"; note: string | null }

/** Plain name and what each 15-minute rule changes. A version missing here shows its code. */
const RULES: Record<string, [name: string, what: string]> = {
  live: ["Main rule", "Five minutes in, buy the side the model beats by 10+ points after the fee; hold to the close"],
  "v2-blend-shadow": ["Blend with Kalshi's price", "Mixes the model with Kalshi's price by how well the model has done"],
  "v3-volregime-shadow": ["Blend by volatility", "The blend, weighted separately for calm and jumpy markets"],
  "v4-edge20-shadow": ["20¢ edge or more", "The main rule with a 20¢ edge bar instead of 10¢"],
  "v4-no-gold-shadow": ["No gold", "The main rule with gold left out"],
  "v4-late-window-shadow": ["Late entry", "Entering at minutes 11–13 instead of minute 5"],
  "v4-per-commodity-shadow": ["Best minute per market", "Each market at its own best minute and bar"],
  "v4-side50-shadow": ["Model favors the side", "Oil buys only on sides the model gives 50%+"],
  "v7-side50-late-shadow": ["Model favors the side, 1 min late", "The same oil rule, bought a minute late at the real ask"],
  "v8-silver-late-shadow": ["Silver, late entry", "Silver only, entering at minutes 11–13; scored fresh from Dec 9"],
  "v9-favourites-shadow": ["Oil favourites only", "WTI and Brent, buying only a side that costs 50¢ or more; scored fresh from Dec 10"],
  "v4-spread3-shadow": ["Wide quotes only", "Oil buys only when the quote is 3¢+ wide"],
  "oil-trend-agree-v1": ["Agrees with last move", "Oil trades only when they agree with the last 15-minute move"],
  "oil-big-gap-v1": ["15-point gap or more", "Oil buys only when the model's gap is 15+ points"],
  "v5-binance-gold-shadow": ["Gold on Binance prices", "Gold read off the Binance tape"],
  "v6-gas-basis-shadow": ["Gas, price gap included", "Gas with the Hyperliquid–Pyth gap priced in"],
  "v6-gas-move-gate-shadow": ["Gas, skips flat windows", "Gas skips near-flat windows"],
};
const ruleName = (m: BoardModel) => RULES[m.version]?.[0] ?? (m.label || m.version);
const marketName = (c: string) => (c.startsWith("Oil (") ? "Oil" : c);

type Status = "Testing" | "Propose" | "Dropped";
const STATUS_TONE: Record<Status, string> = {
  Testing: "border-sky-500/50 text-sky-300", Propose: "border-emerald-500/50 text-emerald-300",
  Dropped: "border-slate-700 text-slate-400",
};
const STATUS_WHY: Record<Status, string> = {
  Testing: "Its band still crosses +2¢, so it keeps recording.",
  Propose: "Its whole band cleared +2¢. It waits for Kevin's decision; nothing switches on by itself.",
  Dropped: "Judged not worth trading. The record stays here.",
};
/** The main rule is already running, so its verdict reads differently from a test's. */
const MAIN_WHY: Record<Status, string> = {
  Testing: STATUS_WHY.Testing,
  Propose: "Its whole band cleared +2¢ in this market. Nothing changes by itself.",
  Dropped: "Its whole band fell under +2¢ in this market. Nothing stops by itself; Kevin decides.",
};
const whyOf = (r: Row) =>
  r.status === "Testing" && r.tooNew ? "Too new for a band (under 10 trades or 5 days), so it keeps recording."
    : (r.lead.version === "live" ? MAIN_WHY : STATUS_WHY)[r.status];
const StatusChip = ({ status }: { status: Status }) => (
  <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${STATUS_TONE[status]}`}>{status}</span>
);

/** One status per rule, from the lasting verdict only: never from today's band or one market's numbers. */
function statusOf(m: BoardModel, verdicts: Board["verdicts"]): Status {
  const v = m.version === "live" ? m.verdict : verdicts?.[m.version];
  return v === "eligible" || v === "promote" ? "Propose" : v === "killed" || v === "drop" ? "Dropped" : "Testing";
}

interface Row { id: string; name: string; where: string; what: string; status: Status;
                /** The market the row's figures come from. */
                lead: BoardModel;
                /** Under ten trades or five days: no band or chance to read yet. */
                tooNew: boolean;
                /** Oil's main rule only: the same rule scored at the price Kalshi showed at order time. */
                real?: ServedTrial;
                models: { commodity: string; m: BoardModel; acc?: BoardAccuracy | null }[];
                /** A main-rule row only: every rule scored on that market, this one included, ranked. */
                market?: Row[] }

const STATUS_RANK: Record<Status, number> = { Propose: 0, Testing: 1, Dropped: 2 };
const chance = (m: BoardModel) => m.edge?.p_edge ?? -1;
const rowOrder = (a: Row, b: Row) =>
  STATUS_RANK[a.status] - STATUS_RANK[b.status] || chance(b.lead) - chance(a.lead) || b.lead.trades - a.lead.trades;

/** The board folded to the main rule's row per market and one row per test. WTI and Brent are one
 * market, oil, wherever the pooled card has the rule. A test's figures are its best market's. */
export function scoreRows(board: Board | null | undefined, others: ServedTrial[] = []): { main: Row[]; tests: Row[] } {
  const by = new Map<string, Row["models"]>();
  for (const c of board?.commodities ?? []) {
    for (const m of c.models) by.set(m.version, [...(by.get(m.version) ?? []), { commodity: marketName(c.commodity), m, acc: c.accuracy }]);
  }
  const row = (id: string, name: string, where: string, lead: BoardModel, models: Row["models"]): Row => ({
    id, name, where, what: RULES[lead.version]?.[1] ?? "A 15-minute paper test", lead, models,
    status: statusOf(lead, board?.verdicts), tooNew: lead.too_few || lead.edge === null,
  });
  const main: Row[] = [], tests: Row[] = [];
  // Each market's own view (Kevin, 2026-12-08): every rule's figures on that market alone. A test's
  // status is its lasting verdict, read across all its markets, so a dropped one says so.
  const marketRows = (card: BoardCard) => card.models.map((m) => {
    const r = row(`${card.series}-${m.version}`, m.version === "live" ? "Main rule" : ruleName(m), "", m,
                  [{ commodity: marketName(card.commodity), m, acc: card.accuracy }]);
    if (r.status === "Dropped" && (by.get(m.version)?.length ?? 0) > 1) r.where = "dropped on all markets";
    return r;
  }).sort((a, b) => chance(b.lead) - chance(a.lead) || b.lead.trades - a.lead.trades);  // by chance alone: a dropped rule can lead
  const cardOf = (m: BoardModel) => board?.commodities.find((c) => c.models.includes(m));
  for (const [version, all] of by) {
    const pooled = all.some((x) => x.m.series === "OIL");
    const markets = all.filter((x) => !(pooled && (x.m.series === "KXWTI15M" || x.m.series === "KXBRENT15M")));
    if (version === "live") {
      for (const x of markets) {
        const r = row(`live-${x.m.series}`, x.commodity, "", x.m,
                      x.m.series === "OIL" ? all.filter((y) => /^(OIL|KXWTI15M|KXBRENT15M)$/.test(y.m.series)) : [x]);
        const card = cardOf(x.m);
        if (card) r.market = marketRows(card);
        main.push(r);
      }
      continue;
    }
    const best = [...markets].sort((a, b) => chance(b.m) - chance(a.m) || b.m.trades - a.m.trades)[0];
    tests.push(row(version, ruleName(best.m), `${best.commodity}${markets.length > 1 ? `, best of ${markets.length}` : ""}`, best.m, all));
  }
  const real = others.find((t) => t.id === "oil-real-ask" && t.score != null);
  const oil = main.find((r) => r.id === "live-OIL");
  if (real && oil) {
    oil.real = real;
    // Under 30 trades the average is mostly luck: it stays behind the click.
    if ((real.n ?? 0) >= 30) oil.where = `real price ${signed(real.score!)}¢, ${real.n} trades`;
  }
  return { main: main.sort(rowOrder), tests: tests.sort(rowOrder) };
}

// ------------------------------------------------------------ the band, drawn

const LO = -30, HI = 55, BAR = 2;
const at = (v: number) => `${((Math.min(HI, Math.max(LO, v)) - LO) / (HI - LO)) * 100}%`;

/** One rule's band on the board's shared scale: line = band, dot = average so far, dashes = the +2¢ bar.
 * A band past either end of the scale runs to the edge; its numbers are in the row's record. */
function Band({ m }: { m: BoardModel }) {
  const e = m.edge;
  const tone = !e ? "" : e.band_lo > BAR ? "bg-emerald-400/80" : e.band_hi < BAR ? "bg-rose-400/80" : "bg-slate-500";
  return (
    <span className="relative block h-4" title={e ? `Band ${signed(e.band_lo)}¢ to ${signed(e.band_hi)}¢` : "No band yet"} aria-hidden="true">
      <span className="absolute inset-y-0 border-l border-dashed border-emerald-500/60" style={{ left: at(BAR) }} />
      {e && <span className={`absolute top-1/2 h-[3px] -translate-y-1/2 rounded ${tone}`}
                  style={{ left: at(e.band_lo), right: `calc(100% - ${at(e.band_hi)})` }} />}
      {m.net_cents != null && (
        <span className="absolute top-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-white" style={{ left: at(m.net_cents) }} />
      )}
    </span>
  );
}

const COLS = "grid grid-cols-[minmax(0,1fr)_3rem_2.75rem_4rem] items-center gap-x-1.5 sm:grid-cols-[minmax(0,15rem)_3.5rem_4.5rem_minmax(0,1fr)_4rem_5rem] sm:gap-x-4";

function ScoreRow({ r }: { r: Row }) {
  const [open, setOpen] = useState(false);
  const { lead: m } = r;
  const net = m.net_cents == null ? "—" : `${signed(m.net_cents)}¢`;
  const pct = m.edge?.p_edge == null ? "—" : `${Math.round(m.edge.p_edge * 100)}%`;
  const band = m.edge ? `${signed(m.edge.band_lo)}¢ to ${signed(m.edge.band_hi)}¢` : "—";
  const full = m.version === "live" && r.name !== "Main rule" ? `Main rule · ${r.name}` : r.name;
  return (
    <li>
      <button type="button" onClick={() => setOpen(true)} aria-haspopup="dialog"
              aria-label={`${full}${r.where ? `, ${r.where}` : ""}: ${m.trades} trades, average ${net}, band ${band}, chance ${pct}, ${r.status}`}
              className={`${COLS} w-full px-3 py-1 text-left text-xs tabular-nums text-slate-300 hover:bg-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 sm:px-4`}>
        <span className="sm:truncate">
          <span className="text-sm font-medium text-white">{r.name}</span>
          {r.where && <span className="block text-[11px] text-slate-400 sm:inline sm:text-xs"><span className="hidden sm:inline"> · </span>{r.where}</span>}
        </span>
        <span className="hidden text-right sm:block">{m.trades}</span>
        <span className={`text-right ${toneOf(m.net_cents) ?? "text-slate-400"}`}>{net}</span>
        <span className="order-last col-span-full sm:order-none sm:col-span-1"><Band m={m} /></span>
        <span className="text-right">{pct}</span>
        <span className="text-right"><StatusChip status={r.status} /></span>
      </button>
      {open && (
        <FullView title={full} onClose={() => setOpen(false)}>
          <p className="text-sm text-slate-300">{r.what}.</p>
          <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-slate-400"><StatusChip status={r.status} /> {whyOf(r)}</p>
          {r.market && <MarketRules commodity={r.name} rows={r.market} acc={r.models[0]?.acc} />}
          {m.version !== "live" && r.models.length > 1 && (
            <p className="mt-2 text-xs text-slate-500">The row shows {r.where}. The verdict reads all its markets together.</p>
          )}
          {r.real && (
            <p className="mt-2 text-sm text-slate-300">
              The averages below use the price saved with the forecast, which is often out of date. At the price Kalshi showed when
              the order would have gone out, {r.real.n} trades were still worth buying and made {signed(r.real.score!)}¢ a contract.
              <span className="block text-slate-400">{r.real.note}</span>
            </p>
          )}
          <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {r.models.map(({ commodity, m: x, acc }) => (
              <section key={x.series} aria-label={`${commodity} record`} className="rounded-md border border-slate-800 px-3 py-2">
                <h4 className="text-sm font-semibold text-slate-100">{commodity}</h4>
                <BoardModelRow m={x} spark={false} />
                <RuleRecord m={x} />
                {acc?.daily && <ModelVsKalshi acc={acc} />}
              </section>
            ))}
          </div>
        </FullView>
      )}
    </li>
  );
}

/** Every rule on one market, on the board's scale: tests too new to read fold into one line. */
function MarketRules({ commodity, rows, acc }: { commodity: string; rows: Row[]; acc?: BoardAccuracy | null }) {
  const shown = rows.filter((r) => !r.tooNew || r.lead.version === "live");
  const fresh = rows.filter((r) => !shown.includes(r));
  return (
    <section aria-label={`Every rule on ${commodity}`} className="mt-3 overflow-hidden rounded-lg border border-slate-800">
      <h3 className="px-3 pt-2 text-sm font-semibold text-white sm:px-4">Every rule on {commodity}
        {acc && <span className="ml-2 text-xs font-normal text-slate-400">model vs Kalshi, {acc.windows.toLocaleString()} windows: {acc.read}</span>}
      </h3>
      <ColumnHeads />
      <ul aria-label={`Rules on ${commodity}`} className="divide-y divide-slate-800/70">{shown.map((r) => <ScoreRow key={r.id} r={r} />)}</ul>
      {fresh.length > 0 && (
        <p className="border-t border-slate-800 px-3 py-1.5 text-xs text-slate-500 sm:px-4">
          {fresh.length} too new to judge: {fresh.map((r) => r.name).join(", ")}
        </p>
      )}
    </section>
  );
}

function Rows({ title, rows }: { title: string; rows: Row[] }) {
  if (!rows.length) return null;
  return (
    <>
      <h3 className="border-t border-slate-800 bg-slate-900 px-3 py-1 text-xs font-medium text-slate-400 sm:px-4">{title}</h3>
      <ul aria-label={title} className="divide-y divide-slate-800/70">{rows.map((r) => <ScoreRow key={r.id} r={r} />)}</ul>
    </>
  );
}

const ColumnHeads = () => (
  <div className={`${COLS} px-3 py-1.5 text-[11px] text-slate-500 sm:px-4`} aria-hidden="true">
    <span>Rule</span>
    <span className="hidden text-right sm:block">Trades</span>
    <span className="text-right">Average</span>
    <span className="relative hidden h-4 sm:block">
      <span className="absolute left-0">{signed(LO, 0)}¢</span>
      <span className="absolute -translate-x-1/2 text-emerald-400/80" style={{ left: at(BAR) }}>{signed(BAR, 0)}¢</span>
      <span className="absolute right-0">{signed(HI, 0)}¢</span>
    </span>
    <span className="text-right" title="Chance the paper edge is above zero, each average pulled toward the others by how noisy it is">Chance</span>
    <span className="text-right">Status</span>
  </div>
);

/** A test outside the 15-minute family: its own measure, the same three statuses. */
function OtherTest({ t }: { t: ServedTrial }) {
  const status: Status = t.status === "eligible" ? "Propose" : t.status === "killed" ? "Dropped" : "Testing";
  const score = t.score == null ? null : `${t.score_label === "pass rate" ? `${Math.round(t.score * 100)}%` : t.score.toFixed(2)} ${t.score_label ?? ""}`.trim();
  const note = t.status === "no_read" ? "recording, no public read yet" : t.note;
  return (
    <li className="px-3 py-2 sm:px-4">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums text-slate-400">
        <span className="text-sm font-medium text-white">{t.name}</span>
        <StatusChip status={status} />
        <span>{t.n ?? "—"} / {t.needed} {t.unit}</span>
        {score && <span className="text-slate-300">{score}</span>}
        {note && <span className="text-slate-500">{note}</span>}
      </p>
      <p className="mt-0.5 text-xs text-slate-500">{t.tests}</p>
    </li>
  );
}

/** True under Tailwind's `sm` (640px): phones get the compact page. */
function usePhone(): boolean {
  const q = typeof window !== "undefined" && window.matchMedia ? window.matchMedia("(max-width: 639px)") : null;
  const [phone, setPhone] = useState(!!q?.matches);
  useEffect(() => {
    if (!q) return;
    const on = () => setPhone(q.matches);
    q.addEventListener("change", on);
    return () => q.removeEventListener("change", on);
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  return phone;
}

/** Every 15-minute rule in one table on one scale: the main rule by market, then the best-ranked tests.
 * The rest (too new, dropped, tests outside the family) are one line and one click away. */
export function Scoreboard({ board, others, loading = false }: { board: Board | null | undefined; others: ServedTrial[]; loading?: boolean }) {
  const [all, setAll] = useState(false);
  const peek = usePhone() ? 3 : PEEK;
  const { main, tests } = scoreRows(board, others);
  const running = tests.filter((r) => r.status !== "Dropped" && (!r.tooNew || r.status === "Propose"));
  const fresh = tests.filter((r) => r.status === "Testing" && r.tooNew);
  const dropped = tests.filter((r) => r.status === "Dropped");
  const more = running.length - peek;
  return (
    <section aria-label="15-minute scoreboard" className="mt-3 overflow-hidden rounded-lg border border-slate-800 bg-slate-900/60">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-3 pt-2 sm:px-4">
        <h2 className="text-sm font-semibold text-white">15-minute rules <span className="font-normal text-slate-400">· paper, ¢ a contract after fees</span></h2>
        <p className="flex items-center gap-x-3 text-[11px] text-slate-400">
          <span className="inline-flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-white" aria-hidden="true" /> average</span>
          <span className="inline-flex items-center gap-1"><span className="h-[3px] w-4 rounded bg-slate-500" aria-hidden="true" /> likely range</span>
          <span className="inline-flex items-center gap-1"
                title="Read at the end of each day. The whole band above +2¢: proposed to Kevin. The whole band under it: dropped. Otherwise it keeps testing.">
            <span className="h-3 border-l border-dashed border-emerald-500/80" aria-hidden="true" /> must clear +2¢
          </span>
        </p>
      </div>
      {main.length + tests.length === 0 ? <p className="px-3 py-3 text-sm text-slate-500 sm:px-4">{loading ? "Loading the scoreboard…" : "Scoreboard unavailable."}</p> : (
        <>
          <ColumnHeads />
          <Rows title="Main rule, by market" rows={main} />
          <Rows title="Variations on trial" rows={running.slice(0, peek)} />
        </>
      )}
      <button type="button" onClick={() => setAll(true)} aria-haspopup="dialog"
              className="flex w-full items-baseline justify-between gap-3 border-t border-slate-800 px-3 py-1.5 text-left text-xs text-slate-400 hover:bg-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 sm:px-4">
        <span className="min-w-0 truncate">
          {[more > 0 && `${more} more on trial`, fresh.length > 0 && `${fresh.length} too new to judge`,
            dropped.length > 0 && `${dropped.length} dropped`, others.length > 0 && `${others.length} other tests`].filter(Boolean).join(" · ")}
        </span>
        <span className="shrink-0 text-emerald-300">Show all</span>
      </button>
      {all && (
        <FullView title="Every rule and test" onClose={() => setAll(false)}>
          <div className="overflow-hidden rounded-lg border border-slate-800">
            <ColumnHeads />
            <Rows title="Main rule, by market" rows={main} />
            <Rows title="On trial" rows={running} />
            <Rows title="Too new to judge (under 10 trades or 5 days)" rows={fresh} />
            <Rows title="Dropped" rows={dropped} />
            {others.length > 0 && (
              <>
                <h3 className="border-t border-slate-800 bg-slate-900 px-3 py-1 text-xs font-medium text-slate-400 sm:px-4">Other tests</h3>
                <ul aria-label="Other tests" className="divide-y divide-slate-800/70">{others.map((t) => <OtherTest key={t.id} t={t} />)}</ul>
              </>
            )}
          </div>
        </FullView>
      )}
    </section>
  );
}

// ------------------------------------------------------------ the full records

const TIP = { background: "#0f172a", border: "1px solid #334155" };

/** Is the model beating Kalshi lately: each day, how much more accurate the model's chance was than
 * Kalshi's own price on every settled window (not just trades). Above 0, the model was better. */
export function ModelVsKalshi({ acc }: { acc: BoardAccuracy }) {
  const days = (acc.daily ?? []).map(([day, n, d]) => ({ day, n, d: d * 1000 }));
  if (!days.length) return null;
  const ahead = days.filter((x) => x.d > 0).length;
  const last3 = days.slice(-3);
  const recent = last3.reduce((a, x) => a + x.d * x.n, 0) / Math.max(1, last3.reduce((a, x) => a + x.n, 0));
  return (
    <div className="mt-3 border-t border-slate-800/70 pt-2">
      <p className="flex flex-wrap items-baseline gap-x-3 text-xs tabular-nums text-slate-400">
        <span className="text-sm font-medium text-slate-100">Model vs Kalshi's price</span>
        <span>model better on {ahead} of {days.length} days</span>
        <span>last 3 days <span className={toneOf(recent > 0 ? 1 : -1)}>{recent > 0 ? "model better" : "Kalshi better"}</span></span>
      </p>
      <div className="mt-1 h-24" role="img" aria-label={`Model vs Kalshi by day: model better on ${ahead} of ${days.length} days`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={days} margin={{ top: 4, right: 6, bottom: 0, left: 0 }}>
            <XAxis dataKey="day" tickFormatter={(d: string) => d.slice(5)} stroke="#64748b" fontSize={11} minTickGap={24} />
            <YAxis stroke="#64748b" fontSize={11} width={44} tickFormatter={(v: number) => v.toFixed(0)} />
            <Tooltip contentStyle={TIP} cursor={{ fill: "#1e293b" }}
                     formatter={(v: number, _n: string, p: { payload?: { n: number } }) =>
                       [`${v > 0 ? "model" : "Kalshi"} better by ${Math.abs(v).toFixed(1)} over ${p.payload?.n ?? "—"} windows`, "Day"]} />
            <ReferenceLine y={0} stroke="#475569" />
            <Bar dataKey="d" isAnimationActive={false}>
              {days.map((x) => <Cell key={x.day} fill={x.d >= 0 ? "#34d399" : "#fb7185"} fillOpacity={0.85} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="text-[11px] text-slate-500">Every settled window at minute {acc.minute}, accuracy gap ×1000 (Brier). Above 0: the model beat Kalshi's price that day</p>
    </div>
  );
}

/** The open view's full record: the simulated account trade by trade with its axes, the
 * figures behind it, and each day's result. Paper, ¢ and $ as the board scores them. */
export function RuleRecord({ m }: { m: BoardModel }) {
  const a = m.account;
  const curve = a.curve.map((v, i) => ({ i, v }));
  const peak = a.curve.length ? Math.max(...a.curve) : a.start;
  const days = (m.daily ?? []).map(([day, n, c]) => ({ day, n, c }));
  const best = days.length ? Math.max(...days.map((d) => d.c)) : null;
  const worst = days.length ? Math.min(...days.map((d) => d.c)) : null;
  const ret = ((a.balance - a.start) / a.start) * 100;
  return (
    <div className="mt-2">
      {curve.length > 1 && (
        <div className="h-44" role="img" aria-label={`Simulated account, ${a.trades_taken} trades, ${usdPlain(a.start)} to ${usdPlain(a.balance)}`}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={curve} margin={{ top: 6, right: 6, bottom: 0, left: 0 }}>
              <XAxis dataKey="i" stroke="#64748b" fontSize={11} minTickGap={40} />
              <YAxis tickFormatter={(v: number) => `$${v.toFixed(0)}`} stroke="#64748b" fontSize={11} width={44} domain={["auto", "auto"]} />
              <Tooltip contentStyle={TIP} labelFormatter={(i: number) => `Trade ${i}`} formatter={(v: number) => [usdPlain(v), "Balance"]} />
              <ReferenceLine y={a.start} stroke="#94a3b8" strokeDasharray="3 3" />
              <Line type="monotone" dataKey="v" dot={false} strokeWidth={1.75} isAnimationActive={false}
                    stroke={a.balance >= a.start ? "#34d399" : "#fb7185"} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
      {curve.length > 1 && <p className="text-[11px] text-slate-500">Balance by trade: {usdPlain(a.start)} start (dashed), 10% of the balance a trade</p>}
      <dl className="mt-2 grid grid-cols-3 gap-x-3 gap-y-1.5">
        <Fig label="Win rate" value={m.wins == null || !m.trades ? "—" : `${Math.round((m.wins / m.trades) * 100)}%`}
             hint={m.wins == null ? undefined : `${m.wins} of ${m.trades} trades won`} />
        <Fig label="Return" value={`${signed(ret, 0)}%`} className={toneOf(ret)} />
        <Fig label="Peak" value={usdPlain(peak)} />
        <Fig label="Max drawdown" value={usdPlain(a.drawdown)} className="text-rose-300" />
        <Fig label="Best day" value={best == null ? "—" : `${signed(best, 0)}¢`} className={toneOf(best)} hint="¢ a contract, summed over the day" />
        <Fig label="Worst day" value={worst == null ? "—" : `${signed(worst, 0)}¢`} className={toneOf(worst)} hint="¢ a contract, summed over the day" />
      </dl>
      {days.length > 0 && (
        <>
          <div className="mt-2 h-24" role="img" aria-label={`Result by day, ${days.length} days`}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={days} margin={{ top: 4, right: 6, bottom: 0, left: 0 }}>
                <XAxis dataKey="day" tickFormatter={(d: string) => d.slice(5)} stroke="#64748b" fontSize={11} minTickGap={24} />
                <YAxis tickFormatter={(v: number) => `${v.toFixed(0)}¢`} stroke="#64748b" fontSize={11} width={44} />
                <Tooltip contentStyle={TIP} cursor={{ fill: "#1e293b" }}
                         formatter={(v: number, _n: string, p: { payload?: { n: number } }) => [`${signed(v, 0)}¢ over ${p.payload?.n ?? "—"} trades`, "Day"]} />
                <ReferenceLine y={0} stroke="#475569" />
                <Bar dataKey="c" isAnimationActive={false}>
                  {days.map((d) => <Cell key={d.day} fill={d.c >= 0 ? "#34d399" : "#fb7185"} fillOpacity={0.85} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <p className="text-[11px] text-slate-500">Each day's result, ¢ a contract summed · {days.length} days traded</p>
        </>
      )}
    </div>
  );
}

/** The simulated account's balance curve as a small sparkline. */
function Sparkline({ curve }: { curve: number[] }) {
  if (curve.length < 2) return null;
  const min = Math.min(...curve), max = Math.max(...curve), span = Math.max(max - min, 1e-9);
  const pts = curve.map((v, i) => `${(i / (curve.length - 1)) * 118 + 1},${26 - ((v - min) / span) * 24}`).join(" ");
  const up = curve[curve.length - 1] >= curve[0];
  return (
    <svg width="120" height="28" className="shrink-0" aria-hidden="true">
      <polyline points={pts} fill="none" strokeWidth="1.5"
                className={up ? "stroke-emerald-400/80" : "stroke-rose-400/80"} />
    </svg>
  );
}

/** One model on a commodity card: its record, its promotion progress,
 * and the simulated account below. */
function BoardModelRow({ m, spark = true }: { m: BoardModel; spark?: boolean }) {
  const leg = (ok: boolean, name: string) => (
    <span className={ok ? "text-emerald-300" : "text-slate-500"}>{name} {ok ? "✓" : "✗"}</span>
  );
  const pct = Math.min(100, (m.progress.n / Math.max(m.progress.needed, 1)) * 100);
  return (
    <div className={`border-t border-slate-800/70 py-2 ${m.too_few ? "opacity-70" : ""}`}>
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-0.5 text-xs tabular-nums">
        <span className="text-sm font-medium text-slate-100">{ruleName(m)}</span>
        {m.version !== "live" && <span className="text-slate-500">{m.version}</span>}
        {m.weight != null && <span className="text-slate-400">weight {m.weight.toFixed(2)}</span>}
        {m.too_few && <span className="rounded border border-slate-700 px-1 text-slate-400">too few trades</span>}
        <span className="text-slate-300">{m.trades} trades</span>
        <span className={toneOf(m.net_cents)}>{m.net_cents == null ? "—" : `${signed(m.net_cents)}¢`} a contract</span>
        <span className="text-slate-400">low95 {m.low95 == null ? "—" : `${signed(m.low95)}¢`}</span>
        <span className="text-slate-400">paired vs live {m.paired_low95 == null ? "—" : `${signed(m.paired_low95)}¢`}</span>
        <span className="text-slate-400">fill-short {m.fill_short}</span>
      </div>
      {m.edge && <EdgeLine e={m.edge} />}
      <div className="mt-1 flex flex-wrap items-center gap-x-3 text-xs text-slate-400">
        <div className="h-1.5 w-36 rounded-full bg-slate-800" role="img"
             aria-label={m.band_rule
               ? `${m.progress.n} of about ${m.progress.needed} trades to confirm a 10¢ edge`
               : `${m.progress.n} of ${m.progress.needed} trades toward the promotion bar`}>
          <div className="h-full rounded-full bg-sky-400/70" style={{ width: `${pct}%` }} />
        </div>
        <span>{m.progress.n}/{m.progress.needed}</span>
        {m.band_rule ? <span>the band decides; a true +10¢ edge takes about {m.progress.needed} trades</span> : <>
          {leg(m.progress.legs.n, "trades")}
          {leg(m.progress.legs.low95, "low95")}
          {leg(m.progress.legs.paired, "paired (display only)")}
        </>}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 text-xs tabular-nums text-slate-400">
        <span>Simulated account: <span className={toneOf(m.account.balance - m.account.start)}>{usdPlain(m.account.balance)}</span>
          {" "}from {usdPlain(m.account.start)} · drawdown {usdPlain(m.account.drawdown)}
          {m.account.bust && <span className="ml-1 rounded border border-rose-500/50 px-1 text-rose-300">bust</span>}
        </span>
        {spark && <Sparkline curve={m.account.curve} />}
      </div>
    </div>
  );
}

/** The paper-edge read (research report, Dec 1): the chance the edge is above zero after
 * shrinking toward the other models, and a band that stays honest under daily checking. */
function EdgeLine({ e }: { e: NonNullable<BoardModel["edge"]> }) {
  return (
    <div className="mt-1 flex flex-wrap items-baseline gap-x-3 text-xs tabular-nums text-slate-400">
      {e.p_edge != null && <span className="text-slate-200">paper-edge chance {Math.round(e.p_edge * 100)}%</span>}
      {e.shrunk_cents != null && <span>shrunk {signed(e.shrunk_cents)}¢</span>}
      <span>band {signed(e.band_lo)}…{signed(e.band_hi)}¢{e.family > 1 ? ` (×${e.family} models)` : ""}</span>
    </div>
  );
}

/** Dropped models fold into one line; they still count in the other models' family bar. */
function DroppedModels({ models }: { models: BoardModel[] }) {
  if (!models.length) return null;
  return (
    <details className="border-t border-slate-800/70 py-1 text-xs text-slate-400">
      <summary className="cursor-pointer">Dropped · {models.length}</summary>
      {models.map((m) => <BoardModelRow key={m.version} m={m} />)}
    </details>
  );
}

/** The redesign board: one wide card per commodity, its models ranked
 * best to worst, cards ordered by their best proven model. */
export function FifteenBoard({ board }: { board: Board }) {
  if (!board.commodities?.length) return null;
  return (
    <div className="space-y-4">
      <p className="text-xs text-slate-400">
        Every model scored on each market, ranked by its paper-edge chance (its net shrunk toward the
        other models' by how noisy it is). That chance assumes paper prices and only ranks; the verdict comes
        from the band. Models under 10 trades sit last. The band is approximate (it
        allows for checking daily but can be too narrow with only a few days) and is widened for the number of models; a rule is proposed only above +2¢ and dropped below it. The simulated account starts at $20 and stakes 10% of its balance a trade, capped at
        the depth on offer where the tape measured it; it stops when it cannot buy one contract.
        Fees on multi-contract trades are approximate. The paired check is reported, not required.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {board.commodities.map((card) => (
          <section key={card.series} aria-label={`${card.commodity} models`}
                   className="rounded-md border border-slate-800 px-3 py-2">
            <h4 className="text-sm font-semibold text-slate-100">{card.commodity}</h4>
            {card.accuracy && (
              <p className="text-xs tabular-nums text-slate-400">
                Every window (minute {card.accuracy.minute}, {card.accuracy.windows.toLocaleString()}): model vs Kalshi
                {" "}{card.accuracy.skill_pct == null ? "—" : `${card.accuracy.skill_pct > 0 ? "+" : ""}${card.accuracy.skill_pct}%`} ·{" "}
                <span className={card.accuracy.read === "model better" ? "text-emerald-300"
                                 : card.accuracy.read === "Kalshi better" ? "text-rose-300" : ""}>{card.accuracy.read}</span>
              </p>
            )}
            {card.models.filter((m) => statusOf(m, board.verdicts) !== "Dropped").map((m) => <BoardModelRow key={m.version} m={m} />)}
            <DroppedModels models={card.models.filter((m) => statusOf(m, board.verdicts) === "Dropped")} />
          </section>
        ))}
      </div>
    </div>
  );
}
