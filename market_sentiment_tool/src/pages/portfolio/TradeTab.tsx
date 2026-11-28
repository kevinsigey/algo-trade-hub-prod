import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";

import { ApiError } from "@/lib/workshop";
import { ctDateTime } from "@/lib/format";
import { useApi } from "@/hooks/usePaperPortfolio";
import {
  contractLabel,
  fmtPct,
  fmtUsd,
  orderDetailLabel,
  orderLabel,
  tone,
  type ActivityOrder,
  type ActivityPayload,
  type ClosedPayload,
  type ManualAction,
} from "@/lib/paperPortfolio";
import WorkingOrdersAndResults from "@/pages/ClosedTrades";
import { adminCall, DashCard, FilterBox, MiniBars, PEEK, PeekRows, pollWhileVisible, price, REFRESH_MS, Segments } from "./shared";

/** Tab 3: Trade as a dashboard (Kevin, 2026-11-13). The order ticket sits
 * open across the top (signed-in only); the hand-offs, staged orders,
 * recent orders and closed trades are cards with a count and the top rows,
 * each opening to its full sortable, filterable list. */

export default function TradeTab({ book }: { book: string }) {
  return (
    <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-4">
      <OrderForm book={book} />
      <ManualActions book={book} />
      <StagedOrders book={book} />
      <OrdersBox book={book} />
      <ClosedTradesBox book={book} />
      <WorkingOrdersAndResults book={book} />
    </div>
  );
}

const shortTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" }) : "—";

/** Sortable table headers for the Trade lists, the BookTab pattern
 * (Claude's #514 review): click to sort, click again to reverse; unknown
 * values stay last in both directions. */
type SortState<K extends string> = { key: K; desc: boolean };

function compareVals(x: number | string | null | undefined, y: number | string | null | undefined): number {
  if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
  return typeof x === "string" ? x.localeCompare(String(y)) : Number(x) - Number(y);
}

function sortRows<T, K extends string>(rows: T[], sort: SortState<K> | null,
                                       read: (row: T, key: K) => number | string | null | undefined): T[] {
  if (!sort) return rows;
  return [...rows].sort((a, b) => {
    const x = read(a, sort.key), y = read(b, sort.key);
    const base = compareVals(x, y);
    // compareVals places nulls last; flip only a real value comparison.
    return sort.desc && x != null && y != null ? -base : base;
  });
}

function SortHead<K extends string>({ label, sortKey, sort, onSort, align = "left" }: {
  label: string; sortKey: K; sort: SortState<K> | null;
  onSort: (key: K) => void; align?: "left" | "right";
}) {
  const active = sort?.key === sortKey;
  return (
    <th scope="col" aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"}
        className={`py-1 pr-3 font-medium ${align === "right" ? "text-right" : ""}`}>
      <button type="button" onClick={() => onSort(sortKey)}
              className="inline-flex items-center gap-0.5 rounded hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400">
        {label}
        {active && (sort.desc ? <ArrowDown className="h-3 w-3" aria-hidden="true" /> : <ArrowUp className="h-3 w-3" aria-hidden="true" />)}
      </button>
    </th>
  );
}

function nextSort<K extends string>(sort: SortState<K> | null, key: K): SortState<K> {
  return { key, desc: sort?.key === key ? !sort.desc : true };
}

/** Every closed trade on this book, newest exit first — the full list the
 * spec puts under the ticket (the Performance tab carries the same list
 * with its range stats; here it is the complete record). */
type ClosedSortKey = "exited_at" | "symbol" | "idea" | "qty" | "entry" | "exit" | "return" | "held" | "pnl";
const CLOSED_READERS: Record<ClosedSortKey, (t: ClosedPayload["trades"][number]) => number | string | null> = {
  exited_at: (t) => t.exited_at, symbol: (t) => t.symbol, idea: (t) => t.idea,
  qty: (t) => t.qty, entry: (t) => t.entry_price, exit: (t) => t.exit_price,
  return: (t) => t.return_pct, held: (t) => t.held_days, pnl: (t) => t.pnl,
};

function ClosedTradesBox({ book }: { book: string }) {
  const { data, error, loading, stale } = useApi<ClosedPayload>(`/api/portfolio/closed?book=${book}`, REFRESH_MS);
  const raw = useMemo(() => (Array.isArray(data?.trades) ? data.trades : []), [data]);
  const newest = useMemo(() => sortRows(raw, { key: "exited_at", desc: true }, (t, k: ClosedSortKey) => CLOSED_READERS[k](t)), [raw]);
  const total = raw.length ? raw.reduce((a, t) => a + t.pnl, 0) : null;
  const byExit = useMemo(() => [...newest].reverse(), [newest]);
  // A failed first read is "unavailable", never an empty list under a
  // 0 count; a failed refresh keeps the last good rows, marked stale
  // (CodeRabbit, PR #514).
  const unreadable = data == null && error != null;
  return (
    <DashCard title="Closed trades" value={unreadable || (loading && raw.length === 0) ? "—" : raw.length}
              meta={raw.length > 0 ? <span className={tone(total)}>{fmtUsd(total, { signed: true })}</span> : undefined}
              detail={raw.length > 0 ? <ClosedTable trades={raw} /> : undefined} detailTitle={`Closed trades · ${raw.length}`}>
      {stale && data != null ? <p className="mb-1 text-xs text-amber-300/80">Last good read — refresh failed</p> : null}
      {loading && raw.length === 0 ? (
        <p className="text-xs text-slate-500">Reading…</p>
      ) : unreadable ? (
        <p className="text-xs text-slate-400">Couldn&apos;t read closed trades — retrying.</p>
      ) : raw.length === 0 ? (
        <p className="text-xs text-slate-500">No closed trades yet.</p>
      ) : (
        <>
          <MiniBars data={byExit} valueKey="pnl" height={32} />
          <PeekRows rows={newest.slice(0, PEEK).map((t, i) => ({
            key: `${t.symbol}-${t.exited_at}-${i}`, label: t.symbol, aside: shortTime(t.exited_at),
            value: fmtUsd(t.pnl, { signed: true }), valueClass: tone(t.pnl),
          }))} />
        </>
      )}
    </DashCard>
  );
}

function ClosedTable({ trades: all }: { trades: ClosedPayload["trades"] }) {
  const [sort, setSort] = useState<SortState<ClosedSortKey> | null>({ key: "exited_at", desc: true });
  const [q, setQ] = useState("");
  const trades = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const rows = all.filter((t) => !needle || `${t.symbol} ${t.idea ?? ""}`.toLowerCase().includes(needle));
    return sortRows(rows, sort, (t, k) => CLOSED_READERS[k](t));
  }, [all, sort, q]);
  const total = all.reduce((a, t) => a + t.pnl, 0);
  const head = (key: ClosedSortKey, label: string, align: "left" | "right" = "left") => (
    <SortHead label={label} sortKey={key} sort={sort} align={align}
              onSort={(k) => setSort((s) => nextSort(s, k))} />
  );
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-3">
        <FilterBox value={q} onChange={setQ} label="Filter closed trades" />
        <span className="text-xs tabular-nums text-slate-400">Total <span className={tone(total)}>{fmtUsd(total, { signed: true })}</span></span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[42rem] text-left text-xs tabular-nums">
          <thead className="text-slate-400">
            <tr>
              {head("exited_at", "Exit")}{head("symbol", "Symbol")}{head("idea", "Idea")}
              {head("qty", "Qty", "right")}{head("entry", "Entry", "right")}{head("exit", "Exit price", "right")}
              {head("return", "Return", "right")}{head("held", "Held", "right")}{head("pnl", "P&L", "right")}
            </tr>
          </thead>
          <tbody>
            {trades.map((t, i) => (
              <tr key={`${t.symbol}-${t.exited_at}-${i}`} className="border-t border-slate-800/80 text-slate-200">
                <td className="whitespace-nowrap py-1.5 pr-3 text-slate-400">{ctDateTime(t.exited_at)}</td>
                <td className="py-1.5 pr-3 font-semibold text-white">{t.symbol}</td>
                <td className="max-w-[14rem] truncate py-1.5 pr-3 text-slate-400">{t.idea ?? "—"}</td>
                <td className="py-1.5 pr-3 text-right">{t.qty}</td>
                <td className="py-1.5 pr-3 text-right">{price(t.entry_price)}</td>
                <td className="py-1.5 pr-3 text-right">{price(t.exit_price)}</td>
                <td className="py-1.5 pr-3 text-right">{fmtPct(t.return_pct)}</td>
                <td className="py-1.5 pr-3 text-right">{t.held_days}d</td>
                <td className={`py-1.5 text-right font-medium ${t.pnl >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{fmtUsd(t.pnl, { signed: true })}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Needs your hand: the auto-trader's hand-offs for this book (Kevin, 2026-11-02) --
 * option legs it would not price or size alone. Signed-in only, like the order form:
 * a visitor's read 401s and the box simply never appears. Done/Dismiss are Kevin's
 * clicks; the runner never resolves its own hand-offs. */
export function ManualActions({ book }: { book: string }) {
  const [actions, setActions] = useState<ManualAction[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    let started = false;
    let stopLoad: (() => void) | undefined;
    let stopCheck: (() => void) | undefined;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const load = () => {
      adminCall<{ actions: ManualAction[] }>(`/api/portfolio/manual-actions?book=${book}`)
        .then((body) => {
          if (!cancelled) {
            setActions(Array.isArray(body.actions) ? body.actions : []);
            setFailed(false);
          }
        })
        .catch((err) => {
          // A failed read shows as one rather than as an empty queue.
          if (!cancelled && !(err instanceof ApiError && (err.status === 401 || err.status === 403))) {
            setFailed(true);
          }
        });
    };
    const start = () => {
      if (cancelled || started) return;
      started = true;
      setCheckFailed(false);
      stopCheck?.();
      stopCheck = undefined;
      load();
      stopLoad = pollWhileVisible(load);
    };
    // Signed-in only, gated on /api/admin/me like the order form: a
    // visitor must not poll the admin endpoint into a 401 every 30 s
    // (Claude's #514 review). A 401/403 ends it there. A transient
    // failure (network, 5xx) shows as a failed read and retries --
    // twice quickly, then on the refresh cycle -- instead of leaving
    // the queue dark until a remount (CodeRabbit, PR #514).
    let attempts = 0;
    const check = () => {
      adminCall<{ email: string }>("/api/admin/me")
        .then(start)
        .catch((err) => {
          if (cancelled) return;
          if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
            // Signed out -- including a session that lapsed after
            // transient failures already started the retry poller:
            // stop polling and clear the failed-read state, so a
            // visitor neither polls a 401 every 30 s nor keeps the
            // warning box (CodeRabbit, on merged #514).
            stopCheck?.();
            stopCheck = undefined;
            setCheckFailed(false);
            return;
          }
          setCheckFailed(true);
          attempts += 1;
          if (attempts <= 2) {
            retryTimer = setTimeout(check, 1000);
          } else if (!stopCheck) {
            stopCheck = pollWhileVisible(check);
          }
        });
    };
    check();
    return () => {
      cancelled = true;
      stopLoad?.();
      stopCheck?.();
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [book]);

  if (actions === null) {
    return failed || checkFailed ? (
      <DashCard title="Needs your hand" className="border-amber-500/40">
        <p className="text-xs text-slate-400">Couldn&apos;t read the hand-off list — retrying.</p>
      </DashCard>
    ) : null;
  }
  if (actions.length === 0) return null;

  async function resolve(id: number, state: "done" | "dismissed") {
    try {
      await adminCall(`/api/portfolio/manual-actions/${id}/resolve`, {
        method: "POST", body: JSON.stringify({ state }),
      });
      setActions((prev) => (prev ?? []).filter((a) => a.id !== id));
    } catch { /* the row stays; Kevin can retry */ }
  }

  const item = (a: ManualAction, full: boolean) => (
    <li key={a.id} className={full ? "rounded-lg border border-slate-800 p-3" : "py-1"}>
      <div className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 truncate text-xs font-medium text-white">
          {a.idea_title ?? (a.idea_id ? `Idea ${a.idea_id}` : "Auto-trader")}
          {a.symbol ? <span className="ml-2 text-slate-400">{a.symbol}</span> : null}
        </span>
        <span className="shrink-0 text-[11px] text-slate-500">{a.created_at.slice(0, 10)}</span>
      </div>
      <p className={`mt-0.5 text-xs text-slate-300 ${full ? "" : "line-clamp-1"}`} title={a.detail}>{a.detail}</p>
      <div className="relative z-10 mt-1 flex gap-2">
        <button type="button" onClick={() => resolve(a.id, "done")}
          className="rounded-md border border-emerald-500/40 px-2 py-0.5 text-xs font-medium text-emerald-300 hover:bg-emerald-500/10">
          Done
        </button>
        <button type="button" onClick={() => resolve(a.id, "dismissed")}
          className="rounded-md border border-slate-700 px-2 py-0.5 text-xs text-slate-300 hover:bg-slate-900">
          Dismiss
        </button>
      </div>
    </li>
  );

  return (
    <DashCard title="Needs your hand" className="border-amber-500/40" value={actions.length} valueClass="text-amber-300"
              hint="The auto-trader stopped on these instead of guessing"
              detail={<ul className="space-y-3">{actions.map((a) => item(a, true))}</ul>}>
      <ul className="divide-y divide-slate-800/70">{actions.slice(0, 3).map((a) => item(a, false))}</ul>
    </DashCard>
  );
}

type OpenOrder = {
  alpaca_order_id: string | null; client_order_id: string | null; symbol: string | null;
  side: string | null; type: string | null; time_in_force: string | null;
  qty: number | null; filled_qty: number | null; limit_price: number | null;
  stop_price: number | null; trail_percent?: number | null; trail_price?: number | null;
  trailing_stop_price?: number | null;
  status: string | null; submitted_at: string | null;
};

/**
 * Staged orders: everything resting on the paper account right now -- the staged
 * opening-auction entries, the protective stops, anything placed in the Alpaca app --
 * read from the broker, not from the hub's own records. Signed-in only, like the
 * order form: /api/admin/me gates it, and a failed read simply shows nothing.
 */
/** Needs your hand: the auto-trader's hand-offs for this book (Kevin, 2026-11-02) --
 * option legs it would not price or size alone. Signed-in only, like the order form:
 * a visitor's read 401s and the box simply never appears. Done/Dismiss are Kevin's
 * clicks; the runner never resolves its own hand-offs. */
type StagedSortKey = "symbol" | "side" | "type" | "qty" | "price" | "tif" | "status";
const STAGED_READERS: Record<StagedSortKey, (o: OpenOrder) => number | string | null> = {
  symbol: (o) => o.symbol, side: (o) => o.side, type: (o) => o.type, qty: (o) => o.qty,
  price: (o) => o.stop_price ?? o.limit_price ?? o.trailing_stop_price ?? null, tif: (o) => o.time_in_force, status: (o) => o.status,
};

function StagedOrders({ book }: { book: string }) {
  const [orders, setOrders] = useState<OpenOrder[] | null>(null);
  const [sort, setSort] = useState<SortState<StagedSortKey> | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const loadRef = useRef<() => void>(() => undefined);
  // Ids cancelled from this panel: a poll response that started before the
  // cancel (or a broker read that still lags it) must never resurrect the row.
  const cancelledIdsRef = useRef<Set<string>>(new Set());
  const sortedOrders = useMemo(
    () => (orders === null ? null : sortRows(orders, sort, (o, k) => STAGED_READERS[k](o))),
    [orders, sort]);

  useEffect(() => {
    let cancelled = false;
    cancelledIdsRef.current = new Set();
    const load = () => {
      adminCall<{ email: string }>("/api/admin/me")
        .then(() => adminCall<{ orders: OpenOrder[] }>(`/api/portfolio/open-orders?book=${book}`))
        .then((body) => {
          if (cancelled) return;
          const rows = Array.isArray(body.orders) ? body.orders : [];
          setOrders(rows.filter((x) => !x.alpaca_order_id || !cancelledIdsRef.current.has(x.alpaca_order_id)));
        })
        .catch(() => undefined); // a failed refresh keeps the last read
    };
    loadRef.current = load;
    load();
    const stop = pollWhileVisible(load);
    return () => { cancelled = true; stop(); };
  }, [book]);

  /** Cancel one resting order at the broker (Kevin, 2026-11-23): two clicks --
   * the first arms the row, the second sends it -- then the row leaves the list
   * at once and the poll re-reads the broker's own record. */
  const cancelOrder = async (o: OpenOrder) => {
    const id = o.alpaca_order_id;
    if (!id || busyId) return; // one cancel in flight at a time
    setBusyId(id);
    setCancelError(null);
    try {
      await adminCall(`/api/portfolio/orders/${encodeURIComponent(id)}?book=${book}`, { method: "DELETE" });
      cancelledIdsRef.current.add(id);
      setConfirmId(null);
      setOrders((cur) => (cur ?? []).filter((x) => x.alpaca_order_id !== id));
      loadRef.current();
    } catch (e) {
      setCancelError(e instanceof Error ? e.message : "Cancel failed");
    } finally {
      setBusyId(null);
    }
  };

  if (orders === null || sortedOrders === null) return null;
  const price = (o: OpenOrder) => o.stop_price ?? o.limit_price ?? o.trailing_stop_price ?? null;
  // What the Price cell says (issue #623): a stop-limit names both prices, and
  // a trailing stop shows the stop it would trigger at now, with its trail.
  const priceCell = (o: OpenOrder) => {
    if (o.type === "trailing_stop") {
      const trail = o.trail_percent != null ? `trail ${o.trail_percent}%`
        : o.trail_price != null ? `trail $${o.trail_price.toFixed(2)}` : "trailing";
      return (
        <>
          {o.trailing_stop_price != null ? `≈ $${o.trailing_stop_price.toFixed(2)}` : "—"}
          <span className="block text-[10px] text-slate-500">{trail}</span>
        </>
      );
    }
    if (o.type === "stop_limit" && o.stop_price != null && o.limit_price != null) {
      return (
        <>
          ${o.stop_price.toFixed(2)}
          <span className="block text-[10px] text-slate-500">limit ${o.limit_price.toFixed(2)}</span>
        </>
      );
    }
    const p = price(o);
    return p != null ? `$${p.toFixed(2)}` : "—";
  };
  const head = (key: StagedSortKey, label: string) => (
    <SortHead label={label} sortKey={key} sort={sort}
              onSort={(k) => setSort((s) => nextSort(s, k))} />
  );
  const table = (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[36rem] text-left text-xs">
        <thead>
          <tr className="text-[11px] text-slate-500">
            {head("symbol", "Symbol")}{head("side", "Side")}
            {head("type", "Type")}{head("qty", "Qty")}
            {head("price", "Price")}{head("tif", "TIF")}
            {head("status", "Status")}
            <th className="py-1 pl-3 text-right font-normal"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          {sortedOrders.map((o) => (
            <tr key={o.alpaca_order_id ?? o.client_order_id ?? `${o.symbol}-${o.submitted_at}`} className="border-t border-slate-800 text-slate-200">
              <td className="py-1.5 pr-3 font-medium text-white">{o.symbol}</td>
              <td className="py-1.5 pr-3">{o.side}</td>
              <td className="py-1.5 pr-3">{o.type}</td>
              <td className="py-1.5 pr-3 tabular-nums">{o.filled_qty ? `${o.filled_qty}/` : ""}{o.qty}</td>
              <td className="py-1.5 pr-3 tabular-nums">{priceCell(o)}</td>
              <td className="py-1.5 pr-3">{o.time_in_force}</td>
              <td className="py-1.5">{o.status}</td>
              <td className="whitespace-nowrap py-1.5 pl-3 text-right">
                {o.alpaca_order_id == null ? "—" : confirmId === o.alpaca_order_id ? (
                  <>
                    <button type="button" disabled={busyId !== null}
                            onClick={() => void cancelOrder(o)}
                            className="rounded border border-rose-800 px-2 py-0.5 text-[11px] text-rose-300 hover:bg-rose-950 disabled:opacity-50">
                      {busyId === o.alpaca_order_id ? "Cancelling…" : "Confirm cancel"}
                    </button>
                    <button type="button" disabled={busyId !== null} onClick={() => setConfirmId(null)}
                            className="ml-1.5 rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300 hover:bg-slate-800 disabled:opacity-50">
                      Keep
                    </button>
                  </>
                ) : (
                  <button type="button" disabled={busyId !== null} onClick={() => { setConfirmId(o.alpaca_order_id); setCancelError(null); }}
                          className="rounded border border-slate-700 px-2 py-0.5 text-[11px] text-slate-300 hover:border-rose-800 hover:text-rose-300 disabled:opacity-50">
                    Cancel
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {cancelError && <p className="mt-2 text-rose-400">Cancel failed: {cancelError}</p>}
    </div>
  );
  return (
    <DashCard title="Staged orders" value={orders.length} hint="Resting on the broker now: staged entries, protective stops, app orders"
              detail={orders.length ? table : undefined} detailTitle={`Staged orders · ${orders.length}`}>
      <PeekRows empty="Nothing resting" rows={orders.slice(0, PEEK).map((o, i) => ({
        key: o.alpaca_order_id ?? o.client_order_id ?? `${o.symbol}-${i}`,
        label: o.symbol ?? "—", aside: `${o.side ?? ""} ${o.type ?? ""} ${o.qty ?? "—"} · ${o.time_in_force ?? ""}`,
        value: price(o) != null ? fmtUsd(price(o)) : "—",
      }))} />
    </DashCard>
  );
}

const STATUS_TONE: Record<string, string> = {
  filled: "text-emerald-400", expired: "text-rose-400", rejected: "text-rose-400", canceled: "text-slate-400",
};
type RecentSortKey = "sent" | "order" | "filled" | "avg" | "status" | "from";
const RECENT_READERS: Record<RecentSortKey, (o: ActivityOrder) => number | string | null> = {
  sent: (o) => o.submitted_at, order: (o) => o.symbol, filled: (o) => o.filled_qty,
  avg: (o) => o.filled_avg_price, status: (o) => o.status, from: (o) => o.source,
};

/** What the broker did with recent orders: an order the hub sent can still expire unfilled. */
function OrdersBox({ book }: { book: string }) {
  const { data, loading } = useApi<ActivityPayload>(`/api/portfolio/activity?book=${book}`, REFRESH_MS);
  // On a broker-read failure the endpoint answers 200 with state "stale"
  // and an empty list; that must not blank orders already on screen.
  const [lastGood, setLastGood] = useState<ActivityOrder[]>([]);
  useEffect(() => {
    if (data && data.state !== "stale" && Array.isArray(data.recent)) setLastGood(data.recent);
  }, [data]);
  const staleNow = data?.state === "stale";
  const raw: ActivityOrder[] = staleNow ? lastGood : (Array.isArray(data?.recent) ? data.recent : []);
  const newestFirst = useMemo(() => sortRows(raw, { key: "sent", desc: true }, (o, k: RecentSortKey) => RECENT_READERS[k](o)), [raw]);
  return (
    <DashCard title="Recent orders" className="md:col-span-2" value={loading && raw.length === 0 ? "—" : raw.length}
              meta={raw.length > 0 ? (
                <span>
                  {staleNow && <span className="mr-2 text-amber-300">stale</span>}
                  <span className="text-emerald-400">{raw.filter((o) => o.status === "filled").length} filled</span>
                  {" · "}{raw.filter((o) => o.status !== "filled").length} other
                </span>
              ) : undefined}
              detail={raw.length > 0 ? <OrdersTable orders={raw} book={book} stale={staleNow} /> : undefined}
              detailTitle={`Recent orders · ${raw.length}`}>
      {loading && raw.length === 0 ? (
        <p className="text-xs text-slate-500">Reading…</p>
      ) : raw.length === 0 ? (
        <p className="text-xs text-slate-500">{staleNow ? "Orders unavailable — broker read failed." : "No orders yet."}</p>
      ) : (
        <PeekRows rows={newestFirst.slice(0, PEEK).map((o, i) => ({
          key: `${o.symbol}-${o.submitted_at}-${i}`,
          label: o.legs && o.legs.length > 0 ? orderDetailLabel(o) : `${o.side} ${orderLabel(o)}`,
          aside: shortTime(o.submitted_at), value: o.status, valueClass: STATUS_TONE[o.status] ?? "text-amber-300",
        }))} />
      )}
    </DashCard>
  );
}

const ORDER_FILTERS = ["all", "filled", "open", "expired", "canceled", "rejected"] as const;
type OrderFilter = (typeof ORDER_FILTERS)[number];
const DONE_STATES = new Set(["filled", "expired", "canceled", "rejected"]);

function OrdersTable({ orders, book, stale }: { orders: ActivityOrder[]; book: string; stale: boolean }) {
  const [sort, setSort] = useState<SortState<RecentSortKey> | null>({ key: "sent", desc: true });
  const [filter, setFilter] = useState<OrderFilter>("all");
  const [q, setQ] = useState("");
  const list = useMemo(() => {
    const needle = q.trim().toUpperCase();
    const rows = orders.filter((o) => (filter === "all" || (filter === "open" ? !DONE_STATES.has(o.status) : o.status === filter))
      && (!needle || orderDetailLabel(o).toUpperCase().includes(needle) || (o.symbol ?? "").toUpperCase().includes(needle)));
    return sortRows(rows, sort, (o, k) => RECENT_READERS[k](o));
  }, [orders, sort, filter, q]);
  const head = (key: RecentSortKey, label: string, align: "left" | "right" = "left") => (
    <SortHead label={label} sortKey={key} sort={sort} align={align}
              onSort={(k) => setSort((s) => nextSort(s, k))} />
  );
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-3">
        <FilterBox value={q} onChange={setQ} label="Filter orders" />
        <Segments<OrderFilter> label="Order status" options={ORDER_FILTERS} value={filter} onChange={setFilter}
                  render={(f) => f[0].toUpperCase() + f.slice(1)} />
        {stale && <span className="text-xs text-amber-300">stale — broker read failed</span>}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[38rem] text-left text-xs tabular-nums">
          <thead className="text-slate-400">
            <tr>
              {head("sent", "Sent")}{head("order", "Order")}{head("filled", "Filled", "right")}
              {head("avg", "Avg price", "right")}{head("status", "Status")}{head("from", "From")}
            </tr>
          </thead>
          <tbody>
            {list.map((o, i) => (
              <tr key={`${o.symbol}-${o.submitted_at}-${i}`} className="border-t border-slate-800/80 text-slate-200">
                <td className="whitespace-nowrap py-1.5 pr-3 text-slate-400">{o.submitted_at ? ctDateTime(o.submitted_at) : "—"}</td>
                <td className="whitespace-nowrap py-1.5 pr-3">{o.legs && o.legs.length > 0
                  ? <span className="font-semibold text-white">{orderDetailLabel(o)}</span>
                  : <>{o.side} <span className="font-semibold text-white">{orderLabel(o)}</span></>} <span className="text-slate-400">{o.type} · {o.time_in_force}</span></td>
                <td className="py-1.5 pr-3 text-right">{o.filled_qty ?? "—"}/{o.qty ?? "—"}</td>
                <td className="py-1.5 pr-3 text-right">{price(o.filled_avg_price)}</td>
                <td className={`py-1.5 pr-3 ${STATUS_TONE[o.status] ?? "text-amber-300"}`}>{o.status}</td>
                <td className="max-w-[12rem] truncate py-1.5 text-slate-400" title={o.source}>{o.source}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

const inputCls = "rounded-md border border-slate-700 bg-slate-900 px-2 py-1.5 text-sm text-white";
const labelCls = "flex flex-col gap-1 text-xs text-slate-400";

type ComboLegState = { symbol: string; side: string; qty: string; intent: string };

const OCC_INPUT = /^[A-Z]{1,6}\d{6}[CP]\d{8}$/;

function cleanOcc(raw: string): string {
  return raw.trim().toUpperCase().replace(/\s+/g, "");
}

function intentFor(side: string, intent: string): string {
  return `${side}_to_${intent}`;
}

const kindBtnCls = (active: boolean) =>
  `rounded-md px-3 py-1.5 text-sm font-semibold ${active
    ? "bg-slate-700 text-white"
    : "border border-slate-700 bg-slate-900 text-slate-400"}`;

function OrderForm({ book }: { book: string }) {
  const [signedIn, setSignedIn] = useState(false);
  const [ideas, setIdeas] = useState<{ id: number; title: string }[]>([]);
  const [symbol, setSymbol] = useState("");
  const [qty, setQty] = useState("1");
  const [side, setSide] = useState("buy");
  const [orderType, setOrderType] = useState("market");
  const [limitPrice, setLimitPrice] = useState("");
  const [stopPrice, setStopPrice] = useState("");
  const [trailMode, setTrailMode] = useState("percent");
  const [trailValue, setTrailValue] = useState("");
  const [tif, setTif] = useState("day");
  const [intent, setIntent] = useState("open");
  const [kind, setKind] = useState("single");
  const [comboLegs, setComboLegs] = useState<ComboLegState[]>([
    { symbol: "", side: "buy", qty: "1", intent: "open" },
    { symbol: "", side: "sell", qty: "1", intent: "open" },
  ]);
  const [netLimit, setNetLimit] = useState("");
  const [ideaId, setIdeaId] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    // Signed-in only: /api/admin/me 401s for a visitor, and the form simply never appears.
    adminCall<{ email: string }>("/api/admin/me")
      .then(() => {
        if (cancelled) return;
        setSignedIn(true);
        adminCall<{ id: number; title: string }[]>("/api/workshop/ideas")
          .then((rows) => { if (!cancelled) setIdeas(Array.isArray(rows) ? rows : []); })
          .catch(() => undefined);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const cleaned = cleanOcc(symbol);
  const isOcc = OCC_INPUT.test(cleaned);
  // Stop types are shares-only: when the symbol turns out to be a contract,
  // a stop-family selection would otherwise ride into an option order with
  // neither price set. Fall back to a plain market order -- and reset the
  // time in force with it: a GTC chosen for the stop is not valid on a market
  // order, and it would still be in state when the symbol becomes a share
  // again (CodeRabbit, #624 re-review).
  useEffect(() => {
    if (isOcc && (orderType === "stop" || orderType === "stop_limit" || orderType === "trailing_stop")) {
      setOrderType("market");
      setTif("day");
    }
  }, [isOcc, orderType]);

  if (!signedIn) return null;

  const contractText = isOcc ? contractLabel(cleaned) : null;
  const comboReady = comboLegs.every((l) => OCC_INPUT.test(cleanOcc(l.symbol))) && netLimit.trim() !== "";
  const canPlace = kind === "combo" ? comboReady : Boolean(symbol.trim());

  function setLeg(i: number, patch: Partial<ComboLegState>) {
    setComboLegs((legs) => legs.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  }

  async function place() {
    setBusy(true);
    setNote(null);
    setError(null);
    try {
      let body: Record<string, unknown>;
      let summary: string;
      if (kind === "combo") {
        body = {
          legs: comboLegs.map((l) => ({
            symbol: cleanOcc(l.symbol), side: l.side, qty: Number(l.qty),
            position_intent: intentFor(l.side, l.intent),
          })),
          order_type: "limit", limit_price: Number(netLimit), time_in_force: "day",
        };
        summary = `combo of ${comboLegs.length} legs`;
      } else if (isOcc) {
        // An option is a day order with an explicit open/close intent; the API
        // refuses opg/cls on options rather than downgrading them, so the form
        // never offers them for a contract.
        body = {
          symbol: cleaned, qty: Number(qty), side, order_type: orderType, time_in_force: "day",
          position_intent: intentFor(side, intent),
        };
        if (orderType === "limit") body.limit_price = Number(limitPrice);
        summary = `${side} ${qty} ${cleaned}`;
      } else {
        body = {
          symbol: symbol.trim().toUpperCase(), qty: Number(qty), side, order_type: orderType, time_in_force: tif,
        };
        if (orderType === "limit") body.limit_price = Number(limitPrice);
        if (orderType === "stop") body.stop_price = Number(stopPrice);
        if (orderType === "stop_limit") {
          body.stop_price = Number(stopPrice);
          body.limit_price = Number(limitPrice);
        }
        if (orderType === "trailing_stop") {
          if (trailMode === "percent") body.trail_percent = Number(trailValue);
          else body.trail_price = Number(trailValue);
        }
        summary = `${side} ${qty} ${body.symbol as string}`;
      }
      if (ideaId) body.idea_id = Number(ideaId);
      body.book = book;
      const placed = await adminCall<{ client_order_id: string }>("/api/portfolio/orders", {
        method: "POST", body: JSON.stringify(body),
      });
      setNote(`Order sent: ${summary} (${placed.client_order_id})`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Order failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <DashCard title="Place an order by hand" className="md:col-span-2 xl:col-span-4"
              meta={<span title="Paper account. Tag an idea and the order lands in its log. Paste an OCC contract (e.g. SPY261113P00570000) for an option; every short leg must be covered.">Paper · stops included</span>}>
      <div className="flex gap-2" role="group" aria-label="Order kind">
        <button type="button" onClick={() => setKind("single")} className={kindBtnCls(kind === "single")}>Single</button>
        <button type="button" onClick={() => setKind("combo")} className={kindBtnCls(kind === "combo")}>Combo (spread)</button>
      </div>
      {kind === "single" ? (
      <div className="mt-2 flex flex-wrap items-end gap-3">
        <label className={labelCls}>Symbol
          <input aria-label="Symbol" className={inputCls} value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="XLE" />
        </label>
        <label className={labelCls}>{isOcc ? "Contracts" : "Shares"}
          <input aria-label={isOcc ? "Contracts" : "Shares"} className={`${inputCls} w-24`} type="number" min={1} value={qty} onChange={(e) => setQty(e.target.value)} />
        </label>
        <label className={labelCls}>Side
          <select aria-label="Side" className={inputCls} value={side} onChange={(e) => setSide(e.target.value)}>
            <option value="buy">Buy</option>
            <option value="sell">Sell</option>
          </select>
        </label>
        <label className={labelCls}>Type
          <select aria-label="Type" className={inputCls} value={orderType} onChange={(e) => {
            const next = e.target.value;
            setOrderType(next);
            // Keep the TIF valid for the new type: a market order cannot rest
            // gtc, and the stop family cannot ride opg/cls.
            if (next === "market" && tif === "gtc") setTif("day");
            if ((next === "stop" || next === "stop_limit" || next === "trailing_stop")
                && (tif === "opg" || tif === "cls")) setTif("day");
          }}>
            <option value="market">Market</option>
            <option value="limit">Limit</option>
            {!isOcc && <option value="stop">Stop</option>}
            {!isOcc && <option value="stop_limit">Stop-limit</option>}
            {!isOcc && <option value="trailing_stop">Trailing stop</option>}
          </select>
        </label>
        {(orderType === "limit" || orderType === "stop_limit") && (
          <label className={labelCls}>Limit price
            <input aria-label="Limit price" className={`${inputCls} w-28`} type="number" min={0} step="0.01" value={limitPrice} onChange={(e) => setLimitPrice(e.target.value)} />
          </label>
        )}
        {(orderType === "stop" || orderType === "stop_limit") && (
          <label className={labelCls}>Stop price
            <input aria-label="Stop price" className={`${inputCls} w-28`} type="number" min={0} step="0.01" value={stopPrice} onChange={(e) => setStopPrice(e.target.value)} />
          </label>
        )}
        {orderType === "trailing_stop" && (
          <>
            <label className={labelCls}>Trail by
              <select aria-label="Trail by" className={inputCls} value={trailMode} onChange={(e) => setTrailMode(e.target.value)}>
                <option value="percent">Percent</option>
                <option value="price">Amount ($)</option>
              </select>
            </label>
            <label className={labelCls}>{trailMode === "percent" ? "Trail %" : "Trail $"}
              <input aria-label="Trail value" className={`${inputCls} w-28`} type="number" min={0} step="0.01" value={trailValue} onChange={(e) => setTrailValue(e.target.value)} />
            </label>
          </>
        )}
        <label className={labelCls}>Time in force
          <select aria-label="Time in force" className={inputCls} value={isOcc ? "day" : tif} onChange={(e) => setTif(e.target.value)}>
            <option value="day">Day</option>
            {!isOcc && orderType !== "market" && <option value="gtc">Good till cancelled</option>}
            {!isOcc && (orderType === "market" || orderType === "limit") && <option value="opg">At the open</option>}
            {!isOcc && (orderType === "market" || orderType === "limit") && <option value="cls">At the close</option>}
          </select>
        </label>
        {isOcc && (
          <label className={labelCls}>Intent
            <select aria-label="Intent" className={inputCls} value={intent} onChange={(e) => setIntent(e.target.value)}>
              <option value="open">Open a position</option>
              <option value="close">Close a position</option>
            </select>
          </label>
        )}
        <label className={labelCls}>Idea (optional)
          <select aria-label="Idea" className={inputCls} value={ideaId} onChange={(e) => setIdeaId(e.target.value)}>
            <option value="">No idea</option>
            {ideas.map((i) => <option key={i.id} value={i.id}>{i.title}</option>)}
          </select>
        </label>
        <button type="button" disabled={busy || !canPlace} onClick={place}
          className="rounded-md bg-emerald-600 px-4 py-1.5 text-sm font-semibold text-white disabled:opacity-40">
          {busy ? "Sending…" : "Place order"}
        </button>
      </div>
      ) : (
      <div className="mt-2 flex flex-col gap-2">
        {comboLegs.map((leg, i) => (
          <div key={i} className="flex flex-wrap items-end gap-3">
            <label className={labelCls}>Leg {i + 1} contract
              <input aria-label={`Leg ${i + 1} symbol`} className={inputCls} value={leg.symbol}
                onChange={(e) => setLeg(i, { symbol: e.target.value })} placeholder="SPY261113P00570000" />
            </label>
            <label className={labelCls}>Side
              <select aria-label={`Leg ${i + 1} side`} className={inputCls} value={leg.side}
                onChange={(e) => setLeg(i, { side: e.target.value })}>
                <option value="buy">Buy</option>
                <option value="sell">Sell</option>
              </select>
            </label>
            <label className={labelCls}>Contracts
              <input aria-label={`Leg ${i + 1} qty`} className={`${inputCls} w-24`} type="number" min={1} value={leg.qty}
                onChange={(e) => setLeg(i, { qty: e.target.value })} />
            </label>
            <label className={labelCls}>Intent
              <select aria-label={`Leg ${i + 1} intent`} className={inputCls} value={leg.intent}
                onChange={(e) => setLeg(i, { intent: e.target.value })}>
                <option value="open">Open</option>
                <option value="close">Close</option>
              </select>
            </label>
            {comboLegs.length > 2 && (
              <button type="button" onClick={() => setComboLegs(comboLegs.filter((_, j) => j !== i))}
                className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300">
                Remove leg
              </button>
            )}
          </div>
        ))}
        <div className="flex flex-wrap items-end gap-3">
          {comboLegs.length < 4 && (
            <button type="button"
              onClick={() => setComboLegs([...comboLegs, { symbol: "", side: "buy", qty: "1", intent: "open" }])}
              className="rounded-md border border-slate-700 px-3 py-1.5 text-sm text-slate-300">
              Add leg
            </button>
          )}
          <label className={labelCls}>Net limit (debit + / credit −)
            <input aria-label="Net limit price" className={`${inputCls} w-28`} type="number" step="0.01" value={netLimit}
              onChange={(e) => setNetLimit(e.target.value)} />
          </label>
          <label className={labelCls}>Idea (optional)
            <select aria-label="Idea" className={inputCls} value={ideaId} onChange={(e) => setIdeaId(e.target.value)}>
              <option value="">No idea</option>
              {ideas.map((i) => <option key={i.id} value={i.id}>{i.title}</option>)}
            </select>
          </label>
          <button type="button" disabled={busy || !canPlace} onClick={place}
            className="rounded-md bg-emerald-600 px-4 py-1.5 text-sm font-semibold text-white disabled:opacity-40">
            {busy ? "Sending…" : "Place order"}
          </button>
        </div>
        <p className="text-xs text-slate-500" title="Quantities are absolute: buy 6 / sell 3 places a 3-lot at ratios 2/1.">One net price, day only. Absolute quantities.</p>
      </div>
      )}
      {contractText && kind === "single" && <p className="mt-2 text-xs text-slate-300">{contractText}</p>}
      {note && <p className="mt-3 text-sm text-emerald-300">{note}</p>}
      {error && <p className="mt-3 text-sm text-rose-300">{error}</p>}
    </DashCard>
  );
}
