import { Check, Clock, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { FullView } from "@/components/Panel";
import { Fig, PEEK } from "@/pages/portfolio/shared";

export const signed = (v: number, digits = 1) => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(digits)}`;
export const usdPlain = (v: number) => `$${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const usdSigned = (v: number) => `${v >= 0 ? "+" : "−"}$${Math.abs(v).toFixed(2)}`;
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
                      accuracy?: BoardAccuracy | null; auto_pick?: AutoPick | null }
/** The paper auto-picker (2026-12-16): a cautious day-by-day switch to the best rule so far, replayed. */
export interface AutoPick { picker_cents: number | null; picker_trades: number; main_cents: number | null; main_trades: number;
                            switches: number; current: string; current_label: string;
                            suggest: { version: string; label: string; trades: number; net_cents: number | null; band_lo: number } | null }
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

// ------------------------------------------------------------ the three questions

const BAR = 2;
type Ans = "yes" | "wait" | "no" | null;
/** Every rule answers the same three questions (Kevin, 2026-12-14): making money, clears the +2¢ bar, real or luck. */
function answers(m: BoardModel): { money: Ans; bar: Ans; real: Ans } {
  const e = m.edge;
  return {
    money: m.net_cents == null ? null : m.net_cents > 0 ? "yes" : "no",
    bar: !e ? null : e.band_lo > BAR ? "yes" : e.band_hi < BAR ? "no" : "wait",
    real: e?.p_edge == null ? null : e.p_edge >= 0.95 ? "yes" : e.p_edge < 0.5 ? "no" : "wait",
  };
}
const ANS_WORD: Record<"yes" | "wait" | "no", string> = { yes: "yes", wait: "not yet", no: "no" };
const ANS_TONE: Record<"yes" | "wait" | "no", string> = { yes: "text-emerald-300", wait: "text-amber-300", no: "text-rose-300" };
const QUESTIONS = [
  ["Making money?", "average after fees above 0"],
  ["Clears the 2¢ bar?", "even the unlucky end is above +2¢"],
  ["Real, not luck?", "95%+ sure the edge is above 0"],
] as const;

function Mark({ a, q }: { a: Ans; q: string }) {
  if (!a) return <span className="text-center text-slate-600" aria-label={`${q} too new`}>—</span>;
  const Icon = a === "yes" ? Check : a === "wait" ? Clock : X;
  return <span className={`flex justify-center ${ANS_TONE[a]}`} aria-label={`${q} ${ANS_WORD[a]}`}><Icon className="h-4 w-4" aria-hidden="true" /></span>;
}

const pctOf = (m: BoardModel) => (m.edge?.p_edge == null ? "—" : `${Math.round(m.edge.p_edge * 100)}%`);
const cents = (v: number | null | undefined) => (v == null ? "—" : `${signed(v)}¢`);

/** The three answers as boxed numbers: the average, the unlucky end of the band, the chance it's real. */
function AnswerBoxes({ m, compact = false }: { m: BoardModel; compact?: boolean }) {
  const a = answers(m);
  const box = (label: string, value: string, ans: Ans, sub?: string) => (
    <div className="rounded-md bg-slate-950/60 px-2.5 py-2 ring-1 ring-slate-800">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`${compact ? "text-lg" : "text-xl sm:text-2xl"} font-semibold tabular-nums ${ans ? ANS_TONE[ans] : "text-slate-400"}`}>{value}</div>
      {sub && <div className="text-[11px] text-slate-500">{sub}</div>}
    </div>
  );
  return (
    <div className="grid grid-cols-3 gap-2">
      {box("1 · Average a trade", cents(m.net_cents), a.money, `${m.trades} trades`)}
      {box("2 · Unlucky case", cents(m.edge?.band_lo), a.bar,
           a.bar === "wait" && m.band_rule ? `needs +2¢ · ~${m.progress.needed} trades to know` : "needs +2¢")}
      {box("3 · Chance it's real", pctOf(m), a.real, a.real === "yes" ? "not luck" : a.real === "wait" ? "could still be luck" : undefined)}
    </div>
  );
}

/** One rule as a line: its average in bold, how far it sits from its market's model, and the three answers. */
const LINE = "grid grid-cols-[minmax(0,1fr)_3.25rem_2.5rem_2.5rem_2.5rem] items-center gap-x-1.5 sm:grid-cols-[minmax(0,1fr)_4.5rem_4.5rem_4rem_4rem_4rem] sm:gap-x-2";

function RuleLine({ r, base, vsLabel = "vs model" }: { r: Row; base?: number | null; vsLabel?: string }) {
  const [open, setOpen] = useState(false);
  const m = r.lead;
  const a = answers(m);
  const diff = base == null || m.net_cents == null || m.version === "live" ? null : m.net_cents - base;
  const full = m.version === "live" ? `${r.name} model` : r.name;
  return (
    <li>
      <button type="button" onClick={() => setOpen(true)} aria-haspopup="dialog"
              aria-label={`${full}${r.where ? `, ${r.where}` : ""}: ${m.trades} trades, average ${cents(m.net_cents)}, chance ${pctOf(m)}, ${r.status}`}
              className={`${LINE} w-full px-3 py-1.5 text-left text-xs tabular-nums text-slate-300 hover:bg-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 sm:px-4`}>
        <span className="min-w-0 leading-tight sm:truncate">
          <span className="text-sm font-medium text-white">{r.name}</span>
          {r.where && !OIL.test(r.where) && <span className="text-slate-500"> · {r.where.replace(/^(Oil|WTI|Brent), /, "")}</span>}
          {r.status !== "Testing" && <span className="ml-2"><StatusChip status={r.status} /></span>}
        </span>
        <span className={`text-right text-sm font-semibold ${toneOf(m.net_cents) ?? "text-slate-400"}`}>{cents(m.net_cents)}</span>
        <span className={`hidden text-right sm:block ${diff == null ? "text-slate-500" : toneOf(diff)}`} title={vsLabel}>
          {diff == null ? (m.version === "live" ? `${m.trades}` : "—") : `${signed(diff)}¢`}
        </span>
        <Mark a={a.money} q="Making money?" /><Mark a={a.bar} q="Clears the 2¢ bar?" /><Mark a={a.real} q="Real, not luck?" />
      </button>
      {open && <RuleDetail r={r} title={full} onClose={() => setOpen(false)} />}
    </li>
  );
}

/** A row's full view: what it does, its verdict, then each market's answers and line charts. Nothing from the page repeats. */
function RuleDetail({ r, title, onClose }: { r: Row; title: string; onClose: () => void }) {
  return <FullView title={title} onClose={onClose}><RuleBody r={r} /></FullView>;
}

function RuleBody({ r }: { r: Row }) {
  return (
    <>
      <p className="text-sm text-slate-300">{r.what}.</p>
      <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-slate-400"><StatusChip status={r.status} /> {whyOf(r)}</p>
      {r.real && (
        <p className="mt-2 text-sm text-slate-300">
          At the price Kalshi showed when the order would have gone out, {r.real.n} trades were still worth buying and
          made {signed(r.real.score!)}¢ a contract.
          <span className="block text-slate-400">{r.real.note}</span>
        </p>
      )}
      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        {[...r.models].sort((a, b) => Number(b.m.series === "OIL") - Number(a.m.series === "OIL")).map(({ commodity, m: x, acc }) => (
          <section key={x.series} aria-label={`${commodity} record`} className="rounded-md border border-slate-800 px-3 py-2">
            <h4 className="mb-2 text-sm font-semibold text-slate-100">{commodity}</h4>
            <AnswerBoxes m={x} compact />
            <RuleRecord m={x} />
            {acc?.daily && <ModelVsKalshi acc={acc} />}
            <details className="mt-2 text-xs text-slate-500">
              <summary className="cursor-pointer">Raw numbers</summary>
              <BoardModelRow m={x} spark={false} />
            </details>
          </section>
        ))}
      </div>
    </>
  );
}

function Lines({ title, rows, base, head = "vs model" }: { title: string; rows: Row[]; base: (r: Row) => number | null | undefined; head?: string }) {
  if (!rows.length) return null;
  return (
    <>
      <div className={`${LINE} border-t border-slate-800 px-3 pb-0.5 pt-2 text-[11px] text-slate-500 sm:px-4`} aria-hidden="true">
        <span className="font-medium text-slate-400">{title}</span><span className="text-right">Average</span>
        <span className="hidden text-right sm:block">{head}</span><span className="text-center" title="Making money? Average after fees above 0">Profit</span><span className="text-center" title="Clears the 2¢ bar? Even the unlucky end above +2¢">Over 2¢</span><span className="text-center" title="Real, not luck? 95%+ sure the edge is above 0">Real</span>
      </div>
      <ul aria-label={title} className="divide-y divide-slate-800/60">
        {rows.map((r) => <RuleLine key={r.id} r={r} base={base(r)} vsLabel={head} />)}
      </ul>
    </>
  );
}

/** The paper auto-picker's state for one market (#742): what it holds, against the main rule. */
function AutoPickNote({ p }: { p: AutoPick | null | undefined }) {
  if (!p) return null;
  return (
    <p className="mt-4 text-sm text-slate-300">
      Auto-pick (paper) holds <span className="text-white">{RULES[p.current]?.[0] ?? p.current_label}</span>: {cents(p.picker_cents)} vs
      the main rule's {cents(p.main_cents)}{p.switches ? `, ${p.switches} switches` : ""}.
      {p.suggest ? <span className="text-emerald-300"> Suggests {RULES[p.suggest.version]?.[0] ?? p.suggest.label}.</span> : " No switch suggested."}
    </p>
  );
}

/** One line per market other than oil (Kevin, 2026-12-16): the main rule, its best running challenger and
 * how many rules it scores. A click opens the main rule's full record, the auto-pick, then every other rule
 * on that market, each opening its own full record. Grows by one line per market, never per model. */
export function MarketLines({ rows, cards }: { rows: Row[]; cards: BoardCard[] }) {
  const [open, setOpen] = useState<Row | null>(null);
  if (!rows.length) return null;
  const pickOf = (r: Row) => cards.find((c) => c.models.includes(r.lead))?.auto_pick ?? null;
  const rest = (r: Row) => (r.market ?? []).filter((x) => x.lead.version !== "live");
  const bestOf = (r: Row) => rest(r).find((x) => x.status !== "Dropped" && !x.tooNew);
  return (
    <>
      <div className={`${LINE} border-t border-slate-800 px-3 pb-0.5 pt-2 text-[11px] text-slate-500 sm:px-4`} aria-hidden="true">
        <span className="font-medium text-slate-400">Other markets · main rule, best challenger</span><span className="text-right">Main</span>
        <span className="hidden text-right sm:block">Best test</span><span className="text-center">Profit</span><span className="text-center">Over 2¢</span><span className="text-center">Real</span>
      </div>
      <ul aria-label="By market" className="divide-y divide-slate-800/60">
        {rows.map((r) => {
          const m = r.lead, best = bestOf(r), a = answers(m), n = rest(r).length;
          return (
            <li key={r.id}>
              <button type="button" onClick={() => setOpen(r)} aria-haspopup="dialog"
                      aria-label={`${r.name} model: ${m.trades} trades, average ${cents(m.net_cents)}, chance ${pctOf(m)}, ${r.status}`}
                      className={`${LINE} w-full px-3 py-1.5 text-left text-xs tabular-nums text-slate-300 hover:bg-slate-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400 sm:px-4`}>
                <span className="min-w-0 leading-tight sm:truncate">
                  <span className="text-sm font-medium text-white">{r.name}</span>
                  {r.status !== "Testing" && <span className="ml-2"><StatusChip status={r.status} /></span>}
                  <span className="hidden text-slate-500 sm:inline"> · {best ? `${best.name}, ${pctOf(best.lead)} sure` : "no challenger yet"}{n ? ` · ${n} tests` : ""}</span>
                </span>
                <span className={`text-right text-sm font-semibold ${toneOf(m.net_cents) ?? "text-slate-400"}`}>{cents(m.net_cents)}</span>
                <span className={`hidden text-right sm:block ${toneOf(best?.lead.net_cents) ?? "text-slate-500"}`}>{cents(best?.lead.net_cents)}</span>
                <Mark a={a.money} q="Making money?" /><Mark a={a.bar} q="Clears the 2¢ bar?" /><Mark a={a.real} q="Real, not luck?" />
              </button>
            </li>
          );
        })}
      </ul>
      {open && (
        <FullView title={`${open.name} model`} onClose={() => setOpen(null)}>
          <RuleBody r={open} />
          <AutoPickNote p={pickOf(open)} />
          {rest(open).length > 0 && (
            <div className="mt-3 overflow-hidden rounded-lg border border-slate-800">
              <Lines title={`Tests on ${open.name}, most likely real first`} rows={rest(open)} base={() => open.lead.net_cents} />
            </div>
          )}
        </FullView>
      )}
    </>
  );
}

/** A test outside the 15-minute family: its own measure, the same three statuses. */
/** A test that lives on its own card elsewhere on the page, listed here too so Show all is every test (Kevin, 2026-12-17). */
export type ExtraTest = { name: string; value: number | null; note: string };
export type ExtraSection = { title: string; rows: ExtraTest[] };

function ExtraLines({ s }: { s: ExtraSection }) {
  if (!s.rows.length) return null;
  return (
    <>
      <h3 className="border-t border-slate-800 bg-slate-900 px-3 py-1 text-xs font-medium text-slate-400 sm:px-4">{s.title}</h3>
      <ul aria-label={s.title} className="divide-y divide-slate-800/70">
        {s.rows.map((r) => (
          <li key={r.name} className="flex items-baseline justify-between gap-3 px-3 py-2 text-xs tabular-nums sm:px-4">
            <span className="min-w-0"><span className="text-sm font-medium text-white">{r.name}</span> <span className="text-slate-500">{r.note}</span></span>
            <span className={`shrink-0 font-semibold ${r.value == null ? "text-slate-500" : r.value > 0 ? "text-emerald-300" : "text-rose-300"}`}>{cents(r.value)}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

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

const OIL = /^(Oil|WTI|Brent)$/;
const commodityOf = (r: Row) => r.models.find((x) => x.m === r.lead)?.commodity ?? "";

/** The model first, then its tweaks (Kevin, 2026-12-14): oil's model answers the three questions in boxes,
 * every oil rule is a tweak on it, other markets are their own models. The rest is one click away. */
export function Scoreboard({ board, others, extra = [], loading = false }: { board: Board | null | undefined; others: ServedTrial[]; extra?: ExtraSection[]; loading?: boolean }) {
  const [all, setAll] = useState(false);
  const [openModel, setOpenModel] = useState<Row | null>(null);
  const peek = usePhone() ? 3 : PEEK;
  const { main, tests } = scoreRows(board, others);
  const models = main.filter((r) => OIL.test(r.name));
  const base = new Map<string, number | null>();
  for (const c of board?.commodities ?? []) {
    const live = c.models.find((m) => m.version === "live");
    if (live) base.set(marketName(c.commodity), live.net_cents);
  }
  const baseOf = (r: Row) => base.get(commodityOf(r));
  const running = tests.filter((r) => r.status !== "Dropped" && (!r.tooNew || r.status === "Propose"));
  const oilTweaks = running.filter((r) => OIL.test(commodityOf(r)));
  const otherTweaks = running.filter((r) => !OIL.test(commodityOf(r)));
  const fresh = tests.filter((r) => r.status === "Testing" && r.tooNew);
  const dropped = tests.filter((r) => r.status === "Dropped");
  const more = oilTweaks.length - peek;
  return (
    <section aria-label="15-minute scoreboard" className="mt-3 overflow-hidden rounded-lg border border-slate-800 bg-slate-900/60">
      <div className="px-3 pt-2 sm:px-4">
        <h2 className="text-sm font-semibold text-white">Is the model's edge real? <span className="font-normal text-slate-400">· 15-minute paper, ¢ a contract after fees</span></h2>
        <ol className="mt-1.5 grid grid-cols-3 gap-2 text-[11px] text-slate-400" aria-label="The three questions">
          {QUESTIONS.map(([q, why], i) => (
            <li key={q}><span className="font-medium text-slate-200">{i + 1} · {q}</span><span className="hidden sm:inline"> {why}</span></li>
          ))}
        </ol>
      </div>
      {main.length + tests.length === 0 ? <p className="px-3 py-3 text-sm text-slate-500 sm:px-4">{loading ? "Loading the scoreboard…" : "Scoreboard unavailable."}</p> : (
        <>
          {models.length > 0 && (
            <div className={`grid gap-2 px-3 py-2 sm:px-4 ${models.length > 1 ? "sm:grid-cols-2" : ""}`}>
              {models.map((r) => (
                <button key={r.id} type="button" onClick={() => setOpenModel(r)} aria-haspopup="dialog"
                        aria-label={`${r.name} model: ${r.lead.trades} trades, average ${cents(r.lead.net_cents)}, chance ${pctOf(r.lead)}, ${r.status}`}
                        className="rounded-lg border border-slate-700 bg-slate-900 p-2.5 text-left hover:border-slate-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400">
                  <p className="mb-2 text-xs text-slate-400">
                    <span className="text-sm font-semibold text-white">{r.name} model</span> · the base every tweak below builds on
                    {r.where && <span className="text-slate-500"> · {r.where}</span>}
                  </p>
                  <AnswerBoxes m={r.lead} />
                </button>
              ))}
              {openModel && (
                <FullView title={`${openModel.name} model`} onClose={() => setOpenModel(null)}>
                  <RuleBody r={openModel} />
                  <AutoPickNote p={board?.commodities.find((c) => c.models.includes(openModel.lead))?.auto_pick} />
                </FullView>
              )}
            </div>
          )}
          <Lines title="Tweaks to the oil model" rows={oilTweaks.slice(0, peek)} base={baseOf} />
          <MarketLines rows={main.filter((r) => !OIL.test(r.name))} cards={board?.commodities ?? []} />
        </>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-3 py-1.5 text-[11px] text-slate-500 sm:px-4">
        <span className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1 text-emerald-300"><Check className="h-3.5 w-3.5" aria-hidden="true" />yes</span>
          <span className="inline-flex items-center gap-1 text-amber-300"><Clock className="h-3.5 w-3.5" aria-hidden="true" />not yet, keeps recording</span>
          <span className="inline-flex items-center gap-1 text-rose-300"><X className="h-3.5 w-3.5" aria-hidden="true" />no</span>
        </span>
        <button type="button" onClick={() => setAll(true)} aria-haspopup="dialog"
                className="flex min-w-0 items-baseline gap-3 text-left text-xs text-slate-400 hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400">
          <span className="min-w-0 truncate">
            {[more > 0 && `${more} more oil tweaks`, otherTweaks.length > 0 && `${otherTweaks.length} on other markets`,
              fresh.length > 0 && `${fresh.length} too new to judge`, dropped.length > 0 && `${dropped.length} dropped`,
              others.length > 0 && `${others.length} other tests`,
              ...extra.filter((x) => x.rows.length).map((x) => `${x.rows.length} ${x.title.toLowerCase()}`)].filter(Boolean).join(" · ")}
          </span>
          <span className="shrink-0 text-emerald-300">Show all</span>
        </button>
      </div>
      {all && (
        <FullView title="Every rule and test" onClose={() => setAll(false)}>
          <div className="overflow-hidden rounded-lg border border-slate-800">
            <Lines title="Tweaks to the oil model" rows={oilTweaks} base={baseOf} />
            <Lines title="Tweaks on other markets" rows={otherTweaks} base={baseOf} />
            <Lines title="Too new to judge (under 10 trades or 5 days)" rows={fresh} base={baseOf} />
            <Lines title="Dropped" rows={dropped} base={baseOf} />
            {others.length > 0 && (
              <>
                <h3 className="border-t border-slate-800 bg-slate-900 px-3 py-1 text-xs font-medium text-slate-400 sm:px-4">Other tests</h3>
                <ul aria-label="Other tests" className="divide-y divide-slate-800/70">{others.map((t) => <OtherTest key={t.id} t={t} />)}</ul>
              </>
            )}
            {extra.map((x) => <ExtraLines key={x.title} s={x} />)}
          </div>
        </FullView>
      )}
    </section>
  );
}

/** One line per market: which rule the paper auto-picker holds now and how its replay compares with the main rule. */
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
  let sum = 0;
  const run = days.map((x) => ({ day: x.day, t: (sum += x.d) }));
  return (
    <div className="mt-3 border-t border-slate-800/70 pt-2">
      <p className="flex flex-wrap items-baseline gap-x-3 text-xs tabular-nums text-slate-400">
        <span className="text-sm font-medium text-slate-100">Model vs Kalshi's price</span>
        <span>model better on {ahead} of {days.length} days</span>
        <span>last 3 days <span className={toneOf(recent > 0 ? 1 : -1)}>{recent > 0 ? "model better" : "Kalshi better"}</span></span>
      </p>
      <div className="mt-1 h-24" role="img" aria-label={`Model vs Kalshi, running total: model better on ${ahead} of ${days.length} days`}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={run} margin={{ top: 4, right: 6, bottom: 0, left: 0 }}>
            <XAxis dataKey="day" tickFormatter={(d: string) => d.slice(5)} stroke="#64748b" fontSize={11} minTickGap={24} />
            <YAxis stroke="#64748b" fontSize={11} width={44} tickFormatter={(v: number) => v.toFixed(0)} />
            <Tooltip contentStyle={TIP} formatter={(v: number) => [`${v > 0 ? "model" : "Kalshi"} ahead by ${Math.abs(v).toFixed(1)}`, "Running total"]} />
            <ReferenceLine y={0} stroke="#475569" />
            <Line type="monotone" dataKey="t" dot={false} strokeWidth={1.75} isAnimationActive={false}
                  stroke={(run.at(-1)?.t ?? 0) >= 0 ? "#34d399" : "#fb7185"} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <p className="text-[11px] text-slate-500">Running total of the daily accuracy gap (Brier ×1000, minute {acc.minute}, every settled window). Rising: the model is beating Kalshi's price</p>
    </div>
  );
}

/** The open view's full record: the simulated account trade by trade with its axes, the
 * figures behind it, and each day's result. Paper, ¢ and $ as the board scores them. */
export function RuleRecord({ m }: { m: BoardModel }) {
  const a = m.account;
  const curve = a.curve.map((v, i) => ({ i, v }));
  const peak = a.curve.length ? Math.max(...a.curve) : a.start;
  let total = 0;
  const days = (m.daily ?? []).map(([day, n, c]) => ({ day, n, c, t: (total += c) }));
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
      <dl className="mt-2 grid grid-cols-3 gap-x-3 gap-y-1.5 sm:grid-cols-4">
        <Fig label="Account now" value={usdPlain(a.balance)} className={toneOf(a.balance - a.start)} hint={`Simulated: started at ${usdPlain(a.start)}, 10% of the balance a trade`} />
        <Fig label="Win rate" value={m.wins == null || !m.trades ? "—" : `${Math.round((m.wins / m.trades) * 100)}%`}
             hint={m.wins == null ? undefined : `${m.wins} of ${m.trades} trades won`} />
        <Fig label="Return" value={`${signed(ret, 0)}%`} className={toneOf(ret)} />
        <Fig label="Peak" value={usdPlain(peak)} />
        <Fig label="Max drawdown" value={usdPlain(a.drawdown)} className="text-rose-300" />
        <Fig label="Best day" value={best == null ? "—" : usdSigned(best / 100)} className={toneOf(best)} hint="One contract a trade, summed over the day" />
        <Fig label="Worst day" value={worst == null ? "—" : usdSigned(worst / 100)} className={toneOf(worst)} hint="One contract a trade, summed over the day" />
      </dl>
      {days.length > 0 && (
        <>
          <div className="mt-2 h-24" role="img" aria-label={`Running total by day, ${days.length} days`}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={days} margin={{ top: 4, right: 6, bottom: 0, left: 0 }}>
                <XAxis dataKey="day" tickFormatter={(d: string) => d.slice(5)} stroke="#64748b" fontSize={11} minTickGap={24} />
                <YAxis tickFormatter={(v: number) => usdSigned(v / 100)} stroke="#64748b" fontSize={11} width={52} />
                <Tooltip contentStyle={TIP}
                         formatter={(v: number, _n: string, p: { payload?: { n: number; c: number } }) =>
                           [`${usdSigned(v / 100)} so far (that day ${usdSigned((p.payload?.c ?? 0) / 100)} over ${p.payload?.n ?? "—"} trades)`, "Running total"]} />
                <ReferenceLine y={0} stroke="#475569" />
                <Line type="monotone" dataKey="t" dot={false} strokeWidth={1.75} isAnimationActive={false}
                      stroke={(days.at(-1)?.t ?? 0) >= 0 ? "#34d399" : "#fb7185"} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <p className="text-[11px] text-slate-500">Running total in $, one contract a trade · {days.length} days traded</p>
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
