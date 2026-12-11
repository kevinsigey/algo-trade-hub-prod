import { describe, expect, it } from "vitest";

import { holdings, legLabel, type PositionRow } from "@/lib/paperPortfolio";

const row = (symbol: string, qty: number, mv: number, extra: Partial<PositionRow> = {}): PositionRow => ({
  symbol, qty, side: qty < 0 ? "short" : "long", market_value: mv, pct_of_book: 1, unrealized_pl: 10, idea: null,
  day_pl: 5, change_pct: 1, ...extra,
});

describe("holdings: spread pairing", () => {
  const rows = [
    row("VOO", 10, 6000),
    // a vertical: long 380 / short 420 calls, same expiry
    row("AMAT261218C00380000", 3, 900, { day_pl: 60 }),
    row("AMAT261218C00420000", -3, -300, { day_pl: -20 }),
    // a three-leg put structure on one expiry
    row("NKE261218P00035000", 8, 1664), row("NKE261218P00030000", -8, -224), row("NKE261218P00027500", 8, 24),
    // a calendar: short Dec, long Jan, same strike and type
    row("SPY261218C00700000", -1, -500), row("SPY270115C00700000", 1, 900),
    // a lone long call, and two longs on one expiry (not a spread)
    row("MU261218C00700000", 1, 400), row("TSLA261218C00500000", 1, 100), row("TSLA261218C00550000", 1, 50),
  ];
  const out = holdings(rows);
  const find = (label: string) => out.find((h) => h.label === label);

  it("keeps stocks first, one row each", () => {
    expect(out[0]).toMatchObject({ symbol: "VOO", kind: "stock", label: "VOO" });
    expect(out.filter((h) => h.kind === "stock")).toHaveLength(1);
  });

  it("nets a vertical into one row with its legs", () => {
    const v = find("AMAT Dec 18 $380/$420 call spread");
    expect(v).toBeDefined();
    expect(v!.legs).toHaveLength(2);
    expect(v!.short).toBe("AMAT call spread");
    expect(v!.market_value).toBe(600);
    expect(v!.day_pl).toBe(40);
    expect(v!.unrealized_pl).toBe(20);
    // day change over the prior net value: 40 / (600 - 40)
    expect(v!.change_pct).toBeCloseTo((40 / 560) * 100);
  });

  it("groups a three-leg structure on one expiry", () => {
    expect(find("NKE Dec 18 $27.5/$30/$35 3-leg put spread")?.legs).toHaveLength(3);
  });

  it("pairs a calendar across expiries", () => {
    expect(find("SPY $700 call calendar Dec 18/Jan 15")?.legs).toHaveLength(2);
  });

  it("leaves lone and same-side options as single rows", () => {
    const singles = out.filter((h) => h.kind === "option" && !h.legs).map((h) => h.symbol);
    expect(singles.sort()).toEqual(["MU261218C00700000", "TSLA261218C00500000", "TSLA261218C00550000"]);
    expect(out).toHaveLength(1 + 3 + 3);
  });

  it("shows a net figure as unknown when any leg is unknown", () => {
    const [h] = holdings([row("X261218C00010000", 1, 10, { day_pl: null }), row("X261218C00015000", -1, -5)]);
    expect(h.day_pl).toBeNull();
    expect(h.change_pct).toBeNull();
  });

  it("names a leg by side, size, expiry, strike and type", () => {
    expect(legLabel(rows[4])).toBe("Short 8 · Dec 18 $30 put");
  });
});
