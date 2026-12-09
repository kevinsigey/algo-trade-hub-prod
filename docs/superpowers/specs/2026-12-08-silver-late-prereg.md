# Silver late entry (preregistration)

**Registered:** 2026-12-08, before merge. **Counts from:** windows opening at or after 2026-12-09 01:00 UTC.
**Code:** `tradehub/fifteen_candidates.py` (`v8-silver-late-shadow` in `CANDIDATES`). Paper only: no order path reads it.

## Rule
The late-entry dial (`_LATE`) on Silver 15-minute (`KXSILVER15M`) only. The trade is decided at minutes 11–13 at the live 10-point bar after the fee, fill-checked, holds to the close, and is scored as one contract at the frozen ask minus the taker fee.

## Why
`v4-late-window-shadow` was dropped on Nov 19 under the old pooled rule. On silver alone its record has kept growing: 372 trades, +8.2¢ a trade, P(edge>0) 98% as of Dec 8. `v4-per-commodity-shadow` takes the same trades on silver. Silver was picked as the best market of a dropped rule, so this test does not reuse any of those trades. It scores only windows from the registration onward.

## Verdict
The anytime band vs +2¢ (`edge_stats.band_read`), widened for the whole board (`BOARD_FAMILY` = 47), because it was picked as the best of that board. A pass is only proposed; Kevin decides any live use. The rule is fixed and does not change after the first counted window.
