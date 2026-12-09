import { useState } from "react";
import { Link } from "react-router-dom";

import { FullView } from "@/components/Panel";
import { useApi } from "@/hooks/usePaperPortfolio";
import Ideas from "@/pages/Ideas";
import RangeChart from "@/pages/lab/RangeChart";
import type { ClassificationGrade, FilingRow, BoardRow, LabBoard, RangeStatus } from "@/pages/lab/types";
import { DashCard, Fig, PEEK, PeekRows, Segments, Spark } from "@/pages/portfolio/shared";

const pct = (v: number | null | undefined) => (v == null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}%`);
const tone = (v: number | null | undefined) => (v == null ? "text-slate-400" : v >= 0 ? "text-emerald-300" : "text-rose-300");
const day = (iso: string | null | undefined) =>
  iso ? new Date(iso.length === 10 ? `${iso}T12:00:00Z` : iso).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }) : "—";
const KIND: Record<BoardRow["kind"], string> = { hold: "Hold", timed: "Timed", option: "Option" };
const CHIP: Record<RangeStatus, string> = {
  on_track: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  lagging: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  broken: "border-rose-500/40 bg-rose-500/10 text-rose-300",
  waiting: "border-slate-600 bg-slate-800 text-slate-300",
  pending: "border-sky-500/40 bg-sky-500/10 text-sky-300",
};

function chipText(r: BoardRow, long = false): string {
  switch (r.status) {
    case "on_track": return "On track";
    case "lagging": return r.under_days > 0 ? `Lagging · ${r.under_days}/10d under` : "Lagging";
    case "broken": return `Broken ${r.under_days}/10d`;
    case "waiting": return long ? "Record starts next trading day" : "Starts next day";
    default: return "Range pending";
  }
}

function StatusChip({ row, long = false }: { row: BoardRow; long?: boolean }) {
  return <span className={`rounded border px-1.5 py-0.5 text-[11px] font-semibold ${CHIP[row.status]}`}>{chipText(row, long)}</span>;
}

function needs(r: BoardRow): string {
  switch (r.status) {
    case "broken": return `Under the bottom 5% of its backtest range for ${r.under_days} trading days in a row: it is set to come off its book.`;
    case "lagging": return r.under_days > 0
      ? `${r.under_days} of 10 days under the range's bottom 5%. Ten in a row and it is Broken.`
      : "Below the backtest middle. It is Broken only after 10 days in a row under the bottom 5%.";
    case "on_track": return "At or above the backtest middle. It stays while it is not 10 days under the bottom 5%.";
    case "waiting": return "Record starts next trading day.";
    default: return r.error ? `Not read tonight: ${r.error}. It is retried after the next close.`
      : "Range pending: this idea's run stored no backtest curve.";
  }
}

function RowSpark({ row }: { row: BoardRow }) {
  const n = Math.min(Math.max(row.live.length, 2), 60);
  const data = Array.from({ length: n }, (_, i) => ({ p5: row.cone[i]?.p5 ?? null, p50: row.cone[i]?.p50 ?? null, live: row.live[i] ?? null }));
  return (
    <div className="w-20 shrink-0">
      <Spark data={data} height={22} lines={[{ key: "p5", color: "#334155" }, { key: "p50", color: "#38bdf8", dashed: true, width: 1 },
                                             { key: "live", color: row.status === "broken" ? "#fb7185" : "#34d399" }]} />
    </div>
  );
}

function Detail({ row, onClose }: { row: BoardRow; onClose: () => void }) {
  const { data } = useApi<BoardRow>(`/api/lab/stocks/${row.id}`);
  const daily = data?.daily ?? [];
  const critic = Object.entries(row.critic ?? {}).map(([book, c]) => `${book === "big" ? "$1M" : "Main"}: ${c.recommendation}`).join(" · ");
  return (
    <FullView title={row.label} onClose={onClose}>
      <div className="grid gap-4 lg:grid-cols-3">
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-white">What it is</h3>
          <div className="flex flex-wrap gap-1.5 text-xs">
            <span className="rounded border border-slate-600 px-1.5 py-0.5 text-slate-300">{KIND[row.kind]}</span>
            {row.book.map((b) => <span key={b} className="rounded border border-emerald-500/40 px-1.5 py-0.5 text-emerald-300">{b === "big" ? "$1M book" : "Main book"}</span>)}
            {row.hindsight && <span className="rounded border border-slate-600 bg-slate-800 px-1.5 py-0.5 font-semibold text-slate-300">Hindsight-selected</span>}
          </div>
          <p className="text-xs text-slate-400">On paper since {day(row.since)}. The range comes from the same backtest it was picked on, so its middle is optimistic.</p>
          <Link to={`/ideas/${row.idea_id}`} className="text-xs text-sky-300 underline-offset-2 hover:underline">Full idea record and rule</Link>
        </section>
        <section className="space-y-2 lg:col-span-2">
          <h3 className="text-sm font-semibold text-white">How it's going</h3>
          <RangeChart cone={row.cone} live={row.live} daily={daily} />
          <dl className="grid grid-cols-3 gap-2 sm:grid-cols-5">
            <Fig label="Return" value={pct(row.return_pct)} className={tone(row.return_pct)} />
            <Fig label="vs its benchmark" value={pct(row.vs_bench)} className={tone(row.vs_bench)} />
            <Fig label="vs SPY" value={pct(row.vs_spy)} className={tone(row.vs_spy)} />
            <Fig label="vs QQQ" value={pct(row.vs_qqq)} className={tone(row.vs_qqq)} />
            <Fig label="Claim" value={row.claim ? (row.claim.holds ? "holding" : row.claim.holds === false ? "failing" : "—") : "too early"} />
          </dl>
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-white">What it needs</h3>
          <StatusChip row={row} long />
          <p className="text-xs text-slate-300">{needs(row)}</p>
          {critic && <p className="text-xs text-slate-400">Weekly critic · {critic}</p>}
        </section>
        <section className="lg:col-span-2">
          <div className="max-h-56 overflow-auto">
            <table className="w-full text-xs tabular-nums">
              <thead className="text-left text-slate-500"><tr><th className="py-1">Day</th><th>Idea</th><th>Benchmark</th><th>SPY</th><th>QQQ</th></tr></thead>
              <tbody className="divide-y divide-slate-800 text-slate-300">
                {[...daily].reverse().map((d) => (
                  <tr key={d.day}><td className="py-1">{d.day}</td><td className={tone(d.ret)}>{pct(d.ret * 100)}</td>
                    <td>{pct(d.bench * 100)}</td><td>{pct(d.spy == null ? null : d.spy * 100)}</td><td>{pct(d.qqq == null ? null : d.qqq * 100)}</td></tr>
                ))}
              </tbody>
            </table>
            {daily.length === 0 && <p className="py-2 text-xs text-slate-500">—</p>}
          </div>
        </section>
      </div>
    </FullView>
  );
}

/** Board sorting (Kevin, 2026-12-08). "status" is the server's order: Broken first, then most days under. */
type SortKey = "label" | "kind" | "days" | "return_pct" | "vs_spy" | "vs_qqq" | "status";
type Sort = { key: SortKey; dir: "asc" | "desc" };
const COLS: [SortKey, string][] = [["label", "Idea"], ["kind", "Kind"], ["days", "Days"], ["return_pct", "Return"],
  ["vs_spy", "vs SPY"], ["vs_qqq", "vs QQQ"], ["status", "Status"]];
const TEXT_KEYS: SortKey[] = ["label", "kind", "status"];  // first click A→Z / server order; numbers start best first

function sortRows(rows: BoardRow[], { key, dir }: Sort): BoardRow[] {
  const at = new Map(rows.map((r, i) => [r.id, i]));
  const val = (r: BoardRow): number | string | null =>
    key === "status" ? at.get(r.id)! : key === "label" ? r.label : key === "kind" ? KIND[r.kind] : r[key];
  return [...rows].sort((a, b) => {
    const x = val(a), y = val(b);
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;  // blanks last either way
    const c = typeof x === "string" ? x.localeCompare(String(y)) : x - (y as number);
    return dir === "asc" ? c : -c;
  });
}

const nextSort = (s: Sort, key: SortKey): Sort =>
  s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" } : { key, dir: TEXT_KEYS.includes(key) ? "asc" : "desc" };

function SortHead({ col, label, sort, onSort, as: Tag = "span" }: {
  col: SortKey; label: string; sort: Sort; onSort: (k: SortKey) => void; as?: "span" | "th";
}) {
  const on = sort.key === col;
  return (
    <Tag aria-sort={on ? (sort.dir === "asc" ? "ascending" : "descending") : "none"} className="text-left font-normal">
      <button type="button" onClick={() => onSort(col)} aria-label={`Sort by ${label}`}
              className={`hover:text-white ${on ? "text-slate-200" : ""}`}>
        {label}{on ? (sort.dir === "asc" ? " ▲" : " ▼") : ""}
      </button>
    </Tag>
  );
}

function AllRows({ rows, onOpen, sort, onSort }: {
  rows: BoardRow[]; onOpen: (r: BoardRow) => void; sort: Sort; onSort: (k: SortKey) => void;
}) {
  return (
    <table className="w-full text-xs tabular-nums">
      <thead className="text-left text-slate-500">
        <tr>{COLS.map(([k, l]) => <SortHead key={k} as="th" col={k} label={l} sort={sort} onSort={onSort} />)}</tr>
      </thead>
      <tbody className="divide-y divide-slate-800 text-slate-300">
        {rows.map((r) => (
          <tr key={r.id} aria-label={r.label}>
            <td className="py-1"><button type="button" onClick={() => onOpen(r)} className="text-left text-white hover:underline">{r.label}</button></td>
            <td>{KIND[r.kind]}</td><td>{r.days}</td>
            <td className={tone(r.return_pct)}>{pct(r.return_pct)}</td>
            <td className={tone(r.vs_spy)}>{pct(r.vs_spy)}</td>
            <td className={tone(r.vs_qqq)}>{pct(r.vs_qqq)}</td>
            <td><StatusChip row={r} long /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const BOOKS = ["main", "big"] as const;

function BookGraph() {
  const [book, setBook] = useState<(typeof BOOKS)[number]>("main");
  const { data } = useApi<{ curve?: { t: string; portfolio_pct: number; spy_pct: number; qqq_pct?: number | null }[] }>(`/api/portfolio?book=${book}`);
  const curve = data?.curve ?? [];
  const last = curve[curve.length - 1];
  return (
    <section aria-label="Paper books" className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xs font-medium text-slate-400">Paper book since go-live</h2>
        <div className="flex items-center gap-3 text-xs tabular-nums">
          <span className={tone(last?.portfolio_pct)}>Book {pct(last?.portfolio_pct)}</span>
          <span className="text-slate-400">SPY {pct(last?.spy_pct)}</span>
          <span className="text-violet-300">QQQ {pct(last?.qqq_pct)}</span>
          <Segments<(typeof BOOKS)[number]> label="Book" options={BOOKS} value={book} onChange={setBook} render={(b) => (b === "big" ? "$1M" : "Main")} />
        </div>
      </div>
      <div className="mt-1">
        <Spark data={curve} height={110} grid live={{ key: "portfolio_pct", pulse: false }}
               lines={[{ key: "portfolio_pct", color: "#34d399", width: 2 }, { key: "spy_pct", color: "#94a3b8", dashed: true },
                       { key: "qqq_pct", color: "#a78bfa", dashed: true }]} />
      </div>
    </section>
  );
}

const isGrade = (f: FilingRow): f is ClassificationGrade => "n_graded" in f;

const filingPeek = (f: FilingRow) => isGrade(f)
  ? { key: f.id, label: f.name, aside: `${f.n_graded}/${f.needed}`,
      value: f.spread_20 == null ? "—" : `${pct(f.spread_20)} at 20d`, valueClass: tone(f.spread_20) }
  : { key: f.id, label: f.name, aside: f.n == null ? "—" : `${f.n}/${f.needed}`,
      value: f.score == null ? f.status : f.score.toFixed(2), valueClass: "text-slate-400" };

/** Filing reads in full: each classifier's spread with its band (Muse's, the free model's), then the document trials. */
function FilingDetail({ rows }: { rows: FilingRow[] }) {
  const grades = rows.filter(isGrade);
  return (
    <div className="space-y-3 text-xs">
      {grades.length ? grades.map((g) => (
        <section key={g.id} className="space-y-1">
        <h4 className="font-medium text-slate-300">{g.name}</h4>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 tabular-nums sm:grid-cols-3">
          <dt className="text-slate-500">Graded names</dt><dd>{g.n_graded} of {g.needed}</dd>
          <dt className="text-slate-500">Improved − deteriorated, vs SPY at 20d</dt><dd className={tone(g.spread_20)}>{pct(g.spread_20)}</dd>
          <dt className="text-slate-500">… at 60d</dt><dd className={tone(g.spread_60)}>{pct(g.spread_60)}</dd>
          <dt className="text-slate-500">… vs QQQ at 20d</dt><dd className={tone(g.vs_qqq_20)}>{pct(g.vs_qqq_20)}</dd>
          <dt className="text-slate-500">Band per name (bar {pct(g.pass_bar)})</dt>
          <dd>{g.band ? `${pct(g.band[0])} to ${pct(g.band[1])}` : "—"} · {g.verdict}</dd>
        </dl>
        </section>
      )) : <p className="text-slate-500">No classifications graded yet.</p>}
      <PeekRows empty="" rows={rows.filter((f) => !isGrade(f)).map(filingPeek)} />
      <p className="text-slate-500">Each improved or deteriorated read is graded from the first close after the print. The band reads the
        per-name edge (improved long, deteriorated short) against the bar; it needs 5 print days before it shows.</p>
    </div>
  );
}

const graveRows = (g: LabBoard["graveyard"]) =>
  g.map((x) => ({ key: x.id, label: x.label ?? x.id, aside: x.at ? day(x.at) : undefined, value: x.why, valueClass: "text-slate-500" }));

const trialRows = (trials: LabBoard["trials"]) =>
  trials.map((t) => ({
    key: t.id, label: [t.name, t.source === "muse" ? "Muse" : null, t.stale ? "stale" : null].filter(Boolean).join(" · "), aside: t.n == null ? "—" : `${t.n}/${t.needed}`,
    value: t.score == null ? t.status : `${t.score >= 0 ? "+" : "−"}${Math.abs(t.score).toFixed(2)}`,
    valueClass: t.score == null ? "text-slate-400" : tone(t.score),
  }));

/** The Stocks tab: every stock test on one board (docs/superpowers/specs/2026-12-08-strategy-lab-stocks-design.md). */
export default function StocksTab() {
  const { data: raw, error } = useApi<LabBoard>("/api/lab/stocks");
  const data = raw && Array.isArray(raw.board) ? raw : null;  // a partial or foreign payload reads as not built
  const [open, setOpen] = useState<BoardRow | null>(null);
  const [all, setAll] = useState(false);
  const [ideas, setIdeas] = useState(false);
  const [sort, setSort] = useState<Sort>({ key: "status", dir: "asc" });
  const onSort = (k: SortKey) => setSort((s) => nextSort(s, k));
  const rows = sortRows(data?.board ?? [], sort);
  const c = data?.counts;

  return (
    <div className="space-y-2 sm:space-y-3">
      <BookGraph />
      {(error || raw) && !data && <p className="text-sm text-amber-300">The stock board has not been built yet; it is written after each close.</p>}
      <p className="text-xs text-slate-500">as of {day(data?.data_as_of ?? data?.as_of)}{data?.stale ? " · stale" : ""}</p>
      <div className="grid grid-cols-3 gap-2 sm:gap-3 lg:grid-cols-5">
        <DashCard title="On track" value={c ? String(c.on_track) : "—"} valueClass="text-emerald-300" sub="at or above backtest middle" />
        <DashCard title="Lagging" value={c ? String(c.lagging) : "—"} valueClass="text-amber-300" sub="below the middle" />
        <DashCard title="Broken" value={c ? String(c.broken) : "—"} valueClass={c?.broken ? "text-rose-300" : "text-white"} sub="10 days under the range" />
        <DashCard title="Trials recording" value={c ? String(c.trials_recording) : "—"} sub="graded per trade" />
        <DashCard title="All ideas" value="Open" valueClass="text-slate-300" sub="every idea, tested and removed"
                  detail={<Ideas embedded />} detailTitle="Every idea" />
      </div>

      <section aria-label="Stock ideas on paper" className="rounded-lg border border-slate-800 bg-slate-900/60 p-3">
        <div className="flex items-baseline justify-between gap-2">
          <h2 className="text-xs font-medium text-slate-400">Stock ideas on paper</h2>
          {rows.length > PEEK && (
            <button type="button" onClick={() => setAll(true)} className="text-xs text-sky-300 hover:underline">Show all {rows.length}</button>
          )}
        </div>
        <div className="mt-1 hidden grid-cols-[minmax(0,1fr)_3.5rem_2.5rem_4rem_4rem_4rem_8.5rem_5rem] gap-2 text-[11px] text-slate-500 sm:grid">
          {COLS.map(([k, l]) => <SortHead key={k} col={k} label={l} sort={sort} onSort={onSort} />)}<span>Range</span>
        </div>
        <ul className="divide-y divide-slate-800/70 text-xs tabular-nums">
          {rows.slice(0, PEEK).map((r) => (
            <li key={r.id} className="relative grid grid-cols-[minmax(0,1fr)_auto_5rem] items-center gap-2 py-1.5 sm:grid-cols-[minmax(0,1fr)_3.5rem_2.5rem_4rem_4rem_4rem_8.5rem_5rem]">
              <button type="button" onClick={() => setOpen(r)} aria-label={`Open ${r.label}`}
                      className="min-w-0 truncate text-left font-medium text-slate-200 after:absolute after:inset-0 hover:underline">{r.label}</button>
              <span className="hidden text-slate-400 sm:block">{KIND[r.kind]}</span>
              <span className="hidden sm:block">{r.days}</span>
              <span className={`hidden sm:block ${tone(r.return_pct)}`}>{pct(r.return_pct)}</span>
              <span className={`hidden sm:block ${tone(r.vs_spy)}`}>{pct(r.vs_spy)}</span>
              <span className={`hidden sm:block ${tone(r.vs_qqq)}`}>{pct(r.vs_qqq)}</span>
              <span><StatusChip row={r} /></span>
              <RowSpark row={r} />
            </li>
          ))}
        </ul>
        {data && rows.length === 0 && <p className="text-xs text-slate-500">Nothing on a paper book.</p>}
      </section>

      <div className="grid gap-2 sm:grid-cols-3 sm:gap-3">
        <DashCard title="Trials"
                  detail={<PeekRows empty="No stock trials." rows={trialRows(data?.trials ?? [])} />}>
          <PeekRows empty="No stock trials." rows={trialRows((data?.trials ?? []).slice(0, PEEK))} />
        </DashCard>
        <DashCard title="Filing reads"
                  detail={<FilingDetail rows={data?.filings ?? []} />}>
          <PeekRows empty="No filing reads graded yet." rows={(data?.filings ?? []).slice(0, PEEK).map(filingPeek)} />
        </DashCard>
        <DashCard title="Graveyard" meta={String(data?.graveyard?.length ?? "—")}
                  detail={<PeekRows empty="Nothing removed." rows={graveRows(data?.graveyard ?? [])} />}>
          <PeekRows empty="Nothing removed." rows={graveRows((data?.graveyard ?? []).slice(0, PEEK))} />
        </DashCard>
      </div>

      {all && (
        <FullView title="Stock ideas on paper" onClose={() => setAll(false)}>
          <AllRows rows={rows} onOpen={(r) => setOpen(r)} sort={sort} onSort={onSort} />
        </FullView>
      )}
      {open && <Detail row={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
