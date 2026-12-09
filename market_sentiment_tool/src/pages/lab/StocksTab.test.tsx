import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const auth = vi.hoisted(() => ({ status: "anon" as string }));
vi.mock("@/components/RequireAdmin", () => ({ sessionToken: async () => null, useAdminSession: () => auth.status }));
vi.mock("@/pages/Ideas", () => ({ default: () => <div>every idea body</div> }));

import StocksTab from "@/pages/lab/StocksTab";

const cone = Array.from({ length: 60 }, (_, i) => ({ k: i + 1, p5: -2, p50: 0, p95: 2 }));
const row = (n: number, over: Record<string, unknown> = {}) => ({
  id: `idea-${n}`, idea_id: n, label: `Idea ${n}`, kind: "hold", book: ["main"], days: 24, return_pct: 1.5,
  vs_bench: 0.4, vs_spy: 0.8, vs_qqq: -0.3, status: "on_track", under_days: 0, cone, live: [0.1, 0.4],
  hindsight: true, claim: null, critic: null, since: "2026-11-03", as_of: "2026-12-08", spec: `/ideas/${n}`, ...over,
});
const BOARD = {
  as_of: "2026-12-08T23:00:00+00:00", stale: false,
  counts: { on_track: 4, lagging: 5, broken: 1, trials_recording: 3, filing_n: null, filing_needed: null },
  board: [row(57, { status: "broken", under_days: 11, return_pct: -11.8 }), row(1), row(2), row(3), row(4), row(5),
          row(6, { status: "waiting", days: 0, return_pct: null, live: [] }), row(7, { vs_qqq: null })],
  trials: [{ id: "weekend-fade", name: "Weekend fade", n: 1, needed: 40, unit: "forward trades", status: "recording",
             score: -0.53, score_label: "mean % / trade", source: "hub" }],
  filings: [], graveyard: [{ id: "idea-59", label: "Oil baskets", why: "killed", at: "2026-11-20" }],
};
const CURVE = { curve: [{ t: "2026-11-01", portfolio_pct: 0, spy_pct: 0, qqq_pct: 0 },
                        { t: "2026-11-02", portfolio_pct: 1, spy_pct: 0.5, qqq_pct: 0.7 }] };

function serve(board: unknown = BOARD) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url.includes("/api/lab/stocks/idea-57")
      ? { ...row(57, { status: "broken", under_days: 11 }), daily: [{ day: "2026-12-08", ret: -0.01, bench: 0, spy: 0, qqq: 0 }] }
      : url.includes("/api/lab/stocks") ? board : url.includes("/api/portfolio") ? CURVE : {};
    return new Response(JSON.stringify(body), { status: 200 });
  }));
}
const show = () => render(<MemoryRouter><StocksTab /></MemoryRouter>);
const board = () => screen.findByRole("region", { name: "Stock ideas on paper" });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); auth.status = "anon"; });

describe("Strategy Lab Stocks tab", () => {
  it("sorts the board by a metric, best first, then flips on a second click; blanks stay last", async () => {
    serve({ ...BOARD, board: [row(1, { return_pct: 1 }), row(2, { return_pct: 5 }), row(3, { return_pct: null }),
                              row(4, { return_pct: -3 })] });
    show();
    const list = await board();
    const order = () => within(list).getAllByRole("button", { name: /^Open Idea/ }).map((b) => b.textContent);
    expect(order()).toEqual(["Idea 1", "Idea 2", "Idea 3", "Idea 4"]);  // server order: status
    fireEvent.click(within(list).getByRole("button", { name: /Sort by Return/ }));
    expect(order()).toEqual(["Idea 2", "Idea 1", "Idea 4", "Idea 3"]);
    expect(within(list).getByRole("button", { name: /Sort by Return/ }).closest("[aria-sort]")).toHaveAttribute("aria-sort", "descending");
    fireEvent.click(within(list).getByRole("button", { name: /Sort by Return/ }));
    expect(order()).toEqual(["Idea 4", "Idea 1", "Idea 2", "Idea 3"]);
  });

  it("the sorted order picks which 5 show and carries into Show all", async () => {
    serve(); show();
    const list = await board();
    fireEvent.click(within(list).getByRole("button", { name: /Sort by Return/ }));
    fireEvent.click(within(list).getByRole("button", { name: /Sort by Return/ }));  // worst first
    expect(within(list).getAllByRole("button", { name: /^Open Idea/ })[0]).toHaveTextContent("Idea 57");
    fireEvent.click(within(list).getByRole("button", { name: "Show all 8" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByRole("row")[1]).toHaveAccessibleName("Idea 57");
    fireEvent.click(within(dialog).getByRole("button", { name: /Sort by Days/ }));
    expect(within(dialog).getAllByRole("row").at(-1)).toHaveAccessibleName("Idea 6");  // 0 days last
  });

  it("shows at most 5 board rows and a Show all", async () => {
    serve(); show();
    const list = await board();
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    expect(within(list).getByRole("button", { name: "Show all 8" })).toBeInTheDocument();
  });

  it("broken row shows the rose chip with its days under the range", async () => {
    serve(); show();
    expect(within(await board()).getByText("Broken 11/10d")).toHaveClass("text-rose-300");
  });

  it("waiting idea shows record-starts text, not 0%", async () => {
    serve(); show();
    fireEvent.click(within(await board()).getByRole("button", { name: "Show all 8" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Record starts next trading day")).toBeInTheDocument();
  });

  it("missing vs QQQ shows —", async () => {
    serve(); show();
    fireEvent.click(within(await board()).getByRole("button", { name: "Show all 8" }));
    const cells = within(await screen.findByRole("dialog")).getByRole("row", { name: /Idea 7/ });
    expect(within(cells).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("stale payload shows its as-of and stale", async () => {
    serve({ ...BOARD, stale: true }); show();
    expect(await screen.findByText(/as of Dec 8 · stale/)).toBeInTheDocument();
  });

  it("dates the board by its data, not by when the job ran", async () => {
    serve({ ...BOARD, as_of: "2026-12-11T23:00:00+00:00", data_as_of: "2026-12-08", stale: true }); show();
    expect(await screen.findByText(/as of Dec 8 · stale/)).toBeInTheDocument();
  });

  it("an idea the job could not read says so", async () => {
    serve({ ...BOARD, board: [row(9, { status: "pending", error: "RuntimeError" })] }); show();
    fireEvent.click(within(await board()).getByRole("button", { name: /Open Idea 9/ }));
    expect(await screen.findByText(/Not read tonight: RuntimeError/)).toBeInTheDocument();
  });

  it("the graveyard opens to every removed idea", async () => {
    const graveyard = Array.from({ length: 7 }, (_, i) => ({ id: `idea-${100 + i}`, label: `Gone ${i}`, why: "untracked", at: null }));
    serve({ ...BOARD, graveyard }); show();
    const card = await screen.findByRole("region", { name: "Graveyard" });
    fireEvent.click(within(card).getByRole("button", { name: "Open Graveyard" }));
    expect(within(await screen.findByRole("dialog")).getByText("Gone 6")).toBeInTheDocument();
  });

  it("a Muse trial says where it comes from and when it is stale", async () => {
    serve({ ...BOARD, trials: [...BOARD.trials,
      { id: "uw-flow", name: "UW flow", n: 9, needed: 60, unit: "observations", status: "recording",
        score: 0.4, score_label: null, source: "muse", stale: true }] });
    show();
    const card = await screen.findByRole("region", { name: "Trials" });
    expect(within(card).getByText("UW flow · Muse · stale")).toBeInTheDocument();
    expect(within(card).getByText("Weekend fade")).toBeInTheDocument();
  });

  it("the trials card opens to every trial past the 5-row peek", async () => {
    const hub = (id: string, name: string) => ({ id, name, n: 1, needed: 40, unit: "forward trades", status: "recording", score: 0.1, score_label: null, source: "hub" });
    const muse = (id: string, name: string) => ({ id, name, n: 1, needed: 20, unit: "sessions", status: "recording", score: 0.1, score_label: null, source: "muse" });
    serve({ ...BOARD, trials: [hub("leaps", "LEAPS shadow"), hub("level-watcher", "Level watcher"), hub("weekend-fade", "Weekend fade"),
                               muse("retest-short", "Breakdown-retest short shadow"), muse("dissonance-gauge", "Dissonance gauge shadow"),
                               muse("uw-flow", "UW flow")] });
    show();
    const card = await screen.findByRole("region", { name: "Trials" });
    expect(within(card).queryByText("UW flow")).toBeNull();  // 6th, past the peek
    expect(within(card).getByText("Dissonance gauge shadow · Muse")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Open Trials" }));
    expect(within(await screen.findByRole("dialog")).getByText("UW flow · Muse")).toBeInTheDocument();
  });

  it("filing reads card shows n/needed and spread", async () => {
    serve({ ...BOARD, counts: { ...BOARD.counts, filing_n: 7, filing_needed: 40 },
      filings: [
        { id: "classifications", name: "Classifications vs SPY", source: "hub", n_graded: 7, needed: 40, spread_20: 1.234,
          spread_60: null, vs_qqq_20: -0.5, band: null, verdict: "too early", pass_bar: 0.5, unit: "%" },
        { id: "classifications-free", name: "Free model (NVIDIA) vs SPY", source: "hub", n_graded: 2, needed: 40,
          spread_20: null, spread_60: null, vs_qqq_20: null, band: null, verdict: "too early", pass_bar: 0.5, unit: "%" },
        { id: "valuation-debates", name: "Valuation debates", source: "hub", n: 3, needed: 30, status: "recording",
          score: 0.6666666666666666, score_label: "pass rate" }] });
    show();
    const card = await screen.findByRole("region", { name: "Filing reads" });
    expect(within(card).getByText("7/40")).toBeInTheDocument();
    expect(within(card).getByText("+1.2% at 20d")).toBeInTheDocument();
    expect(within(card).getByText("Valuation debates")).toBeInTheDocument();
    expect(within(card).getByText("0.67")).toBeInTheDocument();  // scores are rounded
    fireEvent.click(within(card).getByRole("button", { name: "Open Filing reads" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getAllByText(/too early/)).toHaveLength(2);  // one per classifier
    expect(within(dialog).getByText("−0.5%")).toBeInTheDocument();
    expect(within(dialog).getByRole("heading", { name: "Free model (NVIDIA) vs SPY" })).toBeInTheDocument();
  });

  it("the All ideas card shows no borrowed count", async () => {
    serve(); show();
    const card = await screen.findByRole("region", { name: "All ideas" });
    expect(within(card).queryByText("8")).toBeNull();
  });

  it("row click opens the full view with what it is, how it's going, what it needs", async () => {
    serve(); show();
    fireEvent.click(within(await board()).getByRole("button", { name: /Open Idea 57/ }));
    const dialog = await screen.findByRole("dialog");
    for (const h of ["What it is", "How it's going", "What it needs"])
      expect(within(dialog).getByRole("heading", { name: h })).toBeInTheDocument();
    expect(within(dialog).getByText("Hindsight-selected")).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByText("2026-12-08")).toBeInTheDocument());
  });

  it("carries no dollar figures for a visitor", async () => {
    serve(); show();
    await board();
    expect((document.body.textContent ?? "").split("$1M").join("")).not.toMatch(/\$\d/);  // "$1M" is the book's name
  });

  it("keeps every old Ideas view one click away", async () => {
    serve(); show();
    fireEvent.click(await screen.findByRole("button", { name: "Open All ideas" }));
    expect(await screen.findByText("every idea body")).toBeInTheDocument();
  });

  it("shows trials and the graveyard", async () => {
    serve(); show();
    expect(within(await screen.findByRole("region", { name: "Trials" })).getByText("Weekend fade")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Graveyard" })).getByText("Oil baskets")).toBeInTheDocument();
  });

  it("says when the board has not been built yet", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "not built" }), { status: 503 })));
    show();
    expect(await screen.findByText(/not been built yet/)).toBeInTheDocument();
  });
});

describe("a payload without a board", () => {
  it("reads as not built instead of crashing", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({}), { status: 200 })));
    show();
    expect(await screen.findByText(/not been built yet/)).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
