# Oil favourites only (preregistration)

**Registered:** 2026-12-09, before merge. **Counts from:** windows opening at or after 2026-12-10 00:00 UTC.
**Code:** `tradehub/fifteen_candidates.py` (`v9-favourites-shadow` in `CANDIDATES`; new dial term `min_cost`). Paper only: no order path reads it.

## Rule
The live dial on WTI and Brent 15-minute (`KXWTI15M`, `KXBRENT15M`): decided at minute 5 at the live 10-point bar after the fee, and taken only when the chosen side costs 50¢ or more at the decision. Either side (YES or NO) qualifies. It holds to the close and is scored as one contract at the frozen ask minus the taker fee.

## Why
A Dec 9 read of every minute-5 oil trade since Nov 6 sorted by the price paid: under 30¢ lost 2.7¢ a trade, 30–50¢ made 3.0¢, 50–70¢ made 7.9¢, and 70¢+ made 8.5¢. The model is overconfident at every level (it says 61–63%, trades win about 50%), but the favourites beat their price. This rule's own in-sample record is 211 trades, 161 wins, +8.1¢ a trade (SE 2.9¢). The cut was picked from that read, so none of those trades count. It scores only windows from the registration onward.

## Verdict
The anytime band vs +2¢ (`edge_stats.band_read`), widened for the whole board (`BOARD_FAMILY` = 47), because the cut was picked by looking at the board's oil rows. A pass is only proposed; Kevin decides any live use. The rule is fixed and does not change after the first counted window.
