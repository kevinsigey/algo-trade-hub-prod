import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { frameFor, tileLabelUrl, tileUrl, type GeoBox } from "@/lib/geoMap";
import { GEO_EXPLAIN, GEO_GROUPS, geoCoverage, geoReading, IN_OIL_MODEL } from "@/lib/geoExplain";
import { getJson } from "@/lib/getJson";
import { FullView } from "@/components/Panel";

// The Chokepoints monitor on the Oil page (approved plan, Nov 2 2026):
// a 2D map over Esri satellite tiles with the region's gate, anchorages and
// terminals drawn from the read API's own geometry -- and, since Kevin's
// Nov 3 2026 ask, the actual ships and military aircraft plotted big and
// clear from their stored positions, with visual counters (baseline bars,
// not just text) under the map. Ships come from the AIS consumer's state
// file: when that feed's health is stale the markers render dimmed and
// dashed -- last-known, never dressed as live.

interface GeoMetric {
  feed: string; metric: string; value: number | null; health: string | null;
  baseline: number | null; delta_pct: number | null; baseline_n: number;
}

interface GeoVessel {
  mmsi: string; name: string | null; ship_type: number | null; tanker: boolean;
  lat: number; lon: number; sog: number | null; in_gate: boolean; last_seen: string | null;
}

interface GeoAircraft {
  callsign: string; type: string | null; kind: string; lat: number; lon: number;
}

interface GeoFlow {
  source: string; name?: string | null; as_of: string; lag_days: number;
  n_tanker_latest: number | null; n_total_latest: number | null;
  capacity_tanker_latest: number | null;
  n_tanker_7d: number | null; n_total_7d: number | null; capacity_tanker_7d: number | null;
  tanker_baseline_30d: number | null; tanker_delta_pct: number | null; baseline_n: number;
  tanker_year_ago: number | null; tanker_year_ago_delta_pct: number | null;
  recent: { date: string; n_tanker: number | null; n_total: number | null }[];
}

interface GeoIncident {
  ref: string; date: string; occurred_at: string; type: string | null;
  place: string | null; lat: number | null; lon: number | null;
  vessel_type: string | null; description: string; url: string;
}

/** An incident's moment, browser-local (Kevin, 2026-11-16): the API
 * serves occurred_at as a UTC instant ("2026-11-16T19:00:00Z") and the
 * reader's clock is the right frame for when it happened; the UTC
 * original rides in the title. A stamp that does not parse falls back
 * to the served date -- never an invented time. */
function incidentStamp(inc: GeoIncident): { label: string; title: string } {
  const at = new Date(inc.occurred_at);
  if (Number.isNaN(at.getTime())) return { label: inc.date, title: inc.date };
  return {
    label: at.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }),
    title: `${at.toLocaleString()} local · ${inc.occurred_at} as served (UTC)`,
  };
}

interface GeoIncidents {
  source: string; source_url: string; pulled_at: string | null;
  as_of: string; count: number; incidents: GeoIncident[];
}

interface GeoView {
  region: string; name: string; at: string | null;
  feeds: Record<string, string>;
  metrics: GeoMetric[];
  geometry: { bbox: GeoBox; gate: GeoBox; anchorages: Record<string, GeoBox>; terminals: Record<string, GeoBox> };
  vessels?: GeoVessel[];
  vessels_as_of?: string | null;
  aircraft?: GeoAircraft[];
  flow?: GeoFlow | null;
  incidents?: GeoIncidents | null;
}

const FEED_LABEL: Record<string, string> = {
  ais: "Ships (AIS)", adsb: "Military flights", adsb_jamming: "GPS jamming (live)",
  gpsjam: "GPS jamming (daily)", usgs: "Earthquakes", firms: "Terminal fires (FIRMS)",
};

const METRIC_LABEL: Record<string, string> = {
  tankers_in_gate: "Tankers in the gate", tankers_gate_entries_1h: "Gate entries (1h)",
  anchored_tankers: "Anchored tankers", tankers_in_region: "Tankers in region",
  vessels_in_region: "Vessels tracked", vessels_in_gate: "Vessels in the gate",
  vessels_typed: "Vessels with a known type", mil_total: "Military aircraft",
  jamming_intraday: "Jamming share (live)", frp_region_other: "Fire power (other)",
  quakes_24h: "Quakes 24h", frp_terminals: "Fire power at terminals", jamming_daily: "Jamming share (daily)",
};

// The counters lead with these, in this order; anything else the API grows
// still renders after them. mil_tanker / mil_isr fold into the mil tile.
const COUNTER_ORDER = [
  "vessels_in_region", "tankers_in_region", "anchored_tankers", "tankers_in_gate",
  "tankers_gate_entries_1h", "mil_total", "quakes_24h", "jamming_intraday",
];
const FOLDED = new Set(["mil_tanker", "mil_isr"]);

// The flow cards that read the transit gate itself; the rest of the flow
// group reads the wider region the feed demonstrably sees.
const GATE_METRICS = new Set(["tankers_in_gate", "tankers_gate_entries_1h"]);

const HEALTH_DOT: Record<string, string> = {
  live: "bg-emerald-400", stale: "bg-amber-400", unknown: "bg-slate-500",
};

function FlowSpark({ recent }: { recent: GeoFlow["recent"] }) {
  const vals = recent.map((r) => r.n_tanker).filter((v): v is number => v != null);
  if (vals.length < 2) return null;
  const max = Math.max(...vals, 1);
  const w = 120, h = 26;
  const pts = recent
    .map((r, i) => (r.n_tanker == null ? null
      : `${(i / (recent.length - 1)) * w},${h - 2 - (r.n_tanker / max) * (h - 4)}`))
    .filter(Boolean).join(" ");
  return (
    <svg width={w} height={h} className="shrink-0" aria-label="Tankers per day, last 14 days">
      <polyline points={pts} fill="none" stroke="#7dd3fc" strokeWidth="1.5" />
    </svg>
  );
}

type Layer = "gate" | "anchorages" | "terminals" | "ships" | "aircraft";

function ShipGlyph() {
  return (
    <svg viewBox="0 0 24 24" className="h-[18px] w-[18px]" fill="none" stroke="currentColor"
         strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 15.5 5.6 20h12.8L20 15.5" />
      <path d="M6.5 15.5v-3h11v3" />
      <path d="M12 12.5v-6" />
      <path d="M9 6.5h6" />
    </svg>
  );
}

function PlaneGlyph() {
  return (
    <svg viewBox="0 0 24 24" className="h-[16px] w-[16px]" fill="currentColor" aria-hidden="true">
      <path d="M21.5 15.5v-2l-8.5-5V3.2a1.2 1.2 0 0 0-2.4 0v5.3l-8.5 5v2l8.5-2.6v5l-2.3 1.7v1.5l3.5-1 3.5 1V19l-2.3-1.7v-5l8.5 2.6z" />
    </svg>
  );
}

export default function ChokepointsMap() {
  const [view, setView] = useState<GeoView | null>(null);
  // The one open full view (dashboard redesign, 2026-11-28): every signal tile, or the incident record.
  const [open, setOpen] = useState<"signals" | "incidents" | null>(null);
  const [layers, setLayers] = useState<Record<Layer, boolean>>(
    { gate: true, anchorages: true, terminals: false, ships: true, aircraft: true });

  useEffect(() => {
    // Defensive by design: this panel is additive to the Oil page, so a
    // malformed or missing payload renders nothing, never an exception.
    getJson<GeoView>("/api/geo/regions/hormuz")
      .then((v) => setView(v && v.geometry && Array.isArray(v.geometry.bbox) ? v : null))
      .catch(() => setView(null));
  }, []);

  const frame = useMemo(
    () => (view ? frameFor(view.geometry.bbox, 960) : null),
    [view],
  );
  const wrapRef = useRef<HTMLDivElement>(null);
  const [wrapW, setWrapW] = useState(0);
  useLayoutEffect(() => {
    const el = wrapRef.current;
    if (el) setWrapW(el.clientWidth);
  }, [frame]);

  if (!view || !frame) return null; // the monitor is additive: no data, no panel
  const scale = wrapW > 0 ? wrapW / frame.width : 1;

  const vessels = view.vessels ?? [];
  const aircraft = view.aircraft ?? [];
  const aisStale = view.feeds.ais === "stale";

  const toggle = (layer: Layer) => setLayers((s) => ({ ...s, [layer]: !s[layer] }));
  const layerLabel: Record<Layer, string> = {
    gate: "gate", anchorages: "anchorages", terminals: "terminals",
    ships: `ships (${vessels.length})`, aircraft: `aircraft (${aircraft.length})`,
  };
  const boxes: { label: string; box: GeoBox; cls: string }[] = [];
  if (layers.gate) boxes.push({ label: "Transit gate", box: view.geometry.gate, cls: "border-rose-400/80 bg-rose-400/10" });
  if (layers.anchorages) {
    for (const [name, box] of Object.entries(view.geometry.anchorages)) {
      boxes.push({ label: name, box, cls: "border-amber-300/70 bg-amber-300/10" });
    }
  }
  if (layers.terminals) {
    for (const [name, box] of Object.entries(view.geometry.terminals)) {
      boxes.push({ label: name, box, cls: "border-sky-300/70 bg-sky-300/10" });
    }
  }

  const byMetric = new Map(view.metrics.map((m) => [m.metric, m]));
  const counters = [
    ...COUNTER_ORDER.map((k) => byMetric.get(k)).filter((m): m is GeoMetric => !!m && m.value != null),
    ...view.metrics.filter((m) => m.value != null && !COUNTER_ORDER.includes(m.metric) && !FOLDED.has(m.metric)),
  ];
  const coverage = geoCoverage(vessels, view.metrics);
  const milTanker = byMetric.get("mil_tanker")?.value;
  const milIsr = byMetric.get("mil_isr")?.value;
  const latest = view.incidents?.incidents?.[0];
  // The page peeks at five signals: the oil model's own inputs first, then the biggest moves.
  const peek = [...counters].sort((a, b) => Number(IN_OIL_MODEL.has(b.metric)) - Number(IN_OIL_MODEL.has(a.metric))
    || Math.abs(b.delta_pct ?? 0) - Math.abs(a.delta_pct ?? 0)).slice(0, 5);
  const bannerText = view.flow && view.flow.tanker_year_ago_delta_pct != null && view.flow.tanker_year_ago_delta_pct <= -50
    ? `The free live feed sees ${coverage.seen} ships and none in the strait. Satellite counts say traffic really has collapsed: ${view.flow.n_tanker_7d ?? "—"} tankers a day against ${view.flow.tanker_year_ago ?? "—"} a year ago.`
    : `Ship coverage is thin: ${coverage.seen} ships seen, ${coverage.inGate} in the transit gate, ${coverage.typed} with a known type. Zero tankers here means the free feed can't see them, not that traffic stopped.`;

  return (
    <section aria-label="Chokepoints monitor" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-xl font-semibold text-white">Strait of Hormuz — chokepoints monitor</h2>
        <span className="text-[12px] text-slate-500">
          Snapshot {view.at ? new Date(view.at).toLocaleString() : "—"} · values vs their trailing median
          {aisStale && view.vessels_as_of
            ? ` · ship positions last known as of ${new Date(view.vessels_as_of).toLocaleString()}`
            : ""}
        </span>
      </div>

      {/* Headline row: supply, incidents, and the read the risk signals give. */}
      <div className="grid gap-2 sm:grid-cols-3">
        <div className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2.5" aria-label="Ship flow headline"
             title={coverage.gap ? bannerText : undefined}>
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Tankers through the strait</div>
          {view.flow ? (
            <div className="mt-0.5 flex items-center justify-between gap-2">
              <div>
                <span className="text-2xl font-semibold tabular-nums text-white">{view.flow.n_tanker_7d ?? "—"}</span>
                <span className="text-sm text-slate-400"> a day</span>
                {view.flow.tanker_year_ago_delta_pct != null && (
                  <div className={`text-xs ${view.flow.tanker_year_ago_delta_pct >= 0 ? "text-emerald-300" : "text-amber-300"}`}>
                    {view.flow.tanker_year_ago_delta_pct >= 0 ? "▲" : "▼"} {Math.abs(view.flow.tanker_year_ago_delta_pct)}% vs {view.flow.tanker_year_ago}/day a year ago
                  </div>
                )}
              </div>
              <FlowSpark recent={view.flow.recent} />
            </div>
          ) : <div className="mt-1 text-sm text-slate-400">No satellite count yet.</div>}
        </div>
        <div className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2.5" aria-label="Incidents headline">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Reported incidents</div>
          {latest ? (
            <>
              <div className="mt-0.5 text-2xl font-semibold text-white">{latest.type ?? "Incident"}</div>
              <div className="text-xs text-slate-400">{latest.place ?? "—"} · {incidentStamp(latest).label} · {view.incidents!.count} in the region</div>
            </>
          ) : <div className="mt-1 text-sm text-slate-400">None reported.</div>}
        </div>
        <div className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2.5" aria-label="Risk read">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">What it means for oil</div>
          <p className="mt-1 text-sm text-slate-200">{GEO_GROUPS.find((g) => g.key === "risk")?.note}</p>
          <p className="mt-0.5 text-[11px] text-slate-500"
             title={Object.entries(view.feeds).map(([f, h]) => `${FEED_LABEL[f] ?? f}: ${h}`).join("\n")}>
            {Object.values(view.feeds).filter((h) => h === "live").length} of {Object.keys(view.feeds).length} feeds live
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Map layers">
        {(Object.keys(layers) as Layer[]).map((layer) => (
          <button key={layer} type="button" onClick={() => toggle(layer)} aria-pressed={layers[layer]}
                  className={`rounded-full border px-2.5 py-0.5 text-xs capitalize ${layers[layer] ? "border-slate-400 text-white" : "border-slate-700 text-slate-500"}`}>
            {layerLabel[layer]}
          </button>
        ))}
      </div>

      {/* The map is static, so the news sits beside it, not under it
          (Kevin, 2026-11-16): map left, incidents right on wide screens,
          stacked on narrow ones. */}
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_400px] lg:items-start">
      <div ref={wrapRef} className="relative overflow-hidden rounded-lg border border-slate-700"
           style={{ width: "100%", maxWidth: frame.width, height: frame.height * scale }}>
        <div className="absolute inset-0" style={{ transform: `scale(${scale})`, transformOrigin: "top left" }}>
          <div className="relative" style={{ width: frame.width, height: frame.height }}>
            {frame.tiles.map((t) => (
              <img key={`${t.x}-${t.y}`} src={tileUrl(t.x, t.y, frame.zoom)} alt=""
                   className="absolute" style={{ left: t.left, top: t.top, width: 256, height: 256 }} />
            ))}
            {frame.tiles.map((t) => (
              <img key={`lbl-${t.x}-${t.y}`} src={tileLabelUrl(t.x, t.y, frame.zoom)} alt=""
                   className="absolute" style={{ left: t.left, top: t.top, width: 256, height: 256 }} />
            ))}
            {boxes.map((b) => {
              const r = frame.boxRect(b.box);
              return (
                <div key={b.label} className={`absolute border ${b.cls}`} title={b.label}
                     style={{ left: r.left, top: r.top, width: Math.max(r.width, 6), height: Math.max(r.height, 6) }}>
                  <span className="absolute left-0 top-full whitespace-nowrap text-[10px] text-slate-300">{b.label}</span>
                </div>
              );
            })}
            {layers.ships && vessels.map((v) => {
              const p = frame.project(v.lon, v.lat);
              const slow = v.sog !== null && v.sog < 1;
              const title = `${v.name ?? "Unknown vessel"} · ${v.tanker ? "Tanker" : "Vessel"}`
                + `${v.sog !== null ? ` · ${v.sog} kt` : ""}${v.in_gate ? " · in the gate" : ""}`
                + `${v.last_seen ? ` · seen ${new Date(v.last_seen).toLocaleString()}` : ""}`
                + `${aisStale ? " · last known (feed stale)" : ""}`;
              return (
                <div key={v.mmsi} title={title} aria-label={title}
                     className={`absolute flex h-[30px] w-[30px] items-center justify-center rounded-full border-2 backdrop-blur-[1px] ${
                       v.tanker
                         ? "border-amber-300 bg-amber-400/30 text-amber-100"
                         : "border-sky-300 bg-sky-400/25 text-sky-100"
                     } ${slow ? "ring-2 ring-white/40" : ""} ${aisStale ? "border-dashed opacity-60" : ""}`}
                     style={{ left: p.x - 15, top: p.y - 15 }}>
                  <ShipGlyph />
                </div>
              );
            })}
            {layers.aircraft && aircraft.map((a, i) => {
              const p = frame.project(a.lon, a.lat);
              const title = `${a.callsign || "Unknown aircraft"} · ${a.type ?? "type unknown"} ·${
                a.kind === "tanker" ? " tanker" : a.kind === "isr" ? " ISR" : " military"}`;
              return (
                <div key={`${a.callsign}-${i}`} title={title} aria-label={title}
                     className={`absolute flex h-[26px] w-[26px] items-center justify-center rounded-full border-2 ${
                       a.kind === "tanker"
                         ? "border-violet-300 bg-violet-400/30 text-violet-100"
                         : a.kind === "isr"
                           ? "border-cyan-300 bg-cyan-400/25 text-cyan-100"
                           : "border-slate-300 bg-slate-400/25 text-slate-100"
                     }`}
                     style={{ left: p.x - 13, top: p.y - 13 }}>
                  <PlaneGlyph />
                </div>
              );
            })}
          </div>
        </div>
        <span className="absolute bottom-1 right-2 text-[10px] text-slate-300">Imagery © Esri, Maxar, Earthstar Geographics</span>
      </div>

      <div className="space-y-2">
        {view.incidents && view.incidents.incidents.length > 0 && (
          <div className="rounded-lg border border-slate-700 px-3 py-2.5" aria-label="Reported incidents, UKMTO">
            <div className="flex items-baseline justify-between gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Incidents · {view.incidents.source}</span>
              <button type="button" onClick={() => setOpen("incidents")} className="text-xs font-medium text-emerald-300 hover:text-emerald-200">
                Show all {view.incidents.incidents.length}
              </button>
            </div>
            <ul className="mt-1 divide-y divide-slate-800/70 text-[13px]">
              {view.incidents.incidents.slice(0, 5).map((inc) => {
                const stamp = incidentStamp(inc);
                return (
                  <li key={`${inc.ref}-${inc.occurred_at}`} title={inc.description ?? undefined} className="flex cursor-help items-baseline gap-2 py-1">
                    <span className="shrink-0 font-semibold text-white">{inc.type ?? "Incident"}</span>
                    <span className="min-w-0 truncate text-slate-300">{inc.place ?? "—"}</span>
                    <span className="ml-auto shrink-0 text-slate-500" title={stamp.title}>{stamp.label}</span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
        <div className="rounded-lg border border-slate-700 px-3 py-2.5" aria-label="Signals">
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Signals vs their median</span>
            <button type="button" onClick={() => setOpen("signals")} className="text-xs font-medium text-emerald-300 hover:text-emerald-200">
              Show all {counters.length}
            </button>
          </div>
          <ul className="mt-1 divide-y divide-slate-800/70 text-[13px] tabular-nums">
            {peek.map((m) => (
              <li key={`${m.feed}-${m.metric}`} title={GEO_EXPLAIN[m.metric]?.effect} className="flex cursor-help items-baseline gap-2 py-1">
                <span className="min-w-0 truncate text-slate-200">{METRIC_LABEL[m.metric] ?? m.metric}</span>
                {IN_OIL_MODEL.has(m.metric) && <span className="shrink-0 text-[10px] text-slate-500">in oil test</span>}
                <span className="ml-auto shrink-0 font-semibold text-white">{m.value === null ? "—" : m.metric.startsWith("jamming") ? `${Math.round(m.value * 100)}%` : m.value}</span>
                <span className={`w-14 shrink-0 text-right text-xs ${m.delta_pct == null ? "text-slate-500" : m.delta_pct >= 0 ? "text-amber-300" : "text-sky-300"}`}>
                  {m.delta_pct == null ? "—" : `${m.delta_pct >= 0 ? "+" : ""}${Math.round(m.delta_pct)}%`}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </div>
      </div>

      {open === "signals" && (
        <FullView title="Chokepoint signals, every feed" onClose={() => setOpen(null)}>
          <div className="space-y-4">
      {coverage.gap && (
              <p className="rounded-lg border border-amber-500/40 px-3 py-2 text-sm text-amber-200">
                {view.flow && view.flow.tanker_year_ago_delta_pct != null && view.flow.tanker_year_ago_delta_pct <= -50
                  ? `The free live feed sees ${coverage.seen} ships and none in the strait. Satellite counts say traffic really has collapsed: ${view.flow.n_tanker_7d ?? "—"} tankers a day against ${view.flow.tanker_year_ago ?? "—"} a year ago.`
                  : `Ship coverage is thin: ${coverage.seen} ships seen, ${coverage.inGate} in the transit gate, ${coverage.typed} with a known type. Zero tankers here means the free feed can't see them, not that traffic stopped.`}
              </p>
            )}
      
            {view.flow && (
              <div className="rounded-lg border border-slate-700 px-3 py-2.5" aria-label="Ship flow, IMF PortWatch">
                <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                  <span className="text-[13px] font-semibold uppercase tracking-wide text-slate-300">
                    Ship flow · {view.flow.source}
                  </span>
                  <span className="text-[15px] text-white">
                    Tankers {view.flow.n_tanker_7d ?? "—"}/day (7d avg)
                    {view.flow.tanker_baseline_30d != null && (
                      <span className="text-slate-400"> vs {view.flow.tanker_baseline_30d} baseline</span>
                    )}
                    {view.flow.tanker_delta_pct != null && (
                      <span className={view.flow.tanker_delta_pct >= 0 ? "text-emerald-300" : "text-amber-300"}>
                        {" "}{view.flow.tanker_delta_pct >= 0 ? "▲" : "▼"} {Math.abs(view.flow.tanker_delta_pct)}%
                      </span>
                    )}
                    {view.flow.tanker_year_ago != null && (
                      <span className="text-slate-400"> · {view.flow.tanker_year_ago}/day a year ago</span>
                    )}
                    {view.flow.tanker_year_ago_delta_pct != null && (
                      <span className={view.flow.tanker_year_ago_delta_pct >= 0 ? "text-emerald-300" : "text-amber-300"}>
                        {" "}{view.flow.tanker_year_ago_delta_pct >= 0 ? "▲" : "▼"} {Math.abs(view.flow.tanker_year_ago_delta_pct)}%
                      </span>
                    )}
                  </span>
                  <span className="text-[13px] text-slate-400">
                    Latest day {view.flow.as_of}: {view.flow.n_tanker_latest ?? "—"} tankers ·{" "}
                    {view.flow.n_total_latest ?? "—"} ships
                    {view.flow.capacity_tanker_7d != null &&
                      ` · ${Math.round(view.flow.capacity_tanker_7d).toLocaleString()} t tanker capacity/day`}
                  </span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
                  <FlowSpark recent={view.flow.recent} />
                  <span className="text-[12px] text-slate-500">
                    Daily transits, published with a {view.flow.lag_days}-day lag and updated weekly ·
                    AIS-visible ships only — a floor, not a total
                  </span>
                </div>
              </div>
            )}
      
            {GEO_GROUPS.map((group) => {
              const tiles = counters.filter((m) => (GEO_EXPLAIN[m.metric]?.group ?? "background") === group.key);
              if (tiles.length === 0) return null;
              return (
                <div key={group.key}>
                  <h3 className="text-sm font-semibold text-slate-200">{group.title}</h3>
                  <p className="text-xs text-slate-400">{group.note}</p>
                  <div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {tiles.map((m) => {
                      const isShare = m.metric.startsWith("jamming");
                      // Per-zone masking (2026-11-14): gate cards are hidden only
                      // when the gate itself is blind; region cards show their
                      // observed values unless the whole region picture is blind.
                      const blind = group.key === "flow"
                        && (GATE_METRICS.has(m.metric) ? coverage.gateGap : coverage.regionGap);
                      const display = m.value === null ? "—" : isShare ? `${Math.round(m.value * 100)}%` : `${m.value}`;
                      const barPct = m.baseline && m.baseline > 0 && m.value !== null
                        ? Math.min(100, (m.value / m.baseline) * 100) : 0;
                      const up = (m.delta_pct ?? 0) >= 0;
                      return (
                        <div key={`${m.feed}-${m.metric}`} className="rounded-lg border border-slate-700 bg-slate-900/60 px-3 py-2.5">
                          <div className="flex items-center gap-1.5 text-[13px] text-slate-300">
                            {m.feed === "ais" ? <ShipGlyph /> : m.feed === "adsb" ? <PlaneGlyph /> : null}
                            {METRIC_LABEL[m.metric] ?? m.metric}
                          </div>
                          {blind ? (
                            <>
                              <div className="mt-1 text-xl font-semibold text-slate-300">Not visible live</div>
                              {view.flow && (
                                <div className="mt-1 text-[12px] text-slate-400">See the satellite count below</div>
                              )}
                            </>
                          ) : (
                            <>
                              <div className="mt-1 flex items-baseline gap-2">
                                <span className="text-3xl font-bold leading-none text-white">{display}</span>
                                {m.delta_pct != null && (
                                  <span className={`text-[13px] font-semibold ${up ? "text-amber-300" : "text-sky-300"}`}>
                                    {up ? "▲" : "▼"} {`${m.delta_pct >= 0 ? "+" : ""}${m.delta_pct}% vs median ${m.baseline}`}
                                  </span>
                                )}
                              </div>
                              <div className="mt-2 h-1.5 overflow-hidden rounded bg-slate-800" aria-hidden="true">
                                <div className={`h-full rounded ${up ? "bg-amber-400/80" : "bg-sky-400/80"}`}
                                     style={{ width: `${barPct}%` }} />
                              </div>
                            </>
                          )}
                          {m.metric === "mil_total" && (milTanker != null || milIsr != null) && (
                            <div className="mt-1.5 text-[12px] text-slate-400">
                              Tankers {milTanker ?? "—"} · ISR {milIsr ?? "—"}
                            </div>
                          )}
                          <p className="mt-2 text-xs leading-snug text-slate-300">
                            {!blind && <span className="font-medium text-white">{geoReading(m.delta_pct)} </span>}
                            {GEO_EXPLAIN[m.metric]?.effect}
                          </p>
                          {IN_OIL_MODEL.has(m.metric) && (
                            <p className="mt-1 text-[11px] text-slate-400">In the oil model&apos;s test</p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
                </div>
        </FullView>
      )}
      {open === "incidents" && view.incidents && (
        <FullView title={`Reported incidents · ${view.incidents.source}`} onClose={() => setOpen(null)}>
      {view.incidents && view.incidents.incidents.length > 0 && (
        <div className="rounded-lg border border-slate-700 px-3 py-2.5" aria-label="Reported incidents, UKMTO">
          <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
            <span className="text-[13px] font-semibold uppercase tracking-wide text-slate-300">
              Reported incidents · {view.incidents.source}
            </span>
            <span className="text-[13px] text-slate-400">
              Latest {view.incidents.as_of} · {view.incidents.count} in the region
              {view.incidents.pulled_at
                ? ` · pulled ${new Date(view.incidents.pulled_at).toLocaleString()}`
                : ""}
            </span>
            <a href={view.incidents.source_url} target="_blank" rel="noreferrer"
               className="text-[13px] text-sky-300 underline">
              UKMTO Recent Incidents
            </a>
          </div>
          <ul className="mt-2 space-y-2">
            {view.incidents.incidents.map((inc) => {
              const stamp = incidentStamp(inc);
              return (
              <li key={`${inc.ref}-${inc.occurred_at}`} className="border-l-2 border-rose-400/50 pl-3">
                <div className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
                  <span className="font-semibold text-white">{inc.type ?? "Incident"}</span>
                  <span className="text-slate-300">{inc.place ?? "—"}</span>
                  <span className="text-slate-500" title={stamp.title}>
                    {stamp.label} · {inc.ref}
                    {inc.vessel_type ? ` · ${inc.vessel_type}` : ""}
                  </span>
                </div>
                <p className="mt-0.5 text-[13px] leading-snug text-slate-400">{inc.description}</p>
              </li>
              );
            })}
          </ul>
          <p className="mt-2 text-[12px] text-slate-500">
            Official reports to UKMTO as published on its Recent Incidents feed — incidents are
            listed only once reported and verified, so this is a floor, not a total. The live
            feeds on the map cannot see most of these: a projectile or a mine makes no heat signature.
          </p>
        </div>
      )}
        </FullView>
      )}
    </section>
  );
}
