# Oil at the price we could really have paid: paper shadow preregistration

Approved by Kevin on 2026-12-03. Frozen at merge. Paper only: no orders, no migration, no table, no change to any live or demo trade, to the forecast, or to the main rule's own record.

**Question.** Does the main oil rule make money at the price Kalshi showed when the order would have gone out?

**Why.** The main record buys at the quote saved with the forecast. Replayed against Kalshi's recorded ticks, that quote is often 30–45 seconds old, and the real ask is about 6¢ higher.

## Rule (`tradehub/oil_real_ask.py`)

- **Decisions:** every buy the main gated rule (`v1`: 10 points of edge after the fee, at minute 5) records for WTI and Brent 15-minute windows in `fifteen_rule_decisions`. If another gate replaces `v1` on oil, this test records nothing new.
- **Price:** our side's ask in Kalshi's recorded top of book, 7 seconds after the decision's `frozen_at`. That is how long the live lane takes to send. A NO's ask is 1 − the YES bid.
- **Bought only if the live lane's checks still pass at that ask:**
  - the edge is still at least 10 points after the fee (else `edge_gone`);
  - the ask is at most 3¢ above the recorded price (else `price_ran`);
  - a whole contract is on offer at a price the rule can trade (else `no_quote`).
- **One try.** A decision not bought at 7 seconds is never bought later, as in the live lane.
- **Held to the close**, one contract, less the taker fee the rule's record uses. The outcome is the decision table's.

**Not the pilot exactly.** The pilot picks its trades on the 10-point bar *before* the fee. This test uses the bar after the fee, as the scoreboard does. A good result here supports resuming only with the after-fee bar.

**Assumes a fill** at the ask shown. The live lane's fast fills landed within about 2¢ of the price, and the pilot's own fill record is the check on that.

## Data gaps

Kalshi's recorded top of book (`/cache/ticks/kalshi_top`). If every recorded market is silent for more than 15 seconds at any point between the market's last quote and the order, the tape ends before the order, or the market has no quote by then, the decision is counted as `gap` and left out. A decision with no outcome 4 days after its close is counted as `unsettled` and left out.

## Scoring and verdict

- The score is P&L per contract on the trades bought.
- The verdict is `edge_stats.first_verdict`: the approximate anytime 95% band, trades clustered by the New York day of the close, at least 5 days, one hypothesis (no widening), against **+2¢**, the bar every 15-minute rule has.
- The band is read at the end of each day. The first day it clears decides, for good.
- **Whole band above +2¢:** proposed to Kevin. It never resumes the pilot or switches anything on.
- **Whole band under +2¢:** dropped, which is the evidence against resuming the pilot on this rule.
- **Otherwise:** it keeps recording, with no time limit.
- Shown beside it, deciding nothing: the average of every priced decision, bought or not, at the recorded price and at the real ask.

**Start: 2026-12-05 00:00 UTC.** Only windows opening from then on count.

**How long.** About 330 trades if the true edge is +10¢, about 830 if it is +7¢. At the 6 or so a day seen so far, 330 is roughly 8 weeks. The page shows 330 as a guide, not a bar.

## Already seen (not counted)

Nov 30 to Dec 3, ticks from the Mac archive, this test's code: 63 decisions with ticks.

| | Decisions | Average |
|---|---|---|
| Bought here | 24 | +4.1¢ |
| Not bought: edge gone | 33 | |
| Not bought: price over 3¢ up | 5 | |
| Not bought: no quote | 1 | |
| All 62 with an ask, at the recorded price | 62 | −0.2¢ |
| All 62 with an ask, at the real ask | 62 | −6.4¢ |

The rule was set by what the live lane does, not by these numbers. Two variants were also looked at on the same days and are not tested: no 3¢ limit (30 trades, +7.6¢), and deciding every window afresh on the 7-second quote (116 trades, +4.7¢). Four days is far too few to read any of them.

## Record

`python -m tradehub.scripts.oil_stop_loss_run`, the stop-loss test's nightly job, now scores both. It appends each newly settled decision to the `oil_real_ask` snapshot and never changes one already there. If the tick recorder has written nothing in the last hour or so, the job stops without scoring and the next run catches up. Served as the Strategies trial `oil-real-ask`, and shown on the scoreboard's Oil row (from 30 trades; before that, behind the click).
