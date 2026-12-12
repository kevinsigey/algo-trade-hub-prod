# Live lane: best rule for the time of day (2026-12-12)

Kevin, 2026-12-12: "actually go live with the best model per time of day live test on kalshi".
This replaces the YES-only Trend-agree lane (`live-trend-v1`, Dec 10–12) with
`live-schedule-v1`. The 50-fill and 150-trade gates start from zero under the new lane name.

## The schedule (ET, frozen)

| Block | Rule | Side |
|---|---|---|
| midnight–6 AM | Trend-agree | YES |
| 6 AM–noon | Trend-agree | NO |
| noon–6 PM | side50 | NO |
| 6 PM–midnight | side50 | YES |

CME halts oil 5–6 PM ET, so the recorder makes no decisions in that hour. Each decision is
placed in a block by its decision time. Only WTI and Brent are traded; natural gas stays paused.
One contract per 15-minute window, shared across WTI and Brent. Sizing, caps, stops and floors
are unchanged.

## Evidence (and its limits)

The test covered 947 replayed decisions over Nov 30–Dec 11, from the tick archive, priced at the
live ask 1 s after each decision. It ran leave-one-day-out: each day was scored with picks made
from the other days only, keeping the single best rule and side per block (n ≥ 30 in training).

| Plan | Trades | Cents a trade | Total |
|---|---|---|---|
| Trend-agree YES only (the previous live lane) | 109 | +5.4 ± 8.5 | +$5.94 |
| Trend-agree YES and NO everywhere | 313 | +4.2 ± 5.2 | +$13.08 |
| **Single best per block (this schedule)** | 177 | **+10.2 ± 6.5** | +$18.13 |
| Every rule positive in training, per block | 347 | +5.7 ± 4.9 | +$19.80 |

The evidence covers only 11 days. Each block's choice rests on 30–110 trades, and the blocks'
ranges overlap. This schedule also sends NO, which had been paused since Dec 10 because live
side50 NO fills won 5 of 24. Watch the NO blocks first.

## What would change it

- The existing gates and stops: the 50-fill execution check, the 150-trade edge check, the
  $2 session stop, the $5 floor, and the stage floor.
- Any block whose live fills run clearly negative after about 40 trades is a candidate to
  switch off. That is Kevin's call.
- The live-vs-shadow paired test (`side50_live_price --shadow`) still applies, per rule.
