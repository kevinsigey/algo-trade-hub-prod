# Strategy Lab: stocks tab and one test registry (design)

Agreed with Kevin 2026-12-08 (brainstorm in session "Ideas page redesign"). Build only on Kevin's go.

## Why

Kevin can't tell where his stock ideas live or how they are doing. They are spread over the Ideas page
(Workshop ideas on the paper books), the Strategies page (hub trials) and the Muse VM (three shadows the hub
never shows). He wants one page that he can *look at*, not operate: for every idea, what it is, how its paper
trading is going, and what it needs to pass. It should work the way the 15-minute test board does.

## Goals

1. One page, **Strategy Lab**, made by merging the Ideas page into the Strategies page. It has two tabs,
   **Prediction markets** (today's Strategies content, unchanged) and **Stocks** (new). `/ideas` and
   `/strategies` redirect to it. `/ideas/:id` stays as the idea record.
2. Every stock or equity test sits on one board, fed from one registry: the Workshop ideas on paper books,
   the hub trials (LEAPS, band-crossing, level watcher, valuation debates, weekend fade), the Muse VM shadows
   (retest-short, Unusual Whales flow, dissonance gauge) and the filing reads.
3. Buy-and-hold ideas get a metric that can say something within weeks: **is it behaving like its backtest
   promised?** The same test serves as their pre-stated sell rule.
4. Every figure is shown against both **SPY and QQQ**.
5. Adding a new strategy kind (FIN 559 event studies and post-earnings drift, Doomsday, options, others)
   takes one preregistered spec plus one registry entry.
6. Filing reads: grade whether the calls made from company documents (forward-file classifications,
   valuation debate verdicts, guidance band crossings) predict later returns.

## Non-goals

- No order controls anywhere on the page. It measures; Kevin and the existing paths trade.
- No change to how ideas are traded, to the books, or to what the autotrader does. The one exception is the
  Broken exit (below), and that waits on Kevin's separate go (see "Open for Kevin").
- No change to the 15-minute board or the Kalshi content beyond moving it under a tab.
- No migration in phases 1 and 2.

## Anti-goals (a failure even if it works)

- A long scroll or a wall of text. DESIGN-RULES hard rules 1–12 apply, the 5-row cap included.
- "Years to a verdict" or any figure that is true but useless to Kevin.
- Showing stale Muse or snapshot data as live. Every number carries its as-of; a missed session shows as
  missed.
- Hiding that the lab picks were selected with hindsight.

## Constraints

- Paper only. Account-derived dollars are admin-only (rule 12); public routes show percentages.
- Migrations need Kevin's go, and none is planned. Muse data arrives as a file-backed snapshot through
  `tradehub/snapshots.py`.
- Muse authenticates with a machine key and a new scope, `trials:write`, minted by Kevin in the admin UI.
  No secrets are written by us.
- Container memory limit: nightly jobs compute the ranges and grades and write snapshots; the API only reads.
- Tests: repo `.venv` pytest, `npm run typecheck` and vitest. The PR body carries the DESIGN-RULES checklist
  and screenshots at 1440×900 and 375px.

## Approaches considered

1. **One registry, one board, built in phases (chosen).** A Python list of entries, mirroring `RawShadow` in
   `tradehub/fifteen_candidates.py` and `TRIALS` in `tradehub/api/routers/strategies.py`, served by one
   endpoint. New kinds are one entry away.
2. **Reskin only:** restyle the current Ideas page over `/api/ideas` and `/api/strategies/trials`, with bands
   computed in the browser. Fastest, but there is no registry and no Muse data, and the next kind needs
   new page code.
3. **Keep Ideas and Strategies as separate pages.** Rejected by Kevin: it repeats the same ideas in two
   places.

## How each kind is scored

| Kind | Examples | Headline | Pass / leave |
|---|---|---|---|
| `hold` (static, wrap) | discount retailers, XLU+XLV, chip wraps, GLD, commodities | **Backtest range status**: On track / Lagging / Broken | Broken = under the range's 5th percentile for 10 trading days in a row |
| `timed` (in/out rule) | ASML when EM is hot | range status + count of switches | Broken, or its own exit rule |
| `per_trade` | retest-short (R), UW flow (% net excess), weekend fade (%/trade), filing reads, FIN 559 events/drift | anytime band (`edge_stats.band`), family-widened, vs the kind's pass bar in its own units; P(edge>0) from shrinkage | band low end > pass bar = pass; high end < pass bar = drop |
| `option` | SPY covered call, LEAPS pairs | covered call scored as `hold`; LEAPS keeps its frozen gate | its own gate |
| `regime` | Doomsday dissonance gauge | flag-day minus neutral-day forward SPY return | its prereg checkpoint and kill line |

**Backtest range (the hold metric).** From the idea's latest backtest daily series (ret, bench, spy, the
`_usable_series` shape in `workshop/critic.py`), take every rolling window of k = 1..60 trading days of
excess return vs the idea's benchmark, and record the 5th, 50th and 95th percentiles at each k. Live day k
since go-live is plotted inside that cone.
- **On track:** at or above the 50th percentile.
- **Lagging:** between the 5th and the 50th.
- **Broken:** under the 5th for 10 trading days in a row.

Past day 60 the cone uses the 60-day window, rolling. The claim's own statistic (down-day cushion for ballast,
points a year ahead for beats_benchmark) is shown beside it, as the critic computes it now.

**Per-kind pass bars (the "+2¢" of stocks), frozen in each kind's spec:**
- per-trade equity: +0.10% net excess per trade vs SPY
- R-graded setups: +0.10R
- filing reads: +0.50% excess vs SPY at +20 days, improved minus deteriorated

`PLAN_SD` is set per kind from the in-sample spread. Muse trials keep their own frozen gates; the board
shows those gates verbatim and puts the hub band beside them, labeled "hub band", so the two never get
mixed up.

**SPY and QQQ:** every row shows excess vs both, and every chart draws both as dashed lines. An idea's own
benchmark (its prereg) still decides its status.

## The registry

`tradehub/stock_lab.py` holds a single `ENTRIES: list[LabEntry]`. Each `LabEntry` has these fields:
- `id`, `label`, `kind`
- `source`, one of `workshop:<idea_id>`, `trial:<id>`, `muse:<trial_id>` or `filings:<stream>`
- `spec` (path under `docs/superpowers/specs/` or a Muse PREREG path)
- `prereg_at`, `unit`, `pass_bar`, `plan_sd`, `family`

Workshop ideas don't need hand-written entries: every idea that is live or tracking registers automatically
from the ideas table as `hold`/`timed`/`option`, decided from its stored spec. That way the 12 lab picks
appear with no manual list.

One endpoint, `GET /api/lab/stocks`, returns:
- the paper-book curves vs SPY and QQQ (percentages)
- the status counts
- the board rows: id, label, kind, source, days or n, return, vs SPY, vs QQQ, status, cone spark points,
  band, P(edge>0), as_of, stale
- trials, filing reads and the graveyard

Detail comes from `GET /api/lab/stocks/{id}`.

Nightly job `tradehub/scripts/stock_lab_run.py` computes the cones, band reads and filing grades, and writes
the `stock_lab` snapshot. The API reads only that.

**Muse feed:** a new route, `POST /api/v1/lab/trial-snapshot` (machine key, scope `trials:write`). Its body
is `{trial_id, name, status, as_of, sessions_done, sessions_target, obs_count, obs_target, stats{label:
value}, latest{date, value, detail}, gates{promote, kill}, series[{date, value}]}`, as proposed in Muse's
2026-12-07 write-up. It is stored as snapshot `muse_trial_<id>` and goes stale after 2 weekdays.

**Filing reads grader:** this is a per-trade entry for each stream.
- Forward-file classifications (`tradehub/valuation/classifications.py`): forward return of the name vs SPY
  and QQQ at +20 and +60 trading days. The headline is improved minus deteriorated.
- Valuation debates and guidance band crossings: reuse the existing gradings (`valuation/grading.py`,
  `band_crossing.falsifier_summary`), shown as they are.

## The page (Stocks tab)

The wireframe was agreed in the conversation. From top to bottom:
1. **Live graph:** paper books (Main, $1M) vs SPY and QQQ since go-live. Dollars only for the admin.
2. **Five DashCards:** On track, Lagging, Broken, Trials recording, Filing reads n/needed.
3. **Board:** stock ideas on paper, at most 5 rows, sorted Broken first and then by days, with "Show all".
   Columns: idea, kind, days, return, vs SPY, vs QQQ, status, range spark.
4. **Bottom row:** three cards.
   - Trials (per-trade, with the band against the pass bar; Muse rows tagged "Muse"; 5 rows)
   - Filing reads
   - Graveyard (killed and untracked, one line each)

Clicking a row opens `FullView`, which answers three things:
- **What it is:** a one-line rule, its holdings, its origin, a "hindsight-selected" chip where true, and a
  spec link.
- **How it's going:** the cone chart with SPY and QQQ, the claim statistic and the daily table.
- **What it needs:** the pass bar or Broken countdown in plain words, the next checkpoint, and the critic's
  note.

At 375px it is a single column, and board rows collapse to name, status chip and spark.

Reuse `DashCard`, `PeekRows`/`PEEK`, `Spark`, `Fig` and `FullView`. The cone chart uses recharts the way
`Scoreboard.tsx` does.

The random idea sweeps are renamed from "Lab" to "sweep" in visible copy (titles stay in the data), so that
"Strategy Lab" isn't ambiguous.

## Phases

1. **Lab picks:** registry, Workshop auto-entries, cones, nightly job, endpoint, Stocks tab, page merge and
   redirects. Existing hub trials are listed as they are.
2. **Muse feed and filing reads:** POST route and scope, Muse snapshot rows, classification grader, filing
   reads card. Muse needs a short handover note, written by us and passed on by Kevin.
3. **New kinds:** one preregistered spec each. Candidates are FIN 559 earnings-event drift (Lecture 15/16
   material), Doomsday volatility targeting (realized vol, from the Dec 7 write-up F1) and options
   structures. Each lands as a registry entry.

## Decided by Kevin

- One board over everything (approach 1). Lab picks first, filing reads included.
- Muse VM work is in scope; Kevin asks Muse to send the snapshots.
- Merge Ideas into Strategies; the name is Strategy Lab (Claude's suggestion, not objected to).
- Buy-and-hold is judged by the backtest range, and Broken is their sell rule.
- Compare against SPY and QQQ.

## Claude's calls (correct if wrong)

- The cone thresholds (5th/50th percentiles, 10 days) and the per-kind pass bars above.
- Snapshots rather than tables, so there is no migration.
- Visible copy renames "Lab" sweeps to "sweep".

## Decided by Kevin later on 2026-12-08 (paper books only; phase 3 of the plan)

- **Book roles:** $1M is the hold book (hold, wrap and ballast ideas judged by the range). Main is the active
  book (timed, per-trade and options plays).
- **Demote failing ideas:** a Broken idea is switched off its book (closing its shares) with an alert.
  Passing ideas raise an alert; promoting a hold idea stays Kevin's go-live tap until a pass rule for holds is
  preregistered.
- **Muse:** the running trials stay on Muse and feed the hub until their checkpoints. New trials start in the
  hub.

## Settled after the builder check (Claude's calls, checked against code and live data 2026-12-08)

- **Range source:** none of the 12 live ideas' latest runs (all from 2026-11-02) stored the daily unseen
  `series`. Every one of them does store `result.curve`: the cumulative idea and benchmark, about 530–580
  points from 2006 or 2012 (one point roughly every 9 trading days). The cone is built from that curve. It
  uses windows of the nearest whole number of points to k days, interpolated, and needs **no engine reruns**.
  If the curve is missing, the row says "range pending".
- **Excess baseline:** plain growth ratio, idea over its own benchmark (`(1+idea)/(1+benchmark) − 1`), on both
  the backtest curve and the live record (`idea_shadow_days.ret/bench`). It is not the critic's equal-beta
  statistic, which stays beside it as the claim figure.
- **Day 0:** the first `idea_shadow_days` row (`shadow.since`), which is what the record already uses. Live
  and tracking ideas both appear. For `timed` ideas, out-of-market days count toward k, just as they do in
  the backtest curve.
- **Hindsight:** the cone comes from the same history the sweep picked these ideas on, so its middle is
  optimistic. The "hindsight-selected" chip stays, and the full view says the range is in-sample.
- **Snapshots:** `/cache` is the host volume `./volumes/tradehub-cache` and survives redeploys. The job and
  the API share it, as `weekend_fade` already does. Stale is computed by the endpoint from `as_of` (read
  with a long max-age), so stale data shows with its as-of and is never dropped. Muse sends its **full**
  series each run, so a lost file is rebuilt on the next run.
- **`trials:write` scope:** add it to `ALLOWED_SCOPES` (`api/machine_keys.py`) and `ALL_SCOPES`
  (`pages/MachineKeys.tsx`). Tests use a fake key; Kevin mints the real key after deploy. The body is a
  strict pydantic model (`extra="forbid"`) with these types:
  - `stats`: `dict[str, float | None]`
  - `series`: full history, `[{date: str, value: float}]`
  - `status`: one of running / paused / killed / promoted / complete
- **Phase-1 trials:** the card shows each hub trial's existing n/needed and status, as `/api/strategies/trials`
  serves them now. Bands for per-trade entries arrive in phase 2, with per-trade series from each source
  (weekend-fade snapshot trades, Muse series, filing grades).
- **QQQ:** already a context series in `workshop/engine.py` (`CONTEXT = ("SPY", "QQQ", "IWM")`), so no new
  feed is needed.
- **The 12 phase-1 ideas:** ids 16, 17, 33, 38, 39, 42, 45, 47, 51, 54, 57, 58 (inventory in the session
  notes). Expected kinds:
  - `option`: 16 (covered call)
  - `timed`: 42 (ASML spread gate)
  - `hold`: the rest (static and wrap)

## Left to the builder

- How to decide `hold` vs `timed` vs `option` from a stored spec (`rules.exit`, `options` legs).
- What to do when an idea has no stored backtest series: rerun its saved spec through `workshop/engine.py`
  in the nightly job, or show "range pending".
- Exact copy within the 60-word budget.
