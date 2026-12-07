# Side50 on live prices: retro tick study, result

**Preregistration:** `docs/superpowers/specs/2026-12-07-side50-live-price-prereg.md` (aa6f084, committed before any number was computed).
**Script:** `tradehub/research/side50_live_price.py`. The data is the Mac tick archive, 2026-11-30 04:00 UTC to 2026-12-07 10:00 UTC.

**Disclosure.** The first run had a coverage bug: a window's open price was only taken if its Kalshi market had been seen within 15 s of the open. That run made 13 decisions in 6 days. It was fixed in 1d4e0b1 to use the Hyperliquid mid standing at each 15-minute boundary, and coverage counts were added. No rule, metric or bar changed. The numbers below are from the fixed run.

## Verdict: PASS. This authorizes stage 2 (forward paper shadow) only, never live money.

**Coverage:**
- 1,034 windows were seen. 40 had no usable open (feed gap) and were excluded.
- That left 508 decisions over 8 UTC days, about 64 a day.
- Median decision time: 369 s after the window opened.
- All 508 outcomes resolved from Kalshi.

| Send delay | Bought | Edge gone | Other skips | Net ¢/contract | 95% CI (day bootstrap) |
|---|---|---|---|---|---|
| 0.2 s | 346 | 160 | 2 | +3.44 | −1.20 … +8.83 |
| 0.5 s | 325 | 177 | 6 | +2.46 | −0.91 … +5.97 |
| **1 s (primary)** | **314** | **190** | **4** | **+4.89** | **+1.12 … +8.75** |
| 3 s | 288 | 210 | 10 | +2.33 | −2.54 … +7.44 |
| 7 s | 293 | 205 | 10 | +3.39 | −2.21 … +8.47 |

**By series at 1 s:** WTI +5.53 (+0.73 … +10.58), Brent +4.07 (−2.62 … +9.73).

**By UTC day at 1 s (trades, ¢):**

| Day | Trades | ¢/contract |
|---|---|---|
| Mon 11-30 | 47 | +9.15 |
| Tue 12-01 | 52 | −0.56 |
| Wed 12-02 | 45 | +1.66 |
| Thu 12-03 | 58 | +5.09 |
| Fri 12-04 | 61 | +9.62 |
| Sat 12-05 | 15 | +18.66 |
| Sun 12-06 | 2 | +10.35 |
| Mon 12-07 | 34 | −3.61 |

## How to read it

- **Only the primary delay clears the bar.** Every delay's estimate is between +2.3¢ and +4.9¢, and all the intervals overlap. The curve over delay is flat, so the data does not show the edge decaying between 0.2 s and 7 s. The gain over the live lane comes from deciding on live prices (live model and live Kalshi quote), not from sub-second sending.
- **This is one look at 8 days** (a screen). Day-to-day results swing from −3.6¢ to +9.6¢. The 17 weekend (UTC) trades average well above the rest, and without them the 1 s mean is about +4.2¢ (its CI was not computed).
- **The live-lane context the prereg asked for** (the frozen-price side50 decisions on the same windows) was not computed here. The `oil-real-ask` trial is the place for it.
