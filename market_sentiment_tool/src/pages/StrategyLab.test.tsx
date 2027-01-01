import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("@/pages/Strategies", () => ({ default: ({ embedded }: { embedded?: boolean }) => <div>markets body {String(embedded)}</div> }));
vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => null }));
vi.mock("@/pages/lab/StocksTab", () => ({ default: () => <div>stocks body</div> }));
vi.mock("@/pages/lab/PriceMap", () => ({ default: () => <div>map body</div> }));

import StrategyLab from "@/pages/StrategyLab";

afterEach(cleanup);
const at = (url: string) => render(<MemoryRouter initialEntries={[url]}><StrategyLab /></MemoryRouter>);

describe("Strategy Lab", () => {
  it("opens on Prediction markets under one Strategy Lab heading (Kevin, 2026-12-08)", () => {
    at("/strategies");
    expect(screen.getByRole("heading", { name: "Strategy Lab", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("markets body true")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Prediction markets" })).toHaveAttribute("aria-pressed", "true");
  });

  it("?tab=stocks renders the stock board", () => {
    at("/strategies?tab=stocks");
    expect(screen.getByText("stocks body")).toBeInTheDocument();
  });

  it("?tab=map renders the price map (2026-12-31)", () => {
    at("/strategies?tab=map");
    expect(screen.getByText("map body")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Price map" })).toHaveAttribute("aria-pressed", "true");
  });

  it("switches tabs from the control, which sits with the title", () => {
    at("/strategies");
    const title = screen.getByRole("heading", { name: "Strategy Lab", level: 1 });
    const control = screen.getByRole("group", { name: "Strategy Lab tab" });
    expect(title.parentElement).toBe(control.parentElement);
    fireEvent.click(screen.getByRole("button", { name: "Stocks" }));
    expect(screen.getByText("stocks body")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Stocks" })).toHaveAttribute("aria-pressed", "true");
  });
});
