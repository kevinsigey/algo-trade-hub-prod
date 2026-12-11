import { useState, type ReactNode } from "react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { ChevronDown, ChevronRight } from "lucide-react";

import { sectorColor } from "@/components/CompositionMap";
import { fmtPct, legLabel, tone, type Holding, type PortfolioPayload, type PositionRow } from "@/lib/paperPortfolio";
import { CompositionDetail, PositionsTable } from "./BookTab";
import { DashCard, money, PEEK, signed, tooltipStyle } from "./shared";

/** The Positions view's parts (Kevin, 2026-12-10: "more cohesive"): the book as a
 * stocks / options / cash donut, and stocks and options as two compact lists, with
 * each option spread netted into one row that drops down to its legs. */

const STOCK_COLORS = ["#38bdf8", "#0ea5e9", "#7dd3fc", "#0284c7", "#bae6fd", "#0369a1"];
const OPTION_COLORS = ["#a78bfa", "#8b5cf6", "#c4b5fd", "#7c3aed", "#ddd6fe", "#6d28d9"];
const GROUP_COLOR = { Stocks: "#38bdf8", Options: "#a78bfa", Cash: sectorColor("Cash") };

type Part = { key: string; label: string; value: number; pct: number; color: string };

/** Hover readout for a donut slice: its label, share and dollars. */
function PartTip({ active, payload }: { active?: boolean; payload?: { payload: Part }[] }) {
  const s = active ? payload?.[0]?.payload : undefined;
  if (!s) return null;
  return (
    <div style={tooltipStyle} className="rounded px-2 py-1 text-xs tabular-nums text-slate-200">
      <div className="font-semibold text-white">{s.label}</div>
      {s.pct.toFixed(1)}% · {money(s.value)}
    </div>
  );
}

/** Each holding's share of the book (a spread counts at its net value), grouped
 * stocks, options, cash: the outer ring is per holding, the inner ring the groups. */
function parts(hs: Holding[], cash: number) {
  const total = hs.reduce((a, h) => a + Math.abs(h.market_value), 0) + Math.max(0, cash);
  if (total <= 0) return { outer: [], inner: [] };
  const pct = (v: number) => (v / total) * 100;
  let si = 0, oi = 0;
  const outer: Part[] = hs.map((h) => ({
    key: `${h.symbol}-${h.idea ?? ""}`, label: h.label, value: Math.abs(h.market_value), pct: pct(Math.abs(h.market_value)),
    color: h.kind === "stock" ? STOCK_COLORS[si++ % STOCK_COLORS.length] : OPTION_COLORS[oi++ % OPTION_COLORS.length],
  }));
  if (cash > 0) outer.push({ key: "cash", label: "Cash", value: cash, pct: pct(cash), color: GROUP_COLOR.Cash });
  const group = (label: keyof typeof GROUP_COLOR, v: number): Part => ({ key: label, label, value: v, pct: pct(v), color: GROUP_COLOR[label] });
  const sum = (kind: Holding["kind"]) => hs.filter((h) => h.kind === kind).reduce((a, h) => a + Math.abs(h.market_value), 0);
  const inner = [group("Stocks", sum("stock")), group("Options", sum("option")), group("Cash", Math.max(0, cash))].filter((g) => g.value > 0);
  return { outer, inner };
}

/** Composition as a two-ring donut; opens to the sector / idea bar and the ticker treemap. */
export function CompositionDonutCard({ hs, data, aggRows, cashRow }: {
  hs: Holding[]; data: PortfolioPayload; aggRows: PositionRow[]; cashRow: PositionRow | undefined;
}) {
  const { outer, inner } = parts(hs, cashRow?.market_value ?? 0);
  const invested = cashRow?.pct_of_book == null ? null : 100 - cashRow.pct_of_book;
  const top = outer.filter((p) => p.key !== "cash").sort((a, b) => b.value - a.value).slice(0, 4);
  return (
    <DashCard title="Composition" value={invested == null ? "—" : `${invested.toFixed(0)}%`} sub="invested"
              hint="Stocks, options and cash; each holding a slice. Open for sectors, ideas and the ticker map."
              detail={<CompositionDetail data={data} aggRows={aggRows} cashRow={cashRow} />} detailTitle="Composition">
      {outer.length === 0 ? <p className="text-xs text-slate-500">—</p> : (
        <div className="flex items-center gap-3">
          {/* z-10: the card's open control covers its body, and the hover needs the pointer. */}
          <div className="relative z-10 h-28 w-28 shrink-0" role="img"
               aria-label={`Composition: ${inner.map((g) => `${g.label} ${g.pct.toFixed(0)}%`).join(", ")}`}>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={inner} dataKey="value" nameKey="label" innerRadius="38%" outerRadius="62%" stroke="#0f172a"
                     strokeWidth={1} isAnimationActive={false}>
                  {inner.map((s) => <Cell key={s.key} fill={s.color} />)}
                </Pie>
                <Pie data={outer} dataKey="value" nameKey="label" innerRadius="68%" outerRadius="100%" stroke="#0f172a"
                     strokeWidth={1} isAnimationActive={false}>
                  {outer.map((s) => <Cell key={s.key} fill={s.color} />)}
                </Pie>
                <Tooltip content={<PartTip />} wrapperStyle={{ zIndex: 30 }} />
              </PieChart>
            </ResponsiveContainer>
          </div>
          <div className="min-w-0 flex-1 text-xs tabular-nums">
            <ul className="space-y-0.5" aria-label="Composition groups">
              {inner.map((g) => (
                <li key={g.key} className="flex items-baseline gap-1.5">
                  <span className="h-2 w-2 shrink-0 self-center rounded-sm" style={{ background: g.color }} aria-hidden="true" />
                  <span className="font-medium text-slate-200">{g.label}</span>
                  <span className="ml-auto text-slate-200">{g.pct.toFixed(0)}%</span>
                </li>
              ))}
            </ul>
            <ul className="mt-1.5 space-y-0.5 border-t border-slate-800 pt-1.5 text-slate-400" aria-label="Largest holdings">
              {top.map((p) => (
                <li key={p.key} className="flex items-baseline gap-1.5">
                  <span className="h-1.5 w-1.5 shrink-0 self-center rounded-full" style={{ background: p.color }} aria-hidden="true" />
                  <span className="min-w-0 truncate" title={p.label}>{p.label}</span>
                  <span className="ml-auto shrink-0">{p.pct.toFixed(0)}%</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </DashCard>
  );
}

/** Each holding is its own bordered box (Kevin, 2026-12-10: "boxy and defined"). */
const BOX = "rounded-md border border-slate-800 bg-slate-950/50 px-2";
const GRID = "grid grid-cols-[minmax(0,1fr)_auto_3.75rem] items-baseline gap-x-2 sm:grid-cols-[minmax(0,1fr)_4.5rem_auto_4.25rem]";

/** One holding: name, value, today ($ and %), open P&L. A spread's row drops down to its legs. */
function HoldingRow({ h }: { h: Holding }) {
  const [open, setOpen] = useState(false);
  const cells = (label: string, r: PositionRow, strong: boolean, name?: ReactNode) => (
    <>
      {name ?? <span className={`min-w-0 ${strong ? "truncate font-medium text-slate-200" : "break-words text-slate-400"}`} title={label}>{label}</span>}
      <span className="hidden text-right text-slate-400 sm:block">{money(r.market_value)}</span>
      <span className={`text-right ${tone(r.day_pl)}`}>
        {signed(r.day_pl)} <span className="text-[10px] opacity-80">{fmtPct(r.change_pct)}</span>
      </span>
      <span className={`text-right ${tone(r.unrealized_pl)}`}>{signed(r.unrealized_pl)}</span>
    </>
  );
  if (!h.legs) return <li className={`${GRID} ${BOX} py-1.5`}>{cells(h.label, h, true)}</li>;
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <li className={`${BOX} border-violet-500/30 py-1.5`}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
              aria-label={`${h.label}, ${h.legs.length} legs`}
              className={`${GRID} relative z-10 w-full rounded text-left hover:bg-slate-800/60 focus-visible:outline focus-visible:outline-2 focus-visible:outline-emerald-400`}>
        {cells(h.label, h, true, (
          <span className="flex min-w-0 items-baseline gap-1">
            <Icon className="h-3 w-3 shrink-0 self-center text-slate-500" aria-hidden="true" />
            <span className="min-w-0 truncate font-medium text-slate-200" title={h.label}>
              <span className="sm:hidden">{h.short ?? h.label}</span><span className="max-sm:hidden">{h.label}</span>
            </span>
            <span className="shrink-0 rounded bg-violet-500/15 px-1 text-[10px] text-violet-300 max-sm:hidden">{h.legs.length} legs</span>
          </span>
        ))}
      </button>
      {open && (
        <ul className="relative z-10 mt-1.5 space-y-0.5 border-t border-slate-800 pt-1 pl-4" aria-label={`${h.label} legs`}>
          {h.legs.map((l) => <li key={l.symbol} className={`${GRID} py-0.5`}>{cells(legLabel(l), l, false)}</li>)}
        </ul>
      )}
    </li>
  );
}

/** A compact holdings list with column heads; `limit` keeps the card to its peek. */
export function HoldingList({ hs, limit, empty }: { hs: Holding[]; limit?: number; empty: string }) {
  if (hs.length === 0) return <p className="text-xs text-slate-500">{empty}</p>;
  return (
    <div className="text-xs tabular-nums">
      <div className={`${GRID} px-2 pb-1 text-[10px] uppercase tracking-wide text-slate-500`} aria-hidden="true">
        <span>Holding</span><span className="hidden text-right sm:block">Value</span><span className="text-right">Today</span><span className="text-right">Open</span>
      </div>
      <ul className="space-y-1" data-peek="">
        {hs.slice(0, limit ?? hs.length).map((h) => <HoldingRow key={`${h.symbol}-${h.idea ?? ""}`} h={h} />)}
      </ul>
    </div>
  );
}

const total = (hs: Holding[], k: "unrealized_pl" | "day_pl") =>
  hs.length && hs.every((h) => h[k] != null) ? hs.reduce((a, h) => a + (h[k] ?? 0), 0) : null;

/** Stocks or options as a card: the count, today and open P&L, the five largest; opens to every row. */
export function HoldingsCard({ title, hs, legs }: { title: "Stocks" | "Options"; hs: Holding[]; legs: PositionRow[] }) {
  const open = total(hs, "unrealized_pl");
  const day = total(hs, "day_pl");
  const spreads = hs.filter((h) => h.legs).length;
  return (
    <DashCard title={title} value={hs.length}
              className={`border-t-2 ${title === "Stocks" ? "border-t-sky-400/70" : "border-t-violet-400/70"}`}
              sub={title === "Options" && spreads ? `${spreads} spread${spreads === 1 ? "" : "s"} · ${legs.length} legs` : undefined}
              meta={<>Today <span className={tone(day)}>{signed(day)}</span> · Open <span className={tone(open)}>{signed(open)}</span></>}
              hint={`Open for every ${title === "Stocks" ? "stock" : "option, spreads with their legs,"} and the sortable table.`}
              detailTitle={`${title} · ${hs.length}`}
              detail={(
                <div className="space-y-3">
                  {title === "Options" && <HoldingList hs={hs} empty="No options." />}
                  <PositionsTable rows={legs} cashRow={undefined} />
                </div>
              )}>
      <HoldingList hs={hs} limit={PEEK} empty={title === "Stocks" ? "No stocks." : "No options."} />
      {hs.length > PEEK && <p className="mt-1 text-xs text-slate-400">Show all {hs.length}</p>}
    </DashCard>
  );
}
