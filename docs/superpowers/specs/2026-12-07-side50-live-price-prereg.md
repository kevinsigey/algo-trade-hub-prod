# Side50 on live prices: retro tick study (preregistration)

**Written:** 2026-12-07, before any number below was computed. Kevin's go, 2026-12-07: "lets build this more efficient version".

## Why

The live lane (`live-side50-v1`) has 0 fills on 2026-12-07 from 18 decisions:
- 13 were skipped because the real ask was above the edge bar;
- 4 were IOC orders that found nothing at the price;
- 1 was rejected for balance.

The decisions come from the forecast freeze. Its oil price is the last completed Hyperliquid 1-minute candle, and its Kalshi quote is 30-45 s old when the lane acts (Dec 3 finding). The question this study answers is whether the side50 rule still has edge when the model and the Kalshi quote are both read live, and the buy goes out within a second or a few.

This is stage 1 of 3. A pass here authorizes only stage 2, a forward paper shadow with its own preregistration. It never authorizes live money.

## Data

- **Source:** `~/tradehub-archive/ticks` on the Mac. The `hl` feed has `bbo` for `xyz:CL` and `xyz:BRENTOIL`. The `kalshi_top` feed has best bid/ask and sizes for `KXWTI15M` and `KXBRENT15M`. Both are stamped `recv_ns` on arrival.
- **Period:** every complete window from 2026-11-30 04:00 UTC to the last complete hour on disk when the study runs, 2026-12-07.
- **Windows:** a window's close time is the ET time in its ticker (`KXWTI15M-26DEC070500-00` closes 05:00 ET).
- **Outcomes:** each market's `result` from Kalshi's public API (GET, no key), cached locally.
- **Gas** stays out, as on the live lane.

## The live model (unchanged math)

- **`p_live`** = `engines.fifteen_min.prob_up(open, price, sigma, remaining)`, evaluated at every event (an `hl` bbo or a `kalshi_top` change) inside the window.
- **`open`:** the last Hyperliquid mid at or before the window opens.
- **`price`:** the Hyperliquid mid now, (bid + ask) / 2.
- **`sigma`:** `realized_sigma_1m` over minute-end mids for the 90 minutes before the current minute. It uses the same floor and minimum count. Fewer than 31 minute-end mids means no read.
- **`remaining`:** exact minutes to the close.
- **Change from today's model:** only the sampling. It uses the live mid instead of the last completed candle's close, and minute-end mids instead of candle closes for sigma. The formula, constants and anchor feed (Hyperliquid) are unchanged.

## The rule (side50, unchanged)

At each event between minute 1.5 of the window and 2 minutes before its close, outside the 4:45-6:30 PM ET halt (`rule.in_halt`):
- read the current Kalshi top of book;
- `rule.pick_net(p_live, yes_ask, yes_bid)` must return a side, which means a net edge after fee of 10 points or more, inside the 0.02-0.98 band;
- that side's `p_live` must be at least 0.50.

The **first** event that passes is the window's decision: one per window, as on the lane.

## Execution (simulated, mirroring the lane)

- **Send delays:** buy the chosen side at its Kalshi ask Δ after the decision's `recv_ns`, for Δ in {0.2, 0.5, 1, 3, 7} s.
- **Same checks as the lane at send time**, all with `p_live` from the decision:
  - the ask exists with at least 1 contract on offer;
  - the net edge at that ask is 10 points or more;
  - the ask is no more than 3c above the decision's ask.
- **If a check fails**, the trade is a skip. Skips are counted, never priced.
- **Contracts:** 1. The fee is `rule.fee`.
- **Gaps:** any silence over `oil_stop_loss.GAP_NS` (15 s) in either feed between the decision and its send turns the window into a gap, excluded and counted.

## Metrics and the bar

- **Primary:** mean net P&L per contract (cents) at **Δ = 1 s**, with a 95% bootstrap CI. The bootstrap resamples **UTC days** (whole days, 10,000 draws, seed 20261207), so a day's shared market regime is not counted as independent trades.
- **Pass (authorizes stage 2 only):** the CI's lower bound is above 0 **and** the mean is at least +2c (the band's reference).
- **Fail:** stop. The live-price route doesn't beat the market's speed, and no forward shadow is built.

**Also reported, no verdict attached:**
- trades per day, and the skip counts by reason;
- the P&L curve over Δ;
- seconds from window open to decision;
- WTI and Brent separately;
- the same windows' current side50 decisions (frozen price) and their real-ask results, as context.

## Honesty notes

- This is one look at about 6 trading days, chosen after the live-lane result prompted it. It is a screen, not proof; stage 2 is the proof.
- The Mac archive is our recording of the feeds. A real tick lane would see them at about the same `recv_ns`, plus its order round trip, which the `rtt` feed measures. Δ = 1 s is the stated target for an event-driven process. Δ = 7 s is what the current lane achieves.
