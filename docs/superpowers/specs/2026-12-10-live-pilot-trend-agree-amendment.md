# Live pilot amendment: trade trend-agree (2026-12-10)

Kevin's call, 2026-12-10 ("Yes, build it"), after the live-price replay.

## What changes

- The live lane trades `oil-trend-agree-v1` under a new lane name, `live-trend-v1`.
- Rule: from minute 5 of each WTI/Brent 15-minute window, the raw rule's 10-point bar
  (`oil_fifteen_rule.pick`), kept only when the side agrees with oil's move over the last
  15 minutes (`m15 = ln(mid now / mid 15 minutes earlier)`; YES needs m15 > 0, NO needs m15 < 0).
- Decided live by the tick recorder (`Study(kind="trend")`), published to
  `/cache/ticks/trend_live.json`; the lane reads that file instead of `side50_live.json`.
  The side50 decisions keep being recorded as a paper shadow.
- Unchanged: the send-time check (side's live ask, edge after fee > 0), YES only
  (`PAUSED_SIDES`), natgas paused, sizing, stops, floor and halts.
- The new lane name restarts the 50-fill and 150-trade gates and the rule's stats from zero.
  P&L since start still covers every rule. Every order row keeps the lane it was placed under,
  and the Trades view now shows that rule per order and P&L per rule.

## Why

Paper decisions repriced at the recorded Kalshi ask 1-5 seconds later (ticks from Nov 30):

| Rule | Covered | Paper | At live price |
|---|---|---|---|
| Trend-agree | 137 | +6.9c | +3.1 to +4.0c |
| Side50 | 147 | +3.3c | about 0c |

## What would stop it

The existing gates and stops. The replay is small (137 trades) and the live decision
times differ from the journal freeze, so the first 50 fills are the real test.
