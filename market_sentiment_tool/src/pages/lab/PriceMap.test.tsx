import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import PriceMap, { bestSide, type Cell } from "@/pages/lab/PriceMap";

const cell = (o: Partial<Cell>): Cell => ({
  family: "silver_15m", bucket: 1, n: 111, events: 111, price: 0.069, hit: 0.009, bias: -0.06, bias_se: 0.01,
  half_spread: 0.01, yes_take: -0.08, yes_se: 0.01, no_take: 0.054, no_se: 0.009, since: "2026-11-09", until: "2026-12-31", ...o,
});
const map = { generated_at: "2027-01-01T05:45:00Z", cells: [
  cell({}),
  cell({ family: "oil_hourly", bucket: 3, events: 735, no_take: 0.012, no_se: 0.015, bias: -0.065, bias_se: 0.02 }),
  cell({ family: "ercot_peak", events: 11, no_take: 0.014, no_se: 0.002 }),  // tiny: never a lead
] };

vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => null }));
vi.mock("@/lib/getJson", () => ({ getJson: vi.fn(async () => map) }));
afterEach(cleanup);

describe("Price map", () => {
  it("picks the better taker side with its clustered z", () => {
    expect(bestSide(cell({}))).toEqual({ side: "NO", take: 0.054, z: 6 });
  });

  it("counts only z >= 3 cells with 30+ events as leads", async () => {
    render(<PriceMap />);
    expect(await screen.findByText("Silver 15m · buy NO")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Leads after spread and fee" })).toHaveTextContent(/^Leads after spread and fee.*1/);
    expect(screen.queryByText(/ERCOT peak · buy/)).not.toBeInTheDocument();
    expect(screen.queryByText(/WTI hourly · buy/)).not.toBeInTheDocument();
  });
});
