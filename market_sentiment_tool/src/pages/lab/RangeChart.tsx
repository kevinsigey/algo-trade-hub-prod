import { Area, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { ConePoint, DailyRow } from "@/pages/lab/types";

const cum = (rets: (number | null)[], ideaRets: number[]) => {
  let idea = 1, other = 1;
  return ideaRets.map((r, i) => {
    const o = rets[i];
    if (o == null) return null;
    idea *= 1 + r; other *= 1 + o;
    return (idea / other - 1) * 100;
  });
};

/**
 * The idea's live excess over its benchmark, day by day since go-live, inside the band its backtest
 * showed for the same number of days (5th to 95th percentile, middle dashed). Excess vs SPY and QQQ ride
 * along dashed. The band is in-sample.
 */
export default function RangeChart({ cone, live, daily = [], height = 220 }: {
  cone: ConePoint[]; live: number[]; daily?: DailyRow[]; height?: number;
}) {
  const rets = daily.map((d) => d.ret);
  const spy = daily.length ? cum(daily.map((d) => d.spy), rets) : [];
  const qqq = daily.length ? cum(daily.map((d) => d.qqq), rets) : [];
  const span = Math.min(Math.max(live.length + 5, 20), 60);
  const data = Array.from({ length: span }, (_, i) => {
    const c = cone[i];
    return { k: i + 1, band: c ? [c.p5, c.p95] : null, mid: c?.p50 ?? null, live: live[i] ?? null,
             spy: spy[i] ?? null, qqq: qqq[i] ?? null };
  });
  return (
    <div style={{ height }} role="img" aria-label="Live excess return inside the backtest range">
      <ResponsiveContainer width="100%" height="100%">
        <ComposedChart data={data} margin={{ top: 6, right: 8, bottom: 0, left: -12 }}>
          <XAxis dataKey="k" tick={{ fontSize: 10, fill: "#64748b" }} tickLine={false} axisLine={false} />
          <YAxis tick={{ fontSize: 10, fill: "#64748b" }} tickLine={false} axisLine={false} unit="%" width={44} />
          <ReferenceLine y={0} stroke="#334155" />
          <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }}
                   formatter={(v: unknown) => (Array.isArray(v) ? v.map((x) => `${Number(x).toFixed(1)}%`).join(" to ") : `${Number(v).toFixed(1)}%`)} />
          <Area dataKey="band" name="Backtest range" stroke="none" fill="#38bdf8" fillOpacity={0.12} isAnimationActive={false} />
          <Line dataKey="mid" name="Backtest middle" stroke="#38bdf8" strokeDasharray="4 3" dot={false} isAnimationActive={false} />
          <Line dataKey="spy" name="vs SPY" stroke="#94a3b8" strokeDasharray="3 2" dot={false} isAnimationActive={false} connectNulls={false} />
          <Line dataKey="qqq" name="vs QQQ" stroke="#a78bfa" strokeDasharray="3 2" dot={false} isAnimationActive={false} connectNulls={false} />
          <Line dataKey="live" name="vs its benchmark" stroke="#34d399" strokeWidth={2} dot={false} isAnimationActive={false} connectNulls={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
