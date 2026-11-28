import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

import ChokepointsMap from "@/components/ChokepointsMap";

const VIEW = {
  region: "hormuz", name: "Strait of Hormuz", at: "2026-11-03T05:15:04+00:00",
  feeds: { ais: "live", adsb: "unknown" },
  metrics: [
    { feed: "ais", metric: "vessels_in_region", value: 2, health: "live", baseline: 1, delta_pct: 100.0, baseline_n: 28 },
    { feed: "ais", metric: "tankers_in_gate", value: 12, health: "live", baseline: 10, delta_pct: 20.0, baseline_n: 28 },
    { feed: "adsb", metric: "mil_total", value: 4, health: "live", baseline: 1, delta_pct: 300.0, baseline_n: 28 },
    { feed: "adsb", metric: "mil_tanker", value: 1, health: "live", baseline: 0, delta_pct: null, baseline_n: 28 },
    { feed: "adsb", metric: "mil_isr", value: 2, health: "live", baseline: 1, delta_pct: 100.0, baseline_n: 28 },
  ],
  vessels: [
    { mmsi: "111", name: "TANKER ONE", ship_type: 80, tanker: true, lat: 26.5, lon: 56.3,
      sog: 9, in_gate: true, last_seen: "2026-11-03T05:10:00+00:00" },
    { mmsi: "222", name: null, ship_type: 70, tanker: false, lat: 25.2, lon: 56.4,
      sog: 0.2, in_gate: false, last_seen: "2026-11-03T05:12:00+00:00" },
  ],
  vessels_as_of: "2026-11-03T05:12:00+00:00",
  aircraft: [
    { callsign: "RCH123", type: "K35R", kind: "tanker", lat: 26.9, lon: 55.8 },
  ],
  geometry: {
    bbox: [24.0, 50.5, 28.5, 59.5], gate: [26.1, 56.0, 26.8, 56.9],
    anchorages: { Fujairah: [25.10, 56.30, 25.25, 56.45] },
    terminals: { Fujairah: [25.10, 56.30, 25.25, 56.45] },
  },
};

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** The dashboard redesign (2026-11-28) keeps every tile, the flow strip and the coverage banner
 * behind the Signals card's "Show all": open it and read inside the dialog. */
async function openSignals() {
  fireEvent.click(within(await screen.findByLabelText("Signals")).getByRole("button", { name: /Show all/ }));
  return within(screen.getByRole("dialog", { name: "Chokepoint signals, every feed" }));
}

describe("ChokepointsMap", () => {
  it("renders tiles, feed health, layer chips and delta cards", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(VIEW), { status: 200 })));
    const { container } = render(<ChokepointsMap />);
    expect(await screen.findByText(/Strait of Hormuz/)).toBeInTheDocument();
    // Feed health is one chip; each feed's state is in its tooltip.
    expect(screen.getByText("1 of 2 feeds live")).toHaveAttribute("title", expect.stringMatching(/Ships \(AIS\): live[\s\S]*Military flights: unknown/));
    expect(container.querySelectorAll("img").length).toBeGreaterThanOrEqual(12);
    expect(within(screen.getByLabelText("Signals")).getByText("Tankers in the gate")).toBeInTheDocument();
    expect(container.querySelector('[title="Transit gate"]')).not.toBeNull();
    // Ships and aircraft are plotted as big markers, not text (Kevin, 2026-11-03)
    expect(container.querySelector('[aria-label*="TANKER ONE"]')).not.toBeNull();
    expect(container.querySelector('[aria-label*="RCH123"]')).not.toBeNull();
    expect(screen.getByRole("button", { name: /ships \(2\)/ })).toBeInTheDocument();
    // the ships layer toggles the markers off
    fireEvent.click(screen.getByRole("button", { name: /ships \(2\)/ }));
    expect(container.querySelector('[aria-label*="TANKER ONE"]')).toBeNull();
    // terminals layer is off by default; toggling shows its boxes
    fireEvent.click(screen.getByRole("button", { name: "terminals" }));
    expect(container.querySelectorAll('[title="Fujairah"]').length).toBe(2);
    const all = await openSignals();
    expect(all.getByText(/\+20% vs median 10/)).toBeInTheDocument();
    expect(all.getByText("Vessels tracked")).toBeInTheDocument();
    expect(all.getByText(/Tankers 1 · ISR 2/)).toBeInTheDocument();
  });

  it("shows the PortWatch flow strip with its lag stated", async () => {
    const withFlow = { ...VIEW, flow: {
      source: "IMF PortWatch", name: "Strait of Hormuz", as_of: "2026-10-26", lag_days: 8,
      n_tanker_latest: 21, n_total_latest: 55, capacity_tanker_latest: 900000,
      n_tanker_7d: 19.5, n_total_7d: 51, capacity_tanker_7d: 850000,
      tanker_baseline_30d: 26, tanker_delta_pct: -25.0, baseline_n: 30,
      recent: Array.from({ length: 14 }, (_, i) => ({
        date: `2026-10-${13 + i}`, n_tanker: 15 + i, n_total: 40 + i })),
    } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(withFlow), { status: 200 })));
    render(<ChokepointsMap />);
    // The headline card leads with the 7-day tanker count.
    expect(within(await screen.findByLabelText("Ship flow headline")).getByText("19.5")).toBeInTheDocument();
    const all = await openSignals();
    expect(all.getByText(/Ship flow · IMF PortWatch/)).toBeInTheDocument();
    expect(all.getByText(/Tankers 19.5\/day/)).toBeInTheDocument();
    expect(all.getByText(/vs 26 baseline/)).toBeInTheDocument();
    expect(all.getByText(/Latest day 2026-10-26: 21 tankers · 55 ships/)).toBeInTheDocument();
    expect(all.getByText(/8-day lag/)).toBeInTheDocument();
    expect(all.getByText(/a floor, not a total/)).toBeInTheDocument();
  });

  it("renders nothing when the read API is down", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
    const { container } = render(<ChokepointsMap />);
    await new Promise((r) => setTimeout(r, 30));
    expect(container.firstChild).toBeNull();
  });

  it("explains each metric and says not visible live instead of a false 0", async () => {
    const blind = { ...VIEW, vessels: [
      { mmsi: "1", name: null, ship_type: null, tanker: false, lat: 25, lon: 55, sog: 0, in_gate: false, last_seen: "2026-11-03T10:00:00Z" },
    ], metrics: [
      { feed: "ais", metric: "tankers_in_gate", value: 0, baseline: null, delta_pct: null, health: "live" },
      { feed: "adsb", metric: "mil_total", value: 4, baseline: 2, delta_pct: 100, health: "live" },
    ] };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(blind), { status: 200 })));
    render(<ChokepointsMap />);
    const all = await openSignals();
    expect(all.getByText("Barrels moving")).toBeInTheDocument();
    expect(all.getByText("Not visible live")).toBeInTheDocument();
    expect(all.queryByText("See the satellite count below")).not.toBeInTheDocument();
    expect(all.getByText(/Above normal\./)).toBeInTheDocument();
    expect(all.getByText(/Oil's range widens/)).toBeInTheDocument();
    expect(all.getByText("In the oil model's test")).toBeInTheDocument();
  });

  it("masks only the gate cards when the region is seen but the gate is blind", async () => {
    // The Nov 14 2026 live picture: 18 vessels off Dubai, 10 typed, none of
    // them tankers and none in the gate. Region counts are real observations
    // and show; gate counts are unobserved and mask -- per zone, not global.
    const vessels = Array.from({ length: 18 }, (_, i) => ({
      mmsi: `${100 + i}`, name: null, ship_type: i < 10 ? 70 : null, tanker: false,
      lat: 25.0 + i * 0.01, lon: 55.05, sog: 2, in_gate: false,
      last_seen: "2026-11-14T21:29:00Z",
    }));
    const view = { ...VIEW, vessels, metrics: [
      { feed: "ais", metric: "vessels_in_region", value: 18, health: "live", baseline: 17, delta_pct: 5.9, baseline_n: 28 },
      { feed: "ais", metric: "tankers_in_region", value: 0, health: "live", baseline: 1, delta_pct: -100.0, baseline_n: 28 },
      { feed: "ais", metric: "anchored_tankers", value: 0, health: "live", baseline: 2, delta_pct: -100.0, baseline_n: 28 },
      { feed: "ais", metric: "tankers_in_gate", value: 0, health: "live", baseline: 1, delta_pct: -100.0, baseline_n: 28 },
      { feed: "ais", metric: "tankers_gate_entries_1h", value: 0, health: "live", baseline: 1, delta_pct: -100.0, baseline_n: 28 },
    ] };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view), { status: 200 })));
    render(<ChokepointsMap />);
    const all = await openSignals();
    expect(all.getByText("Barrels moving")).toBeInTheDocument();
    // Exactly the two gate cards mask; the two region cards show their
    // zeros. Asserted per card, scoped with `within`: a bare count of "0"
    // texts cannot say which cards masked.
    const card = (label: string) => {
      const el = all.getByText(label).closest(".rounded-lg");
      if (!el) throw new Error(`no card rendered for ${label}`);
      return within(el as HTMLElement);
    };
    for (const label of ["Tankers in the gate", "Gate entries (1h)"]) {
      expect(card(label).getByText("Not visible live")).toBeInTheDocument();
      expect(card(label).queryByText("0")).not.toBeInTheDocument();
    }
    for (const label of ["Tankers in region", "Anchored tankers"]) {
      expect(card(label).getByText("0")).toBeInTheDocument();
      expect(card(label).queryByText("Not visible live")).not.toBeInTheDocument();
    }
    expect(all.getByText(/Ship coverage is thin/)).toBeInTheDocument();
  });

  it("trusts the stored coverage metrics over the capped vessel list", async () => {
    // The read API caps the vessel list (250, tankers first), so the list
    // alone can look gate-visible when the strait is actually dark. Here
    // the two listed vessels say covered (both typed, one in the gate),
    // but the snapshot's exact counts say 300 seen and none in the gate:
    // the gate is blind, its card masks, and the banner quotes the exact
    // counts rather than the biased list's.
    const view = { ...VIEW, metrics: [
      { feed: "ais", metric: "vessels_in_region", value: 300, health: "live", baseline: 17, delta_pct: null, baseline_n: 28 },
      { feed: "ais", metric: "vessels_typed", value: 290, health: "live", baseline: null, delta_pct: null, baseline_n: 28 },
      { feed: "ais", metric: "vessels_in_gate", value: 0, health: "live", baseline: null, delta_pct: null, baseline_n: 28 },
      { feed: "ais", metric: "tankers_in_gate", value: 7, health: "live", baseline: 10, delta_pct: -30.0, baseline_n: 28 },
      { feed: "ais", metric: "tankers_in_region", value: 3, health: "live", baseline: 1, delta_pct: 200.0, baseline_n: 28 },
    ] };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(view), { status: 200 })));
    render(<ChokepointsMap />);
    const all = await openSignals();
    const gateCard = all.getByText("Tankers in the gate").closest(".rounded-lg");
    if (!gateCard) throw new Error("no gate card rendered");
    expect(within(gateCard as HTMLElement).getByText("Not visible live")).toBeInTheDocument();
    expect(within(gateCard as HTMLElement).queryByText("7")).not.toBeInTheDocument();
    expect(all.getByText(/300 ships seen, 0 in the transit gate, 290 with a known type/))
      .toBeInTheDocument();
  });

  it("renders the UKMTO incidents panel with source and dates, newest first", async () => {
    const withIncidents = { ...VIEW, incidents: {
      source: "UKMTO", source_url: "https://www.ukmto.org/recent-incidents",
      pulled_at: "2026-11-14T12:23:00+00:00", as_of: "2026-11-11", count: 2,
      incidents: [
        { ref: "UKMTO 204-26", date: "2026-11-11", occurred_at: "2026-11-11T18:00:00Z",
          type: "Attack", place: "Arabian Gulf", lat: 25.9, lon: 55.9, vessel_type: "Tanker",
          description: "A tanker was struck by an unknown projectile in the engine room.",
          url: "https://www.ukmto.org/recent-incidents" },
        { ref: "UKMTO 198-26", date: "2026-11-07", occurred_at: "2026-11-07T06:30:00Z",
          type: "Advisory", place: "Gulf of Oman", lat: 24.6, lon: 58.6, vessel_type: "Bulk Carrier",
          description: "An incident involving a vessel and military forces east of Khor Fakkan.",
          url: "https://www.ukmto.org/recent-incidents" },
      ],
    } };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(withIncidents), { status: 200 })));
    render(<ChokepointsMap />);
    // On the page: one line per incident (newest first), the story in its tooltip, beside the map.
    const panel = await screen.findByLabelText("Reported incidents, UKMTO");
    const lines = within(panel).getAllByRole("listitem");
    expect(lines[0]).toHaveTextContent("Attack");
    expect(lines[0]).toHaveAttribute("title", expect.stringContaining("struck by an unknown projectile"));
    expect(panel.parentElement?.parentElement?.className).toContain("lg:grid-cols");
    expect(panel.parentElement?.parentElement?.firstElementChild).not.toBe(panel.parentElement);
    // The full record opens from Show all.
    fireEvent.click(within(panel).getByRole("button", { name: "Show all 2" }));
    const full = within(screen.getByRole("dialog", { name: "Reported incidents · UKMTO" }));
    expect(full.getByText(/Latest 2026-11-11 · 2 in the region/)).toBeInTheDocument();
    expect(full.getByText(/struck by an unknown projectile/)).toBeInTheDocument();
    expect(full.getByText(/a floor, not a total/)).toBeInTheDocument();
    expect(full.getByRole("link", { name: /UKMTO Recent Incidents/ }))
      .toHaveAttribute("href", "https://www.ukmto.org/recent-incidents");
    // Each story carries its time: occurred_at is served as a UTC instant
    // and rendered on the reader's clock (Kevin, 2026-11-16), with the UTC
    // original in the title. The bare served date no longer leads the line.
    const stamp = new Date("2026-11-11T18:00:00Z")
      .toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    const meta = full.getAllByTitle(/2026-11-11T18:00:00Z as served \(UTC\)/)[0];
    expect(meta.textContent).toContain(stamp);
    expect(meta.textContent).toContain("UKMTO 204-26");
    expect(full.queryByText(/2026-11-11 · UKMTO 204-26/)).toBeNull();
  });

  it("orders the metric groups with Barrels moving last", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(VIEW), { status: 200 })));
    render(<ChokepointsMap />);
    const all = await openSignals();
    const barrels = all.getByText("Barrels moving");
    const background = all.getByText("Background");
    const risk = all.getByText("Chance of trouble");
    // DOCUMENT_POSITION_FOLLOWING on the earlier node: barrels comes after both.
    expect(background.compareDocumentPosition(barrels) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(risk.compareDocumentPosition(barrels) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows collapsed traffic banner when year-ago delta <= -50", async () => {
    const collapsed = {
      ...VIEW,
      vessels: [
        { mmsi: "1", name: null, ship_type: null, tanker: false, lat: 25, lon: 55, sog: 0, in_gate: false, last_seen: "2026-11-03T10:00:00Z" },
      ],
      flow: {
        source: "IMF PortWatch", name: "Strait of Hormuz", as_of: "2026-10-26", lag_days: 8,
        n_tanker_latest: 1, n_total_latest: 5, capacity_tanker_latest: 900000,
        n_tanker_7d: 1.0, n_total_7d: 5, capacity_tanker_7d: 850000,
        tanker_baseline_30d: 26, tanker_delta_pct: -96.0, baseline_n: 30,
        tanker_year_ago: 40.0, tanker_year_ago_delta_pct: -97.5,
        recent: Array.from({ length: 14 }, (_, i) => ({
          date: `2026-10-${13 + i}`, n_tanker: 15 + i, n_total: 40 + i })),
      },
      metrics: [
        { feed: "ais", metric: "tankers_in_gate", value: 0, baseline: null, delta_pct: null, health: "live" },
      ],
    };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(collapsed), { status: 200 })));
    render(<ChokepointsMap />);
    const all = await openSignals();
    expect(all.getByText(/The free live feed sees/)).toBeInTheDocument();
    expect(all.getByText(/1 tankers a day against 40 a year ago/)).toBeInTheDocument();
    // Should NOT show the old "Zero tankers here means..." text
    expect(all.queryByText(/Zero tankers here means/)).not.toBeInTheDocument();
    // The same banner rides as the headline flow card's tooltip.
    expect(screen.getByLabelText("Ship flow headline")).toHaveAttribute("title", expect.stringContaining("collapsed"));
  });
});
