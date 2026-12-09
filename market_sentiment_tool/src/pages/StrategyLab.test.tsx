import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("@/pages/Strategies", () => ({ default: ({ embedded }: { embedded?: boolean }) => <div>markets body {String(embedded)}</div> }));
vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => null }));
vi.mock("@/pages/lab/StocksTab", () => ({ default: () => <div>stocks body</div> }));

import StrategyLab from "@/pages/StrategyLab";

afterEach(cleanup);
const at = (url: string) => render(<MemoryRouter initialEntries={[url]}><StrategyLab /></MemoryRouter>);

describe("Strategy Lab", () => {
  it("renders Stocks by default under one Strategy Lab heading", () => {
    at("/strategies");
    expect(screen.getByRole("heading", { name: "Strategy Lab", level: 1 })).toBeInTheDocument();
    expect(screen.getByText("stocks body")).toBeInTheDocument();
  });

  it("?tab=markets renders the existing Strategies content, embedded", () => {
    at("/strategies?tab=markets");
    expect(screen.getByText("markets body true")).toBeInTheDocument();
  });

  it("switches tabs from the control", () => {
    at("/strategies");
    fireEvent.click(screen.getByRole("button", { name: "Prediction markets" }));
    expect(screen.getByText("markets body true")).toBeInTheDocument();
  });
});
