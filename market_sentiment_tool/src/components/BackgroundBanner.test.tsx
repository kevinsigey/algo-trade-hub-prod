import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { BackgroundBanner } from "@/components/BackgroundBanner";
import { faults, type BackgroundCheck } from "@/hooks/useBackgroundStatus";

const now = Date.now() / 1000;
const ok: BackgroundCheck = { key: "disk", label: "Server disk", down: false, since: null };
const live: BackgroundCheck = {
  key: "live-lane", label: "Live trading", down: true, since: now - 600,
  cause: "couldn't reach the database", means: "No new real-money bets are being placed.",
};
const job: BackgroundCheck = { ...live, key: "job:scan", label: "Hourly forecast scan", job: true };
const show = (down: BackgroundCheck[] | null) => render(<MemoryRouter><BackgroundBanner down={down} /></MemoryRouter>);

describe("BackgroundBanner", () => {
  it("says what broke, why and what it means", () => {
    show([live, { ...live, key: "db" }, job]);
    expect(screen.getByRole("alert").textContent).toMatch(
      /^Live trading: couldn't reach the database\. No new real-money bets are being placed\. Since .*\. 1 more on Health\.$/);
  });

  it("stays away when all is well, unknown, or only a job failed", () => {
    for (const down of [[], null, [job]]) show(down);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("treats a stopped or missing checker as a fault, never an all-clear", () => {
    expect(faults({ built_at: now - 900, checks: [ok], events: [] })[0].key).toBe("checker");
    expect(faults({ built_at: null, checks: [], events: [] })[0].key).toBe("checker");
    expect(faults({ built_at: now, checks: [ok], events: [] })).toEqual([]);
  });
});
