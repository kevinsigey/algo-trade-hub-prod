# Oil stop-loss at 35¢: paper shadow preregistration (#647)

Approved by Kevin on the condition that stop fills are realistic, which the Dec 3 tick study showed. Frozen at merge. Paper only: no orders, no migration, no table, no change to any live or demo trade.

**Question.** On the oil trades we already take, does selling once the price has fallen to 35¢ beat holding to the close?

## Rule (`tradehub/oil_stop_loss.py`)

- **Trades:** every buy the main gated rule (`v1`: 10 points of edge after the fee, at minute 5) records for WTI and Brent 15-minute windows in `fifteen_rule_decisions`. If another gate ever replaces `v1` on oil, this test records nothing new. The tick study used the ungated rule; the gated rule takes a subset of those trades.
- **Entry:** at the decision's `frozen_at`, at the rule's own recorded cost. Both sides of the comparison pay it, so it cancels out.
- **Stop:** the first recorded tick after entry where our side's bid is 35¢ or lower. A NO's bid is 1 − the YES ask.
- **Sale:** at our side's bid as recorded 1 second after the touch, less Kalshi's taker fee (0.07·p·(1−p), as in the rule's own record). One contract.
- **No touch:** held to the close, a difference of zero. A touch with a second or less left is also a hold, because the sale would land after the close.
- **No buyer:** if nobody bids for a whole contract at that second, the sale fails and the trade is held (zero, reported as `no_bid`). An empty bid is not itself a touch.

**Bought at 35¢ or less: not scored.** If the rule's cost, or our side's bid at entry, is already at or under 35¢, there is no stop to test: it would sell the trade the moment it was bought. These are counted as `no_stop` and left out. This is fixed at entry, so it can't favour either side. Counting them as zeros instead would only pad the trade count and shrink the average. It would barely move the verdict, which depends on whether the total is clearly above or below zero.

## Data

Kalshi's recorded top of book (`/cache/ticks/kalshi_top`). Trades settle on the outcome in the decision table.

**Gaps.** If every recorded market is silent for more than 15 seconds at any point from entry until the sale (or the close, when there is none), or there is no quote for the market by entry, the touch or the fill can't be measured. The trade leaves scoring and is counted as `gap`. In the Nov 30 to Dec 3 tape, ordinary quiet spells inside a window were mostly under 15 seconds. A reconnect shorter than 15 seconds is not detected; a dip and recovery inside one would be missed.

**Unsettled.** A trade with no outcome 4 days after its close leaves scoring and is counted.

## Scoring and verdict

- The score is the paired difference per contract: P&L with the stop minus P&L from holding the same trade.
- The verdict is `edge_stats.first_verdict`: the approximate anytime 95% band on that difference, trades clustered by the New York day of the close, at least 5 days, one hypothesis (no widening), against **0**. It is a saving versus holding, not a trade of its own, as with skip-if-price-fell in the [band amendment](2026-12-02-band-verdicts-amendment.md).
- The band is read at the end of each day. The first day it clears decides, for good.
- **Band above 0:** proposed to Kevin. It never switches anything on.
- **Band below 0:** dropped.
- **Otherwise:** it keeps recording, with no time limit.
- 35¢ is the only level tested. It was named before the tick study. 40¢ looked better there, but as the best of four levels.

**Start: 2026-12-05 00:00 UTC.** Only windows opening from then on count.

**How long.** At the 29¢ spread seen so far, a true 5¢ saving needs about 350 scored trades and a 3¢ saving about 900. At about 10 scored trades a day, 350 is roughly 7 weeks. The page shows 350 as a guide, not a bar.

## Already seen (not counted)

Nov 30 to Dec 3, ticks from the Mac archive:

| | Trades | Scored | Stopped | Stopped but would have won | Stop vs holding |
|---|---|---|---|---|---|
| This test's code, gated rule | 63 | 34 | 16 | 3 | +6.6¢ |
| This test's code, ungated rule | 87 | 45 | 23 | 5 | +6.0¢ (+3.2¢ with the unscored ones as zero) |
| The tick study, ungated rule | 85 | 85 | 30 | 27% | +2.6¢ (−3.2 to +8.0) |

The study scored low entries too, so its average is over more trades. Four days is too few for a band. With no model behind the pick, the same stop lost 2.4¢ a trade across every window.

## Record

`python -m tradehub.scripts.oil_stop_loss_run`, daily after midnight New York time, in the container that holds the ticks. It appends each newly settled trade to the `oil_stop_loss` snapshot and never changes one already there, so reruns are harmless. A missed day is caught up: raw Kalshi frames are kept 3 days, but the top-of-book file this reads is kept 60. Served as the Strategies trial `oil-stop-loss`.
