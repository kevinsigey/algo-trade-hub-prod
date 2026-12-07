# Side50 on live prices: forward paper shadow (stage 2 preregistration)

**Written:** 2026-12-07, before the shadow has run. Kevin's go, 2026-12-07: "yes build stage 2".
**Stage 1:** `2026-12-07-side50-live-price-prereg.md`, retro result PASS at Δ = 1 s (+4.89c, day-bootstrap 95% CI +1.12 … +8.75, 314 bought). That pass authorizes this stage only.

## What runs

- The side50 rule from stage 1, unchanged: same model, same sampling, same window bounds, halt, `pick_net` bar and side ≥ 0.50, first pass per window, simulated sends at Δ ∈ {0.2, 0.5, 1, 3, 7} s with the lane's send-time checks, the same gap rule.
- It runs **inside the tick recorder** on the VPS, on the frames as they arrive (`hl` bbo mids, the `kalshi_top` book), using the stage 1 code (`tradehub.research.side50_live_price.Study`) as the decision engine.
- **Paper only.** The recorder still holds no order path; the shadow writes records and nothing else.
- Output: a new feed `side50` under `/cache/ticks`, one line per decision once its 7 s send has been priced. Pulled to the Mac nightly with the other feeds.
- Sigma warms up at start from the last 95 minutes of `hl` files on disk, so a restart does not blank 31 minutes.

## Outcomes and scoring

- Results from Kalshi's public `GET /markets/{ticker}` (as stage 1).
- P&L per contract = payout − ask − `rule.fee(ask)`, 1 contract.
- **Day 1 is 2026-12-08 (UTC).** Decisions before that are a smoke test and never scored.

## The verdict (one method, as every 15-minute test since 2026-12-03)

- **Primary:** Δ = 1 s bought trades, in $/contract, read with `edge_stats.first_verdict(items, family=1)`: the anytime band, day-clustered, read at each UTC day close, first clearing decides.
  - **promote** (band low end > +2c): propose switching the live lane's decision source to live prices. Kevin decides; nothing switches on its own.
  - **drop** (band high end < +2c): stop; the live-price route is not worth trading.
  - otherwise inconclusive; keep running.
- **Planning number (not a bar):** `trades_to_read` gives about 2,640 trades for a true +4.9c to clear, roughly two months at ~40 a day. A true edge near zero drops faster. This is slow on purpose: the band is what keeps a daily look honest.

**Also reported, no verdict attached:**
- the stage 1 day-bootstrap read on the forward data (mean, 95% CI), as a progress view;
- every Δ, skip counts by reason, WTI vs Brent, decisions per day;
- for the same windows, what the live lane (`live-side50-v1`) did, so the two decision sources can be compared trade for trade.

## Honesty notes

- The shadow prices sends against the book the recorder holds at send time. A real order also pays its own round trip (the `rtt` feed, ~tens of ms) and can move the book; Δ = 1 s leaves room for that, but fills are still simulated.
- The recorder is restarted by cron if it dies. Windows that span a restart are lost, not scored; the count of restarts is reported.
