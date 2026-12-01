import { useEffect, useState, useCallback } from "react";

import CryptoDesk from "@/components/CryptoDesk";
import { Panel } from "@/components/Panel";
import { getJson } from "@/lib/getJson";
import { ctTime, pct, usd, type CryptoBoard } from "@/lib/crypto";
import type { JournalResponse } from "@/lib/journal";
import { skillText } from "@/lib/journalView";

/**
 * Crypto (Kevin, 2026-11-06: "a wall of text that says nothing" -- redesign around what we can realistically
 * do). The page reads like the Hormuz watcher: what is happening in BTC and ETH market structure right now,
 * each signal with a plain sentence and an explainer, a stress read from the signals that can speak, then how
 * our hourly models do against Kalshi. Every number comes from the server; nothing here computes a score.
 *
 * Rebuilt 2026-11-28 on Claude's study (Kevin: "maybe it doesn't have to be edge"): the page leads with
 * the overnight read (BTC since the last stock close -> the opening gap it implies), the honest model
 * record (P&L after fees, not 110k mostly-settled strikes) and what was tested and found no edge. The
 * market signals follow as context, never as a call.
 */

interface Signal {
  key: string; label: string; value: number | null; unit: string; percentile: number | null; normal: string | null;
  stress: number | null; weight: number; reading: string; why: string;
}
interface CoinWatch { price: number | null; change_24h_pct: number | null; signals: Signal[] }
interface Overnight {
  state: "open" | "closed" | "unavailable"; closes_at?: string; since?: string; next_open?: string;
  btc_move_pct?: number | null; implied?: Record<string, { gap_pct: number | null; miss_pct: number }>; basis?: string;
}
interface Watch {
  as_of?: string; state?: string; overnight?: Overnight;
  stress?: { stress: number | null; label: string | null; speaking: number; of: number };
  coins?: { BTC: CoinWatch; ETH: CoinWatch };
  market?: Signal[];
}

const LABEL_TONE: Record<string, string> = {
  Calm: "text-emerald-300 border-emerald-500/50", Watch: "text-amber-300 border-amber-500/50",
  Stressed: "text-rose-300 border-rose-500/50",
};

const stressTone = (s: number | null) =>
  s == null ? "bg-slate-700" : s < 0.25 ? "bg-emerald-400" : s < 0.5 ? "bg-amber-400" : "bg-rose-400";

function valueText(s: Signal | undefined): string {
  if (!s || s.value == null) return "—";
  const v = Math.abs(s.value) >= 100 ? s.value.toFixed(0) : s.value.toFixed(s.unit === "bps" ? 1 : 2);
  return s.unit === "$bn" ? `$${v}bn` : `${v}${s.unit === "% a year" ? "%" : ` ${s.unit}`}`;
}

function StressBar({ stress }: { stress: number | null }) {
  return (
    <div className="h-1 w-full rounded-full bg-slate-800" aria-hidden="true">
      <div className={`h-full rounded-full ${stressTone(stress)}`} style={{ width: `${Math.round((stress ?? 0) * 100)}%` }} />
    </div>
  );
}

/** One signal, both coins side by side; the sentence is the coin under the most stress. */
function SignalTile({ label, rows, why }: { label: string; rows: { coin: string; signal: Signal | undefined }[]; why: string }) {
  const lead = [...rows]
    .filter((r) => r.signal)
    .sort((a, b) => {
      const stressA = a.signal!.stress ?? -1;
      const stressB = b.signal!.stress ?? -1;
      if (stressB !== stressA) return stressB - stressA;
      // Tie-break: prefer coin with a value (non-null)
      const hasValueA = a.signal!.value != null;
      const hasValueB = b.signal!.value != null;
      if (hasValueA !== hasValueB) return hasValueB ? 1 : -1;
      return 0;
    })[0];
  return (
    <section aria-label={label} title={`${lead?.signal?.reading ?? ""}\n\nWhy it matters: ${why}`.trim()}
             className="flex cursor-help flex-col rounded-lg border border-slate-800 bg-slate-900/60 p-2.5">
      <h3 className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">{label}</h3>
      <div className={`mt-1 grid gap-3 ${rows.length > 1 ? "grid-cols-2" : "grid-cols-1"}`}>
        {rows.map(({ coin, signal }) => (
          <div key={coin} className="min-w-0">
            {rows.length > 1 && <div className="text-[11px] font-medium text-slate-500">{coin}</div>}
            <div className="text-lg font-semibold tabular-nums text-white">{valueText(signal)}</div>
            <div className="mt-1"><StressBar stress={signal?.stress ?? null} /></div>
            {signal?.normal && <div className="mt-1 truncate text-[11px] text-slate-500">{signal.normal}</div>}
          </div>
        ))}
      </div>
    </section>
  );
}

/** The market signals as context: the stress read and both prices on one line, then compact tiles
 * (each tile's sentence and "why it matters" sit in its tooltip). */
function WatchView({ watch }: { watch: Watch }) {
  const coins = watch.coins!;
  const keys = coins.BTC.signals.map((s) => s.key);
  const st = watch.stress!;
  const price = (coin: string, c: CoinWatch) => (
    <span className="tabular-nums">
      <span className="text-slate-400">{coin}</span>{" "}
      <span className="font-semibold text-white">{c.price == null ? "—" : `$${c.price.toLocaleString("en-US", { maximumFractionDigits: c.price >= 1000 ? 0 : 2 })}`}</span>{" "}
      <span className={c.change_24h_pct == null ? "text-slate-500" : c.change_24h_pct >= 0 ? "text-emerald-300" : "text-rose-300"}>
        {c.change_24h_pct == null ? "—" : `${c.change_24h_pct >= 0 ? "+" : "−"}${Math.abs(c.change_24h_pct).toFixed(1)}%`}
      </span>
    </span>
  );
  return (
    <section aria-label="Market context" className="space-y-2">
      <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Market context</h2>
        <span title={`From the ${st.speaking} of ${st.of} signals that can speak. A signal with no history or no live value is left out, never read as calm.`}
              className={`cursor-help rounded border px-1.5 py-0.5 text-xs font-semibold ${LABEL_TONE[st.label ?? ""] ?? "border-slate-700 text-slate-300"}`}>
          Stress: {st.label ?? "not enough signals"}{st.stress != null && ` · ${st.stress.toFixed(2)}`}
        </span>
        {price("BTC", coins.BTC)}
        {price("ETH", coins.ETH)}
        <span className="text-xs text-slate-500">Context, not a call: none of these has predicted a trade (tested Nov 28).</span>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
        {keys.map((k) => {
          const btc = coins.BTC.signals.find((s) => s.key === k);
          const eth = coins.ETH.signals.find((s) => s.key === k);
          return <SignalTile key={k} label={btc?.label ?? k} why={btc?.why ?? eth?.why ?? ""}
                             rows={[{ coin: "BTC", signal: btc }, { coin: "ETH", signal: eth }]} />;
        })}
        {(watch.market ?? []).map((m) => <SignalTile key={m.key} label={m.label} why={m.why} rows={[{ coin: "", signal: m }]} />)}
      </div>
    </section>
  );
}

const ET_TIME = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit" });
const etTime = (iso?: string) => (iso ? `${ET_TIME.format(new Date(iso))} ET` : "—");
const signedPct = (v: number | null | undefined) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}%`);
const pctTone = (v: number | null | undefined) => (v == null ? "text-slate-400" : v >= 0 ? "text-emerald-300" : "text-rose-300");

/** While stocks are closed: BTC since the last close and the opening gap it implies. */
function OvernightCard({ o }: { o: Overnight | undefined }) {
  const qqq = o?.implied?.QQQ, spy = o?.implied?.SPY;
  return (
    <Panel title="Overnight read" meta={<span className="text-[11px] text-slate-500" title={o?.basis}>fit on 144 closures</span>}>
      {!o || o.state === "unavailable" ? (
        <p className="text-sm text-slate-400">BTC's price history is unavailable right now.</p>
      ) : o.state === "open" ? (
        <p className="text-sm text-slate-400">Stocks are trading. The read returns after the {etTime(o.closes_at)} close.</p>
      ) : (
        <>
          <div className="flex items-baseline gap-2">
            <span className={`text-3xl font-semibold tabular-nums ${pctTone(qqq?.gap_pct)}`}>{signedPct(qqq?.gap_pct)}</span>
            <span className="text-sm text-slate-400">QQQ's likely open (±{qqq?.miss_pct}%)</span>
          </div>
          <p className="mt-1 text-sm tabular-nums text-slate-300">
            BTC <span className={pctTone(o.btc_move_pct)}>{signedPct(o.btc_move_pct)}</span> since the {etTime(o.since)} close
            {" · "}SPY <span className={pctTone(spy?.gap_pct)}>{signedPct(spy?.gap_pct)}</span> (±{spy?.miss_pct}%)
          </p>
          <p className="mt-1 text-xs text-slate-500" title="BTC's overnight move barely relates to the rest of the session after the open (corr 0.06 for QQQ): it previews the open, it is not a trade.">
            Next open {etTime(o.next_open)} · a preview of the open, not a trade
          </p>
        </>
      )}
    </Panel>
  );
}

/** What was tested for an edge, and what came back (Claude's study, 2026-11-28). */
const TESTED: { test: string; result: string; detail: string }[] = [
  { test: "Funding extremes → next day", result: "No edge",
    detail: "377 days of Hyperliquid funding vs next-day and 3-day BTC/ETH moves: t between −1.0 and +1.3, and BTC and ETH disagree in sign." },
  { test: "Kalshi crypto mispricing", result: "No edge after fees",
    detail: "10,664 frozen Kalshi hourly quotes vs results: prices are fair. Only 2–10% longshots run slightly rich (win 4.2% vs 5.0% priced); fading them nets about −0.2¢ after fees, before spread." },
  { test: "Models in calm vs stressed hours", result: "No edge",
    detail: "Our hourly models trail Kalshi in every volatility regime (BTC −1 to −4%, ETH −9 to −22% skill; live strikes only, a small sample)." },
];

// Weekend fade (#640): in-sample figures from the Nov 28 study (not counted), status from the served trial.
const WEEKEND_FADE_DETAIL = "After a weekend or holiday, trade SPY open-to-close against BTC's move while stocks "
  + "were closed (|move| > 0.5%). In-sample, 2 years: 89 trades, +0.15% each before cost, 56% wins (t 2.0). "
  + "Recording forward from Dec 1, 2026; verdict at 40 trades.";
const TRIAL_RESULT: Record<string, string> = { recording: "Recording", eligible: "Eligible", killed: "No edge", no_read: "No read yet" };

function TestedCard() {
  // undefined: loading; null: the read failed or the trial is missing.
  const [fade, setFade] = useState<{ status: string; n: number | null } | null | undefined>(undefined);
  useEffect(() => {
    getJson<{ trials?: { id: string; status: string; n: number | null }[] }>("/api/strategies/trials")
      .then((d) => setFade(d.trials?.find((t) => t.id === "weekend-fade") ?? null)).catch(() => setFade(null));
  }, []);
  const rows = [...TESTED, {
    test: "Weekend fade (SPY)",
    result: fade === undefined ? "…" : fade === null ? "No read yet"
      : `${TRIAL_RESULT[fade.status] ?? fade.status}${fade.n != null ? ` · ${fade.n}/40` : ""}`,
    detail: WEEKEND_FADE_DETAIL,
  }];
  return (
    <Panel title="Tested" meta={<span className="text-[11px] text-slate-500">Nov 28</span>}
           full={(
             <ul className="space-y-3 text-sm">
               {rows.map((t) => (
                 <li key={t.test}>
                   <div className="font-semibold text-white">{t.test} — <span className="text-slate-300">{t.result}</span></div>
                   <p className="mt-0.5 text-slate-400">{t.detail}</p>
                 </li>
               ))}
             </ul>
           )} fullTitle="What was tested, and what came back">
      <ul className="divide-y divide-slate-800/70 text-sm">
        {rows.map((t) => (
          <li key={t.test} title={t.detail} className="flex cursor-help items-baseline justify-between gap-2 py-1">
            <span className="min-w-0 truncate text-slate-200">{t.test}</span>
            <span className="shrink-0 text-xs text-slate-400">{t.result}</span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

/** The hourly models' honest record: simulated P&L after fees and spread on the trades they would
 * have made, with skill against Kalshi's price. The full view is Kalshi's crypto markets right now. */
function ModelsVsMarket({ board }: { board: CryptoBoard | null }) {
  const [journal, setJournal] = useState<JournalResponse | null>(null);
  useEffect(() => {
    getJson<JournalResponse>("/api/journal").then(setJournal).catch(() => undefined);
  }, []);
  const rows = (journal?.forecasters ?? [])
    .filter((f) => f.forecaster === "crypto_btc_hourly" || f.forecaster === "crypto_eth_hourly")
    .map((f) => ({ key: f.forecaster, label: f.forecaster === "crypto_btc_hourly" ? "BTC hourly" : "ETH hourly",
                   pnl: f.costs?.net_pnl_cents == null ? null : f.costs.net_pnl_cents / 100,
                   trades: f.costs?.n_traded ?? null, skill: f.bss }));
  const total = rows.length && rows.every((r) => r.pnl != null) ? rows.reduce((a, r) => a + (r.pnl ?? 0), 0) : null;
  const money = (v: number | null) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}$${Math.abs(v).toFixed(2)}`);
  return (
    <Panel title="Our hourly models vs Kalshi"
           full={board ? (
             <div className="grid gap-3 md:grid-cols-2">
               <CoinCard asset="BTC" board={board} />
               <CoinCard asset="ETH" board={board} />
               <p className="text-xs text-slate-400 md:col-span-2">{board.note}</p>
             </div>
           ) : undefined}
           fullTitle="Kalshi's crypto markets right now">
      {rows.length === 0 ? (
        <p className="text-sm text-slate-400">The model record is loading or unavailable.</p>
      ) : (
        <>
          <div className="flex items-baseline gap-2">
            <span className={`text-3xl font-semibold tabular-nums ${total == null ? "text-white" : total >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{money(total)}</span>
            <span className="text-sm text-slate-400" title="Simulated P&L after fees and spread on the trades the models would have taken against Kalshi's quotes.">
              after fees · {total != null && total < 0 ? "no edge" : "recording"}
            </span>
          </div>
          <ul className="mt-1 space-y-0.5 text-sm">
            {rows.map((r) => (
              <li key={r.key} className="flex items-baseline justify-between gap-3 tabular-nums">
                <span className="text-slate-200">{r.label}</span>
                <span className="text-slate-400">
                  <span className={r.pnl == null ? "" : r.pnl >= 0 ? "text-emerald-300" : "text-rose-300"}>{money(r.pnl)}</span>
                  {" · "}{r.trades == null ? "—" : r.trades.toLocaleString()} trades · skill {skillText(r.skill)}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Panel>
  );
}

/** Kalshi market data for one coin: not a prediction. */
function CoinCard({ asset, board }: { asset: "BTC" | "ETH"; board: CryptoBoard }) {
  const spot = board.spots[asset];
  const hourly = board.hourly[asset];
  const quarter = board.quarter[asset];
  return (
    <div className="rounded-2xl border border-border/70 bg-card p-5 shadow-sm">
      <div className="flex items-baseline justify-between">
        <h3 className="text-lg font-semibold">{asset}</h3>
        <p className="text-sm tabular-nums text-muted-foreground">Spot {usd(spot)} (Kraken)</p>
      </div>

      <div className="mt-4">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">Hourly ladder · Kalshi</p>
        {hourly == null ? (
          <p className="mt-1 text-sm text-muted-foreground">Unavailable just now.</p>
        ) : hourly.shape === "coin_flip" ? (
          <p className="mt-1 text-sm">
            Coin-flip strike <strong className="tabular-nums">{usd(hourly.coin_flip_strike)}</strong> — implied{" "}
            <strong className="tabular-nums">{hourly.implied_pct}%</strong> at/above it · closes {ctTime(hourly.closes_at)}
            {hourly.one_sided ? " · one-sided quote" : ""}
          </p>
        ) : (
          <p className="mt-1 text-sm">
            The book quotes a step, not a curve: near-certain at/above{" "}
            <strong className="tabular-nums">{usd(hourly.bracket?.[0])}</strong>, near-impossible at/above{" "}
            <strong className="tabular-nums">{usd(hourly.bracket?.[1])}</strong> · closes {ctTime(hourly.closes_at)}
            {spot != null && hourly.bracket && spot >= hourly.bracket[0] && spot < hourly.bracket[1]
              ? " · spot sits inside the step"
              : ""}
          </p>
        )}
      </div>

      <div className="mt-4">
        <p className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">15-minute · Kalshi</p>
        {quarter == null ? (
          <p className="mt-1 text-sm text-muted-foreground">Unavailable just now.</p>
        ) : (
          <p className="mt-1 text-sm">
            <strong className="tabular-nums">{quarter.implied_pct}%</strong> implied at/above{" "}
            <strong className="tabular-nums">{usd(quarter.floor)}</strong> · closes {ctTime(quarter.closes_at)}
            {quarter.one_sided ? " · one-sided quote" : ""}
          </p>
        )}
      </div>
    </div>
  );
}

export default function Crypto() {
  const [watch, setWatch] = useState<Watch | null>(null);
  const [failed, setFailed] = useState(false);
  const [board, setBoard] = useState<CryptoBoard | null>(null);

  const fetchWatch = useCallback(async () => {
    try {
      const data = await getJson<Watch>("/api/crypto/watch");
      // Only update if we got valid data (not unavailable)
      if (data && data.coins && data.stress) {
        setWatch(data);
        setFailed(false);
      } else if (!watch) {
        // Initial load failed with unavailable
        setFailed(true);
      }
      // If unavailable on refetch, keep the last good watch
    } catch {
      // On network error, keep last good watch if we have one
      if (!watch) setFailed(true);
    }
  }, [watch]);

  useEffect(() => {
    fetchWatch();
    getJson<CryptoBoard>("/api/crypto/board").then(setBoard).catch(() => undefined);
    
    // Refetch every 5 minutes
    const interval = setInterval(fetchWatch, 5 * 60 * 1000);
    return () => clearInterval(interval);
  }, [fetchWatch]);

  const live = watch?.coins && watch.stress;
  return (
    <div className="mx-auto max-w-7xl space-y-3 px-4 py-5 md:px-6">
      <header>
        <h1 className="text-2xl font-bold tracking-tight text-white">Crypto</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-400">
          What crypto says about where stocks open, what our models have earned, and the market behind it.
          {watch?.as_of && <span className="text-slate-500"> Read {ctTime(watch.as_of)}, refreshed every 5 minutes.</span>}
        </p>
      </header>

      <div className="grid gap-2 lg:grid-cols-3">
        <OvernightCard o={watch?.overnight} />
        <ModelsVsMarket board={board} />
        <TestedCard />
      </div>

      {failed || (watch && !live) ? (
        <p className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-sm text-slate-400">
          The market signals are unavailable right now. The sources are free public feeds; the next read retries.
        </p>
      ) : !watch ? (
        <p className="text-sm text-slate-400">Reading the market…</p>
      ) : (
        <WatchView watch={watch} />
      )}

      <Panel title="Protocols as companies" full={<CryptoDesk />} fullTitle="The crypto desk">
        <p className="text-sm text-slate-400">
          Networks and protocols read like stocks: price, market cap, fees and revenue, and what a year of fees costs. Open it for the full desk.
        </p>
      </Panel>
    </div>
  );
}
