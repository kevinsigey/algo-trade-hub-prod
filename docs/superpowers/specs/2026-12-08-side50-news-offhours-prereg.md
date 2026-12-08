# Side50 sub-shadows: off-hours and after weather news (preregistration)

**Registered:** 2026-12-08, before merge. **Counts from:** windows opening at or after 2026-12-09 00:00 UTC.
**Code:** `tradehub/fifteen_candidates.py` (`OFF_HOURS`, `NEWS_WEATHER` in `RAW_SHADOWS`). Paper only: no order path reads them.

## Base
The live lane's side50 pick at the minute-5 frozen quotes: `oil_fifteen_rule.pick_net` (10 points after the taker fee) on the same side as the raw rule, with the side's model probability ≥ 0.50, halt excluded. WTI and Brent 15-minute. One contract, bought at the frozen ask (the spread is paid), settled at $1/$0, minus the taker fee.

## side50-offhours-v1
Keep a side50 buy only when its window opens **outside Monday–Friday 08:00–17:00 ET** (nights and weekends). The idea is that wider off-hours spreads come with bigger mispricings. The result is measured net of the spread and fee we pay.

## side50-news-weather-v1 (news spec N2)
Keep a side50 buy only when the **prior hour had ≥ 5 strict weather/natgas energy headlines**: `news_energy_articles` rows with `strict` and topic `weather`, GKG time in [open − 75 min, open − 15 min], and `seen_at` ≤ the window's freeze. The 5 is the study's top quarter (75th percentile over Nov 19 – Dec 6 windows), where side50 made +25.9¢ ± 5.0 on 50 trades against +9.9¢ overall. That figure was one of 11 groups compared. If no news can be read, the window is skipped (`no_news`).

## Verdict
The anytime band vs +2¢ (`edge_stats.band_read`, the board family), the same method as every other 15-minute test. A pass is only proposed; Kevin decides any live use. Thresholds are fixed and do not change after the first counted window.
