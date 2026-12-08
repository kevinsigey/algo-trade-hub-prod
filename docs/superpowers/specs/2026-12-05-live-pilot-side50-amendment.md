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

## Send-time bar amendment (2026-12-07, Kevin: "Yes, switch it")

The decision is unchanged: the minute-5 freeze, a 10-point edge after the fee,
and a 50%+ model side. At send time the lane now buys while the edge at the
live ask is still positive after the fee, and the 3c cap on the move since the
freeze is gone. The limit is ask + 1c, never above the price where the
model's edge reaches zero; claims reserve at that price. Gate 1 still records
mean slippage and fill rate but no longer halts the lane, because paying the
moved price is now intended. The $2 daily stop, $5 floor, per-order, daily
and window ceilings and gate 2 (150 settled) are unchanged.

Dec 7 replay (21 decisions with a live ask, 1 contract, after fees): the old
send check took 5 trades and lost $0.95; this one would have taken 17 trades
and made $1.02 (+6c a contract). That is one day of data; the band from the
live-price paper shadow (from Dec 8) is the real read.
