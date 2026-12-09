# Strategy Lab: stocks tab and test registry, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Merge Ideas into Strategies as **Strategy Lab**. Its new Stocks tab shows every stock test on one
board: each idea's backtest-range status against SPY and QQQ, the Muse trials, the filing reads, and the
graveyard. On top of that, the paper books get roles, and ideas that go Broken are demoted.

**Architecture:** a pure package, `tradehub/stock_lab/`, does the range math, kind classification and board
building. A nightly cron job writes snapshot `stock_lab`. A new router serves it read-only. Muse pushes trial
snapshots through a machine-key route. The frontend gets a tabbed `StrategyLab` page that reuses `shared.tsx`
blocks. No migration: demotion uses the existing `book_activations` and switch rows.

**Tech Stack:** Python 3.11, FastAPI, pandas/numpy, pytest (repo `.venv`); React + TypeScript, recharts,
vitest.

**Spec:** `docs/superpowers/specs/2026-12-08-strategy-lab-stocks-design.md`

## Global Constraints

- Paper only. No order controls on the page. Account-derived dollars only for the signed-in admin; public
  routes return percentages.
- No migration. Snapshots live in `/cache` through `tradehub/snapshots.py`.
- DESIGN-RULES.md hard rules 1–12. At most 5 rows per list, with "Show all" → `FullView`. About 60 words of
  visible prose per view. A missing figure is "—". Stale data shows its as-of.
- Range thresholds: On track ≥ p50; Lagging between p5 and p50; **Broken = under p5 for 10 trading days in
  a row**. Horizons k = 1..60 trading days, rolling at 60 after that.
- Excess = `(1+idea)/(1+benchmark) − 1` on cumulative fractions.
- Per-trade pass bars: equity signals +0.10% net excess per trade vs SPY; R setups +0.10R; filing reads +0.50%
  at +20 trading days (improved minus deteriorated).
- Muse snapshots are stale after 2 weekdays. Their status is one of running | paused | killed | promoted |
  complete.
- Never write secrets or Kevin's email. Commits end with `Co-Authored-By: Claude Opus 5.5
  <noreply@anthropic.com>`.
- The PR body carries the DESIGN-RULES checklist, plus screenshots at 1440×900 and 375px.
- Container memory limit (1000 MiB): the job processes one idea at a time and reads named columns only.

## Review Focus

1. **A new idea that has gone live but has no `idea_shadow_days` row yet** should read "Record starts next
   trading day", never On track or 0%. Pinned in Task 1 (`test_status_no_live_days`) and Task 6.
2. **A snapshot older than its window** (job failed overnight) should still show, with "as of <date> ·
   stale". It must never be shown as live or dropped. Pinned in Task 4 (`test_stocks_stale_snapshot_shown`)
   and Task 6.
3. **A Muse POST with a missing field, extra field, non-numeric stat, or bad status** should get a 422 and
   store nothing. Pinned in Task 7.
4. **A demotion that runs twice** (job rerun the same evening) should write one switch row and one alert, not
   two. Pinned in Task 10 (`test_demote_idempotent`).
5. **An idea killed or untracked mid-trial** should leave the board for the graveyard, and the demoter should
   never touch it. Pinned in Task 3 (`test_board_graveyard`) and Task 10.

---

## Phase 1: the board for the lab picks

### Task 1: Range math

**Files:**
- Create: `tradehub/stock_lab/__init__.py` (empty), `tradehub/stock_lab/range.py`
- Test: `tests/test_stock_lab_range.py`

**Interfaces:**
- Produces:
  - `ConePoint = TypedDict("ConePoint", {"k": int, "p5": float, "p50": float, "p95": float})` (excess in %).
  - `cone(curve: list[dict]) -> list[ConePoint]`. `curve` is a stored `result.curve` with rows
    `{t: "YYYY-MM-DD", idea: pct, benchmark: pct}` (cumulative %). It returns k = 1..60, or `[]` when there
    are fewer than 3 points.
  - `live_excess(rows: list[dict]) -> list[float]`. `rows` are `idea_shadow_days` rows `{day, ret, bench}`
    (daily fractions). It returns cumulative excess % at each day k = 1..n.
  - `range_status(live: list[float], cone: list[ConePoint]) -> dict` →
    `{"status": "on_track"|"lagging"|"broken"|"pending"|"waiting", "under_days": int, "k": int, "pct": float|None}`.

Algorithm for `cone`, which the signature doesn't fix:
- Step size: `step = busday_count(first.t, last.t) / (len(curve) − 1)`, in trading days per point.
- For each k, `m = max(1, round(k / step))`.
- For every i, take the excess of growth from point i to point i+m: `((1+idea_{i+m})/(1+idea_i)) /
  ((1+bench_{i+m})/(1+bench_i)) − 1`.
- Take the 5th, 50th and 95th percentiles of those (`numpy.percentile`) and scale by `k / (m·step)` so that
  k sits on the right horizon.

For `range_status` past day 60: compare the trailing-60-day live excess with `cone[59]`. `under_days` counts
the consecutive most recent days under p5.

- [ ] **Step 1: Write the failing tests**

```python
def test_cone_flat_curve_is_zero_width():  # idea == benchmark every point
    c = cone(_curve([0.0] * 40, [0.0] * 40)); assert len(c) == 60 and all(p["p5"] == p["p95"] == 0 for p in c)
def test_cone_too_short_is_empty(): assert cone(_curve([1, 2], [1, 2])) == []
def test_status_on_track(): assert range_status([0.5] * 5, _cone(p5=-1, p50=0, p95=1))["status"] == "on_track"
def test_status_lagging_nine_days_under(): assert range_status([-2] * 9, _cone(-1, 0, 1)) == {"status": "lagging", "under_days": 9, "k": 9, "pct": -2}
def test_status_broken_ten_days_under(): assert range_status([0.2] + [-2] * 10, _cone(-1, 0, 1))["status"] == "broken"
def test_status_no_live_days(): assert range_status([], _cone(-1, 0, 1))["status"] == "waiting"
def test_status_no_cone_is_pending(): assert range_status([0.1], [])["status"] == "pending"
def test_live_excess_compounds(): assert live_excess([{"day": "d1", "ret": 0.01, "bench": 0.0}, {"day": "d2", "ret": 0.01, "bench": 0.01}]) == pytest.approx([1.0, 1.0])
def test_status_past_sixty_uses_trailing_window(): ...  # 70 live days, first 10 deep under, last 60 at p50 -> on_track
```

`_curve` and `_cone` are small helpers in the test file.

- [ ] **Step 2: Run them and see them fail.** Run `.venv/bin/pytest tests/test_stock_lab_range.py -q`.
  Expected: ImportError.
- [ ] **Step 3: Implement the four functions in `tradehub/stock_lab/range.py`.**
- [ ] **Step 4: Run them and see them pass.** Same command. Expected: all pass.
- [ ] **Step 5: Commit** with the message `Strategy Lab: backtest range math`.

### Task 2: Kind classification

**Files:**
- Create: `tradehub/stock_lab/kinds.py`, `tests/fixtures/stock_lab_specs.json`
- Test: `tests/test_stock_lab_kinds.py`

**Interfaces:**
- Produces: `kind_of(spec: dict) -> Literal["hold", "timed", "option"]`.
  - `option` when the spec has option legs.
  - `timed` when its rules can take it out of the market (an `exit` group, or an `enter` group whose
    conditions are not always on). Read `tradehub/workshop/spec.py` `Rules` and `OptionLeg` for the shapes.
  - `hold` otherwise.

- [ ] **Step 1: Build the fixture.** Export the live run specs, read-only:
  `ssh deploy@40.160.91.131 "docker exec hubdb-db psql -U postgres --csv -c \"select distinct on (idea_id) idea_id, spec from idea_runs where idea_id in (16,17,33,38,39,42,45,47,51,54,57,58) order by idea_id, created_at desc\""`.
  Save it as `{id: spec}` JSON.
- [ ] **Step 2: Write the failing test**

```python
def test_live_ideas_kinds():
    specs = json.loads(Path("tests/fixtures/stock_lab_specs.json").read_text())
    got = {int(k): kind_of(v) for k, v in specs.items()}
    assert got[16] == "option" and got[42] == "timed"
    assert all(got[i] == "hold" for i in (17, 33, 38, 39, 45, 47, 51, 54, 57, 58))
```

- [ ] **Step 3: Run it and see it fail.** Run `.venv/bin/pytest tests/test_stock_lab_kinds.py -q`. Expected:
  ImportError.
- [ ] **Step 4: Implement `kind_of`.** If a fixture spec contradicts the expected kinds, stop and report the
  spec rather than bending the rule.
- [ ] **Step 5: Run it and see it pass, then commit** with the message `Strategy Lab: idea kinds`.

### Task 3: Registry and board builder

**Files:**
- Create: `tradehub/stock_lab/registry.py`, `tradehub/stock_lab/board.py`
- Test: `tests/test_stock_lab_board.py`

**Interfaces:**
- Consumes: Task 1 `cone`, `live_excess`, `range_status`; Task 2 `kind_of`.
- Produces:
  - `@dataclass(frozen=True) LabEntry(id: str, label: str, kind: str, source: str, spec: str | None, prereg_at: str | None, unit: str, pass_bar: float | None, plan_sd: float | None, family: int = 1)`.
  - `TRIAL_ENTRIES: list[LabEntry]` holds the equity hub trials, whose ids are those of
    `strategies.TRIALS`: `leaps`, `band-crossing`, `level-watcher`, `valuation-debates`, `weekend-fade`.
    Each has `source=f"trial:{id}"`.
  - `workshop_entry(idea: dict, spec: dict) -> LabEntry`, with id `f"idea-{id}"` and source
    `f"workshop:{id}"`.
  - `build_board(ideas: list[dict], specs: dict[int, dict], curves: dict[int, list[dict]], shadow: dict[int, list[dict]], qqq: dict[str, float], trials: list[dict], now: datetime) -> dict`.
    It returns:

```
{"as_of": iso, "books": {"main": [{t, book_pct, spy_pct, qqq_pct}], "big": [...]},
 "counts": {"on_track", "lagging", "broken", "trials_recording", "filing_n", "filing_needed"},
 "board": [{"id", "idea_id", "label", "kind", "book", "days", "return_pct", "vs_spy", "vs_qqq",
            "status", "under_days", "cone": [ConePoint], "live": [float], "hindsight": bool,
            "claim": {...} | None, "critic": {...} | None, "as_of"}],
 "trials": [served trial rows + {"source": "hub"}], "filings": [], "graveyard": [{"id", "label", "why", "at"}]}
```

Details:
- The board holds ideas that are live or tracking with a live book. It is sorted broken first, then by
  `under_days` descending, then by `days` descending.
- `vs_qqq` compounds live `ret` against the `qqq` daily returns on the same days.
- Killed or untracked ideas go to `graveyard` with why `killed` or `untracked`.
- `books` are the paper-book curves rebuilt from the sum of each book's ideas. If that's not derivable from
  this input, leave them `[]` and Task 4 fills them from `/api/portfolio` history (builder's call, noted in
  the PR).

- [ ] **Step 1: Write the failing tests:**
  - `test_board_orders_broken_first`
  - `test_board_vs_spy_and_qqq` (2 days, ret 1%, spy 0%, qqq 2% → vs_spy ≈ +2.01, vs_qqq ≈ −1.99)
  - `test_board_graveyard` (killed idea → graveyard only; untracked idea likewise)
  - `test_board_waiting_idea` (live idea, no shadow rows → status `waiting`, return_pct None)
  - `test_board_counts`
  - `test_trial_entries_match_served_ids`: every `TRIAL_ENTRIES` id is in `{t[0] for t in strategies.TRIALS}`
- [ ] **Step 2: Run them and see them fail.** Run `.venv/bin/pytest tests/test_stock_lab_board.py -q`.
- [ ] **Step 3: Implement `registry.py` and `board.py`.**
- [ ] **Step 4: Run them and see them pass, then commit** with the message `Strategy Lab: registry and
  board`.

### Task 4: Nightly job and read API

**Files:**
- Create: `tradehub/scripts/stock_lab_run.py`, `tradehub/api/routers/lab.py`
- Modify: `tradehub/api/main.py:189-197` (import and include `lab.router`)
- Test: `tests/test_stock_lab_api.py`

**Interfaces:**
- Consumes: Task 3 `build_board`; `workshop.store.live_ideas`, `tracked_ideas`, `list_ideas`, `shadow_days`,
  `get_run`; `workshop.data.closes(["QQQ"], start)`; `strategies.strategies_trials`.
- Produces:
  - Snapshot name `stock_lab`, holding Task 3's payload.
  - `GET /api/lab/stocks` → the payload plus `{"stale": bool, "as_of"}`. Stale is computed when `as_of` is
    more than 1 weekday old, and the snapshot is read with `max_age_seconds=30*86400`.
  - `GET /api/lab/stocks/{entry_id}` → one board row plus its daily table (`shadow` rows with day, ret,
    bench, spy) and its `spec_link`.
  - Public responses carry no dollar fields; `books` are percentages.
- `run(now, supa, *, closes=data.closes) -> dict` writes the snapshot and returns the payload.
  `main() -> int` is the CLI.

- [ ] **Step 1: Write the failing tests** using `tests/workshop_fake.py` and a tmp `TRADEHUB_SNAPSHOT_DIR`:
  - `test_run_writes_snapshot`
  - `test_stocks_endpoint_reads_snapshot`
  - `test_stocks_stale_snapshot_shown`: as_of 3 weekdays old → 200, `stale: true`, rows present
  - `test_stocks_no_snapshot_is_503_with_message`
  - `test_entry_detail_404_unknown`
  - `test_public_payload_has_no_dollars`: no key containing `usd`, `equity` or `notional`
- [ ] **Step 2: Run them and see them fail.** Run `.venv/bin/pytest tests/test_stock_lab_api.py -q`.
- [ ] **Step 3: Implement the job and router, and register the router.**
- [ ] **Step 4: Run them and see them pass.** Then run the full suite with `.venv/bin/pytest -q -x`.
  Expected: no new failures.
- [ ] **Step 5: Commit** with the message `Strategy Lab: nightly job and read API`. The PR body carries the
  cron line Claude installs after deploy, which mirrors weekend-fade:
  `45 22 * * 1-5 docker exec stack-tradehub-1 python -m tradehub.scripts.stock_lab_run >> /home/deploy/stock-lab.log 2>&1`.

### Task 5: Page merge and redirects

**Files:**
- Create: `market_sentiment_tool/src/pages/StrategyLab.tsx`
- Modify: `market_sentiment_tool/src/App.tsx`:
  - nav: one item `{ to: "/lab", label: "Strategy Lab" }` replaces Ideas and Strategies
  - routes: `/lab`, `/strategies` → `/lab?tab=markets`, `/ideas` → `/lab?tab=stocks`; `/ideas/:id` is kept
- Test: `market_sentiment_tool/src/pages/StrategyLab.test.tsx`

**Interfaces:**
- Consumes: the default export of `pages/Strategies.tsx`, rendered unchanged as the markets tab.
- Produces: `StrategyLab`, with a `?tab=markets|stocks` search param (default `stocks`) and a `Segments`
  control labelled "Prediction markets" / "Stocks". The Stocks tab renders `StocksTab` from Task 6.

- [ ] **Step 1: Write the failing tests:**
  - `renders Stocks by default`
  - `?tab=markets renders the existing Strategies content`
  - `/ideas redirects to stocks tab`
  - `/strategies redirects to markets tab`
- [ ] **Step 2: Run them and see them fail.** Run `cd market_sentiment_tool && npx vitest run src/pages/StrategyLab.test.tsx`.
- [ ] **Step 3: Implement it.** Update any `Strategies.test.tsx` and `Ideas.test.tsx` route assertions that
  the redirect breaks. Don't delete their component tests.
- [ ] **Step 4: Run them and see them pass.** Run `npx vitest run && npm run typecheck`.
- [ ] **Step 5: Commit** with the message `Strategy Lab: merge Ideas into Strategies`.

### Task 6: Stocks tab

**Files:**
- Create: `market_sentiment_tool/src/pages/lab/StocksTab.tsx`, `pages/lab/RangeChart.tsx`,
  `pages/lab/types.ts`
- Test: `market_sentiment_tool/src/pages/lab/StocksTab.test.tsx`

**Interfaces:**
- Consumes: `GET /api/lab/stocks` and `/api/lab/stocks/{id}` (Task 4); `DashCard`, `PeekRows`, `PEEK`,
  `Spark`, `Fig` from `pages/portfolio/shared.tsx`; `FullView` from `components/Panel.tsx`.
- Produces:
  - `StocksTab()`.
  - `RangeChart({ cone, live, spy?, qqq? })`: a recharts area for p5–p95, a line for p50, a solid live line,
    and dashed SPY and QQQ lines.

The layout follows the spec's "The page" section, top to bottom:
1. Book graph (Main, $1M vs dashed SPY and QQQ).
2. Five DashCards: On track, Lagging, Broken, Trials, Filing reads.
3. Board: `PeekRows` with 5 rows and "Show all 12" → `FullView` table. Columns: idea, kind, days, return,
   vs SPY, vs QQQ, status chip, range spark.
4. A three-card row: Trials, Filing reads ("—" in phase 1), Graveyard.

Status chips:
- On track: emerald
- Lagging: amber
- Broken n/10d: rose
- Waiting: "Record starts next trading day", slate
- Pending: "Range pending", sky

A row click opens a `FullView` with three blocks: **What it is** (rule line, holdings, origin, the
"Hindsight-selected" chip, a spec link, and the note "range is in-sample"), **How it's going** (RangeChart,
claim figure, daily table) and **What it needs** (Broken countdown or pass bar, next checkpoint, critic).

The admin-only **Workshop** DashCard opens a `FullView` with the existing Ideas page body (New idea, needs
label, latest activity, sector tone), so no admin detail is lost (rule 6).

In visible copy, any `Lab\d? (static|wrap|spread_gate)` prefix renders as "sweep".

- [ ] **Step 1: Write the failing tests** against a mocked payload:
  - `shows at most 5 board rows and a Show all`
  - `broken row shows rose chip with n/10d`
  - `waiting idea shows record-starts text, not 0%`
  - `stale payload shows as-of and stale`
  - `missing vs_qqq shows —`
  - `row click opens full view with the three blocks`
  - `no $ figures when not admin`
  - `Workshop card only for admin`
- [ ] **Step 2: Run them and see them fail.** Run `npx vitest run src/pages/lab`.
- [ ] **Step 3: Implement it.**
- [ ] **Step 4: Run them and see them pass.** Run `npx vitest run && npm run typecheck`. Then preview
  `/lab` at 1440×900 and at 375px, and confirm there is no scroll past one screen and no horizontal scroll.
  Capture both screenshots for the PR.
- [ ] **Step 5: Commit** with the message `Strategy Lab: Stocks tab`. Open phase-1 PR with the DESIGN-RULES
  checklist and screenshots.

## Phase 2: Muse feed, filing reads, bands

### Task 7: Muse trial snapshot route

**Files:**
- Modify:
  - `tradehub/api/machine_keys.py:21` (add `"trials:write"` to `ALLOWED_SCOPES`)
  - `market_sentiment_tool/src/pages/MachineKeys.tsx:32` (add to `ALL_SCOPES`)
  - `tradehub/api/routers/machine.py` (new route)
- Test: `tests/test_machine_trial_snapshot.py`

**Interfaces:**
- Produces: `POST /api/v1/lab/trial-snapshot`. It authenticates with bearer machine key and scope
  `trials:write`, with rate limit and audit the same as `machine_record_classification`. The body is the
  strict pydantic model `_TrialSnapshotIn` (`extra="forbid"`):
  - `trial_id: str` matching `^[a-z0-9-]{3,40}$`
  - `name: str`
  - `status: Literal["running", "paused", "killed", "promoted", "complete"]`
  - `as_of: date`
  - `sessions_done: int`, `sessions_target: int`, `obs_count: int`, `obs_target: int`
  - `stats: dict[str, float | None]`
  - `latest: {date: date, value: float | None, detail: str | None}`
  - `gates: {promote: str, kill: str}`
  - `series: list[{date: date, value: float}]`, full history, at most 2000 entries

  It writes snapshot `muse_trial_<trial_id>` and returns `{"stored": trial_id, "as_of"}`.
- `stock_lab_run` adds every `muse_trial_*` snapshot to `trials` with `source: "muse"`, and sets
  `stale: true` past 2 weekdays.

- [ ] **Step 1: Write the failing tests:**
  - `test_snapshot_stored`
  - `test_wrong_scope_403`
  - `test_extra_field_422_nothing_stored`
  - `test_string_stat_422`
  - `test_bad_status_422`
  - `test_board_includes_muse_trial_and_marks_stale`
- [ ] **Step 2: Run them and see them fail.** Run `.venv/bin/pytest tests/test_machine_trial_snapshot.py -q`.
- [ ] **Step 3: Implement it.**
- [ ] **Step 4: Run them and see them pass, then commit.** Write
  `docs/muse-handover-trial-snapshots.md`, about 15 lines: the route, the body, the scope, "send the full
  series each run", and the three trial ids `retest-short`, `uw-flow` and `dissonance-gauge`. Kevin passes
  it to Muse and mints the key.

### Task 8: Band parameters per kind

**Files:**
- Modify: `tradehub/edge_stats.py` (`_rho`, `band`, `verdict` and `first_verdict` gain keyword params
  `plan_sd: float = PLAN_SD` and `min_edge: float = MIN_EDGE`; defaults keep 15m behaviour)
- Test: `tests/test_edge_stats.py` (add to it)

- [ ] **Step 1: Write the failing tests:**
  - `test_band_defaults_unchanged`: the band for a fixed input equals the value recorded before the change
  - `test_band_plan_sd_scales`: halving plan_sd narrows the band at PLAN_N
- [ ] **Step 2: Implement it, run the tests and the whole 15m suite**
  (`.venv/bin/pytest -q -k "fifteen or edge or scoreboard"`). Expected: no change. Commit.

### Task 9: Filing reads and per-trade bands

**Files:**
- Create: `tradehub/stock_lab/filings.py`
- Modify: `tradehub/stock_lab/board.py`, `tradehub/scripts/stock_lab_run.py`, `pages/lab/StocksTab.tsx`
- Test: `tests/test_stock_lab_filings.py`, plus additions to `StocksTab.test.tsx`

**Interfaces:**
- Consumes: `valuation.classifications` rows `{ticker, classification, as_of}`; `workshop.data.closes`;
  `valuation.grading.authority_summary`; `band_crossing.falsifier_summary`; Task 8 `band(..., plan_sd=...)`.
- Produces:
  - `grade_classifications(rows: list[dict], closes: pd.DataFrame, today: date) -> dict`. Its keys:
    - `n_graded`: names with +20 trading days of closes
    - `spread_20`, `spread_60`: improved minus deteriorated, excess vs SPY, in %
    - `vs_qqq_20`
    - `band`: `[lo, hi]` on per-name excess (improved names long, deteriorated names short), from
      `band(..., plan_sd=<in-sample SD>)` with `min_edge=0.50`
    - `verdict`
  - The board's `filings` list holds three rows: classifications, debates and guidance. The last two are as
    their gradings serve them.
  - `trials` rows with per-trade series (weekend fade, Muse retest and flow) gain a `band` field with
    `{lo, hi, verdict, pass_bar, unit}`, using their per-kind bars. The Muse rows also keep their own `gates`
    text verbatim and are labelled "hub band".

- [ ] **Step 1: Write the failing tests:**
  - `test_grade_needs_20_days`: a name classified 5 days ago isn't graded
  - `test_spread_sign`: improved up 3% and deteriorated down 1% vs SPY → spread +4
  - `test_band_drop_when_hi_below_bar`
  - vitest: `filing reads card shows n/needed and spread`
- [ ] **Step 2: Run them and see them fail. Step 3: Implement it. Step 4: Run them and see them pass** (pytest
  plus `npx vitest run && npm run typecheck`). **Step 5: Commit**, and open the phase-2 PR with screenshots.

## Phase 3: books by role, demotion (Kevin's go 2026-12-08, paper only)

### Task 10: Book roles and Broken demotion

**Files:**
- Create: `tradehub/stock_lab/books.py`, `tradehub/scripts/lab_book_roles.py`
- Modify: `tradehub/scripts/stock_lab_run.py`
- Test: `tests/test_stock_lab_books.py`

**Interfaces:**
- Consumes: `workshop.store.activations`, `set_auto_book(supa, book, idea_id, on, by)`, which writes the
  switch row; `closing_activations` then closes the shares. Also `gate_alerts.write_gate_alert` and Task 2
  `kind_of`.
- Produces:
  - `ROLE = {"hold": "big", "timed": "main", "option": "main"}`.
  - `role_moves(activations_by_book: dict[str, list[dict]], kinds: dict[int, str]) -> list[tuple[str, int]]`
    lists the (book, idea_id) pairs to switch off, where an idea is live on the book its kind doesn't
    belong to. It never adds an idea to a book; going live on the right book stays the existing go-live
    path.
  - `lab_book_roles.py` defaults to a dry run that prints the moves. `--apply` calls
    `set_auto_book(..., False, by="strategy-lab:roles")`.
  - `demotions(board: list[dict], activations_by_book) -> list[tuple[str, int]]` lists the (book, idea_id)
    pairs where the row is `broken` and the activation is on, not killed, and not already switched off by
    `strategy-lab:broken`.
  - In `stock_lab_run`, for each demotion it calls `set_auto_book(..., False, by="strategy-lab:broken")` and
    `write_gate_alert(family="stock-lab", version=f"idea-{id}", event="broken", ...)`. A row that has been
    On track for ≥ 60 days writes `event="on_track_60"`. That is an alert only: promoting a hold idea stays
    Kevin's go-live tap until a pass rule for holds is preregistered.

- [ ] **Step 1: Write the failing tests:**
  - `test_role_moves_hold_off_main`: idea 33 (hold), live on main and big → `[("main", 33)]`
  - `test_role_moves_option_off_big`: idea 16 (option), live on big only → `[("big", 16)]`. Note this turns
    the covered call off entirely, so the PR must flag it.
  - `test_demote_broken_only`
  - `test_demote_idempotent`: a second run produces no moves and no second alert
  - `test_demote_skips_killed_and_untracked`
  - `test_dry_run_writes_nothing`
- [ ] **Step 2: Run them and see them fail. Step 3: Implement it. Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit.** The PR body lists the dry-run output from production, read-only, and states that
  ideas 16 (covered call, big only) and 42 (ASML, on both) need a Main activation via go-live before roles
  are applied, so they aren't simply switched off. Claude runs `--apply` only after Kevin reads that list.

## Out of this plan

- New kinds (FIN 559 earnings drift, Doomsday vol-targeting, options structures): each gets its own prereg
  spec through a brainstorm, then one registry entry plus its job.
- Porting the Muse runners into the hub: no. The running trials stay on Muse until their checkpoints, and new
  trials start in the hub.
