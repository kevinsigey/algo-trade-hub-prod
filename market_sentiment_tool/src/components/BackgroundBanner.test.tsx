import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BackgroundBanner } from "@/components/BackgroundBanner";
import { faults, type BackgroundStatus } from "@/hooks/useBackgroundStatus";

const now = Date.now() / 1000;
const ok = { key: "disk", label: "Server disk", down: false, since: null };
const db = { key: "db", label: "Database connection", down: true, since: now - 600 };

const show = (body: BackgroundStatus) => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => body })));
  render(<MemoryRouter><BackgroundBanner /></MemoryRouter>);
};

afterEach(() => vi.unstubAllGlobals());

describe("BackgroundBanner", () => {
  it("names the fault and counts the rest", async () => {
    show({ built_at: now, checks: [db, { ...db, key: "live-lane", label: "Live trading" }, ok], events: [] });
    expect((await screen.findByRole("alert")).textContent).toMatch(/^Database connection is down since .* · 1 more$/);
  });

  it("draws nothing when all is well", async () => {
    show({ built_at: now, checks: [ok, { ...db, key: "job:scan", quiet: true }], events: [] });
    await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("treats a stopped or missing checker as a fault, never an all-clear", () => {
    expect(faults({ built_at: now - 900, checks: [ok], events: [] })[0].key).toBe("checker");
    expect(faults({ built_at: null, checks: [], events: [] })[0].key).toBe("checker");
    expect(faults({ built_at: now, checks: [ok], events: [] })).toEqual([]);
  });
});
