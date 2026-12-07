# Live pilot amendment: trade the side-50 oil rule (2026-12-05)

Amends `2026-11-23-kalshi-live-pilot-prereg.md`. Kevin's decision, 2026-12-05.

## What changes

- The live lane trades `v4-side50` instead of the raw rule: at the minute-5 freeze, buy the side
  whose edge clears 10 points **after the taker fee** (`oil_fifteen_rule.pick_net`), and only when
  the model gives that side 50% or more. WTI and Brent only; natural gas stays paused.
- Rows are written under lane `live-side50-v1`. The 32 settled raw-rule trades (lane `live-raw-v1`,
  Nov 24–30, −$3.68) stay in the table and in "P&L since start", but count toward neither gate
  nor the rule's scoreboard. Both gates (50 fills, 150 settled) start from zero for this rule.
- The scoreboard names the running rule (`rule`) and adds `pnl_this_rule`.

Sizing, ceilings, the $2 session stop, the $5 floor and every halt are unchanged. The live lane
stays halted (`paused_by_kevin`) until Kevin turns it back on himself.

## Why, and what this is not

Kevin chose to go live before the paper verdict. On Dec 4, `v4-side50-shadow` on oil read
+9.3¢ a contract over 175 trades with a band of −5.1¢…+23.7¢ (×47 models), so the band had not
cleared +2¢. This pilot tests whether its paper fills happen live; it is not a verdict that the
rule has an edge. The paper test and its band verdict keep running unchanged.

## Timing amendment (2026-12-07, Kevin)

First side50 day (Dec 7): 20 decisions, 0 fills. The lane read the same
minute-5 forecast and quotes as the paper board (19 shared windows, same
side in all 19), but sent 6.1-6.5 s after the freeze because passes ran
every 8 s; 15 of 20 were skipped because the edge had gone at the live
ask. Kevin approved polling every 1 s during each window's freeze minute
and the minute after (8 s otherwise). `latency_s` now measures to the
actual send rather than the pass start. Rule, bar, stops and sizing are
unchanged.
