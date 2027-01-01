# Silver long-shot fade (preregistration)

**Registered:** 2026-12-31, before merge. **Counts from:** windows opening at or after 2027-01-01 03:00 UTC.
**Code:** `tradehub/fifteen_candidates.py` (`v10-silver-cheap-yes-shadow`, transform `cheap_yes_no_row`). Paper only: no order path reads it.

## Rule
Silver 15-minute (`KXSILVER15M`) only. At minutes 2–5 of the window (10–13 minutes before close), the first minute whose YES mid is 10¢ or less: buy NO at 1 − yes_bid, hold to the close, scored as one contract after the taker fee. The model is not consulted. One trade per window.

## Why
The price map (Strategy Lab, #803) found silver YES priced under 10¢ about 10 minutes before close won 1 of 111 journal windows (Nov 9–Dec 31) against ~7% priced. Tick replay at the real top of book (`model-studies/fill-selection/silver_cheap_yes_replay.py`): +5.2¢ a trade at the journal's moments (n=21), +3.4¢ [−1.9, +6.4] for a tick rule at close − 10 min (n=41). From close − 6 min on, the market is calibrated. The other 15-minute markets' cheap buckets sit near their price. A likely cause is the favourite-longshot bias. The payoff is lopsided: about +5¢ a win and −93¢ when YES hits.

## Verdict
The anytime band vs +2¢ (`edge_stats.band_read`), widened for the whole board (`BOARD_FAMILY`), because the cell was picked as the best of ~250 on the map. A pass is only proposed. Before any live use, the forward trades get a tick replay (the minute grid has overstated edge before), and Kevin decides. The rule is fixed and doesn't change after the first counted window.
