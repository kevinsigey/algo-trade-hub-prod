import { useEffect, useState } from "react";

import { getJson } from "@/lib/getJson";
import { DashCard, PeekRows, PEEK } from "@/pages/portfolio/shared";

/** One family x price-decile cell of /api/calibration-map (tradehub/sql/calibration_map.sql). */
export type Cell = {
  family: string; bucket: number; n: number; events: number;
  price: number; hit: number; bias: number; bias_se: number | null; half_spread: number | null;
  yes_take: number | null; yes_se: number | null; no_take: number | null; no_se: number | null;
  since: string; until: string;
};
export type CalibrationMap = { generated_at: string; cells: Cell[] };

/** ~254 side x cell tests: about 6 clear z 2 by luck, so a lead needs z 3 and 30+ events (strikes in a ladder move together). */
export const LEAD_Z = 3;
const WATCH_Z = 2;
const MIN_EVENTS = 30;

const NAMES: Record<string, string> = {
  oil_hourly: "WTI hourly", oil_wti_15m: "WTI 15m", oil_brent_15m: "Brent 15m", oil: "WTI daily", brent: "Brent daily",
  gold_15m: "Gold 15m", silver_15m: "Silver 15m", copper_15m: "Copper 15m", natgas_15m: "Natgas 15m", natgas_daily: "Natgas daily",
  crypto_btc_hourly: "BTC hourly", crypto_eth_hourly: "ETH hourly", weather_rain: "Rain", weather_high: "High temp", weather_low: "Low temp",
  ercot_peak: "ERCOT peak", gas: "Gas price", claims: "Jobless claims", labor: "Payrolls", cpi: "CPI", ppi: "PPI", unrate: "Unemployment",
  sports_cfb: "CFB winner", sports_cfb_spread: "CFB spread", sports_cfb_total: "CFB total",
  sports_nfl: "NFL winner", sports_nfl_spread: "NFL spread", sports_nfl_total: "NFL total",
};
export const famName = (f: string) => NAMES[f] ?? f.replace(/_/g, " ");
const band = (b: number) => `${(b - 1) * 10}–${b * 10}¢`;
const cents = (v: number) => `${v > 0 ? "+" : ""}${(v * 100).toFixed(1)}¢`;

/** The better taker side of a cell after spread and fee, with its clustered z. */
export function bestSide(c: Cell): { side: "YES" | "NO"; take: number; z: number } | null {
  const opts = ([["YES", c.yes_take, c.yes_se], ["NO", c.no_take, c.no_se]] as const)
    .filter(([, t, se]) => t != null && se != null && se > 0)
    .map(([side, t, se]) => ({ side, take: t as number, z: (t as number) / (se as number) }));
  return opts.sort((a, b) => b.take - a.take)[0] ?? null;
}

const biasZ = (c: Cell) => (c.bias_se ? c.bias / c.bias_se : 0);

function HeatGrid({ families, cells }: { families: string[]; cells: Cell[] }) {
  const at = new Map(cells.map((c) => [`${c.family}|${c.bucket}`, c]));
  return (
    <div role="table" aria-label="Bias by market and price" className="grid gap-px text-[10px] tabular-nums"
         style={{ gridTemplateColumns: "minmax(5.5rem,auto) repeat(10, minmax(0,1fr))" }}>
      <div role="columnheader" className="text-slate-500">YES price</div>
      {Array.from({ length: 10 }, (_, i) => (
        <div key={i} role="columnheader" className="text-center text-slate-500">{i * 10}</div>
      ))}
      {families.map((f) => (
        <div key={f} role="row" className="contents">
          <div role="rowheader" className="truncate pr-1 text-xs text-slate-300">{famName(f)}</div>
          {Array.from({ length: 10 }, (_, i) => {
            const c = at.get(`${f}|${i + 1}`);
            if (!c) return <div key={i} role="cell" className="h-5 rounded-sm bg-slate-800/40" aria-label="no data" />;
            const z = biasZ(c);
            const best = bestSide(c);
            const lead = best && best.take > 0 && best.z >= LEAD_Z && c.events >= MIN_EVENTS;
            // Under 30 events a clustered SE is unreliable (a few same-way ladders read as z 7), so those stay faint.
            const alpha = c.events >= MIN_EVENTS ? Math.min(Math.abs(z) / 3, 1) * 0.85 + 0.08 : 0.1;
            const rgb = c.bias >= 0 ? "16,185,129" : "244,63,94";
            const tip = `${famName(f)} ${band(c.bucket)}: priced ${(c.price * 100).toFixed(0)}¢, won ${(c.hit * 100).toFixed(0)}%, `
              + `bias ${cents(c.bias)} (z ${z.toFixed(1)}), ${c.events} events`
              + (best ? ` · best take ${best.side} ${cents(best.take)} (z ${best.z.toFixed(1)})` : "");
            return (
              <div key={i} role="cell" title={tip} aria-label={tip}
                   className={`h-5 rounded-sm ${lead ? "ring-2 ring-white" : ""}`}
                   style={{ backgroundColor: `rgba(${rgb},${alpha})` }} />
            );
          })}
        </div>
      ))}
    </div>
  );
}

function LeadTable({ rows }: { rows: { c: Cell; side: string; take: number; z: number }[] }) {
  return (
    <table className="w-full text-xs tabular-nums">
      <thead className="text-left text-slate-500">
        <tr><th className="py-1">Market</th><th>YES price</th><th>Buy</th><th className="text-right">Per trade</th>
          <th className="text-right">z</th><th className="text-right">Events</th><th className="text-right">Half spread</th></tr>
      </thead>
      <tbody className="divide-y divide-slate-800/70 text-slate-200">
        {rows.map(({ c, side, take, z }) => (
          <tr key={`${c.family}|${c.bucket}|${side}`}>
            <td className="py-1">{famName(c.family)}</td><td>{band(c.bucket)}</td><td>{side}</td>
            <td className={`text-right ${take > 0 ? "text-emerald-300" : "text-rose-300"}`}>{cents(take)}</td>
            <td className={`text-right ${z >= LEAD_Z ? "font-semibold text-white" : ""}`}>{z.toFixed(1)}</td>
            <td className="text-right">{c.events}</td>
            <td className="text-right">{c.half_spread == null ? "—" : `${(c.half_spread * 100).toFixed(1)}¢`}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * Price map (Kevin, 2026-12-31): where Kalshi's own price is biased, and whether a taker can collect it
 * after the spread and fee. No model involved: journal price snapshots against settlements.
 */
export default function PriceMap() {
  const [data, setData] = useState<CalibrationMap | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { getJson<CalibrationMap>("/api/calibration-map").then(setData).catch(() => setFailed(true)); }, []);

  if (failed) return <p className="text-sm text-slate-400">Price map not built yet — it builds nightly.</p>;
  if (!data) return <p className="text-sm text-slate-500">Loading…</p>;

  const cells = data.cells;
  const sides = cells.flatMap((c) => {
    const b = bestSide(c);
    return b && c.events >= MIN_EVENTS ? [{ c, ...b }] : [];
  });
  const leads = sides.filter((s) => s.take > 0 && s.z >= LEAD_Z).sort((a, b) => b.z - a.z);
  const watch = sides.filter((s) => s.take > 0 && s.z >= WATCH_Z).sort((a, b) => b.z - a.z);

  // Families ranked by their strongest well-sampled bias, so the peek shows where the market is most off.
  const strength = new Map<string, number>();
  for (const c of cells) if (c.events >= MIN_EVENTS) strength.set(c.family, Math.max(strength.get(c.family) ?? 0, Math.abs(biasZ(c))));
  const families = [...new Set(cells.map((c) => c.family))].sort((a, b) => (strength.get(b) ?? 0) - (strength.get(a) ?? 0));
  const rows = cells.reduce((s, c) => s + c.n, 0);
  const asOf = new Date(data.generated_at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

  return (
    <div className="space-y-3">
      <p className="text-xs text-slate-400">
        Kalshi's own price against what settled, for every market we record. Green: YES won more often than its price said; red: less.
        A lead must beat the spread and fee with z ≥ {LEAD_Z} (many cells are tested, so z 2 happens by luck). Leads still need a tick replay.
      </p>
      <div className="grid gap-3 lg:grid-cols-3">
        <DashCard title="Leads after spread and fee" value={leads.length}
                  valueClass={leads.length ? "text-emerald-300" : "text-white"}
                  sub={`${watch.length} at z ≥ ${WATCH_Z} (about ${Math.round(cells.length * 2 * 0.023)} expected by luck)`}
                  meta={`as of ${asOf}`} hint="Open every cell at z ≥ 2"
                  detailTitle="Cells that beat the spread and fee (z ≥ 2)"
                  detail={<LeadTable rows={watch} />}>
          <PeekRows empty="No lead survives the spread"
                    rows={watch.slice(0, PEEK).map(({ c, side, take, z }) => ({
                      key: `${c.family}|${c.bucket}|${side}`,
                      label: `${famName(c.family)} · buy ${side}`,
                      aside: `YES ${band(c.bucket)} · ${c.events} ev · z ${z.toFixed(1)}`,
                      value: cents(take), valueClass: z >= LEAD_Z ? "font-semibold text-emerald-300" : "text-slate-400",
                    }))} />
        </DashCard>
        <DashCard className="lg:col-span-2" title="Bias by market and YES price"
                  meta={`${families.length} markets · ${rows.toLocaleString()} prices`}
                  hint="Open the full map" detailTitle="Kalshi bias map: every market"
                  detail={<HeatGrid families={families} cells={cells} />}>
          <HeatGrid families={families.slice(0, PEEK)} cells={cells} />
          <p className="mt-1 text-[10px] text-slate-500">Top {PEEK} of {families.length} by strongest bias · white ring = lead · faint = under 30 events · open for all</p>
        </DashCard>
      </div>
    </div>
  );
}
