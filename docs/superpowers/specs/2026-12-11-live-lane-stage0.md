# Live lane Stage 0 safeguards (2026-12-11)

Kevin approved this on 2026-12-11 ("Yes, build Stage 0"). It is Stage 0 of the plan in
`reports/Scaling a live Kalshi edge.md` (Projects.nosync), which came out of the research into
how to scale the live Trend-agree lane (`live-trend-v1`, YES only, 1 contract).

## What changes

1. **One bet per window across WTI and Brent.** `WINDOW_CAP_CONTRACTS` goes from 3 to 1. Oil
   contracts that close in the same 15-minute window are nearly one bet, so they share one
   contract while the balance is under $45. At $45 and above, the existing 5%-of-balance window
   cost cap already gives them one shared budget.
2. **Stage-start floor.** Percent sizing starts on the first pass where stage 3 is unlocked
   (the 150-trade gate has passed) and the balance is $45 or more. That pass records the balance
   as `stage3.start_usd`. After that, a balance under 80% of the start halts the lane. The halt
   is sticky: only Kevin clears it, and re-enabling starts a new stage from the balance at that
   time. It is measured from the stage start, not the peak. Simulated 350-trade months at 2%
   sizing: a peak stop fired in 78% of months with a real 4c edge; a stage-start stop fired in
   20% (62% with no edge). Until percent sizing starts, this does nothing; the $2 session stop
   and the $5 floor stay as they are.
3. **Paired live-vs-shadow test.**
   `python -m tradehub.research.side50_live_price --shadow --kind trend --lane <export>`
   reports `paired_gap_cents`. It takes every settled window that either the live lane or the
   1 s live-price shadow traded, on the sides the lane trades, and computes live cents minus
   shadow cents, counting a side that didn't trade as 0. Unfilled live orders stay in, so the
   selection effect is visible. This shows within about 50 fills whether the shadow and replay
   numbers are too pessimistic or too optimistic. The test varies far less trade to trade than
   P&L does, so it gives an answer much sooner than the 150-trade edge gate.
   `scripts/pull_archive.sh` now also pulls the `trend` feed.

## First read (2026-12-11, 34 live rows)

Paired gap: +9.1c a window (n=28, 95% CI −3.1c to +21.2c). Live is not doing worse than the
1 s paper shadow; it may be doing better. That is not yet significant.

## What it does not change

Sizing (1 contract until the 150-trade gate and $45), the caps, the $2 session stop, the $5
floor, the NO pause and the natgas pause all stay as they are.
