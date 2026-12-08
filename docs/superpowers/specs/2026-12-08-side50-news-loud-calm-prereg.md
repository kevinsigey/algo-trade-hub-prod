# Side50 calm-only and loud-only news shadows (preregistration, news spec N4)

**Registered:** 2026-12-08, before merge. **Counts from:** windows opening at or after 2026-12-09 00:00 UTC (the same start as `side50-news-weather-v1`).
**Code:** `tradehub/fifteen_candidates.py` (`NEWS_CALM`, `NEWS_LOUD` in `RAW_SHADOWS`). Paper only: no order path reads them.

## Base
The same as `2026-12-08-side50-news-offhours-prereg.md`: the live lane's side50 pick at the minute-5 frozen quotes, on WTI and Brent 15-minute, with one contract at the frozen ask, minus the taker fee.

## Loud hour
The prior hour is **loud** when either count reaches its threshold:
- **≥ 45** strict energy headlines, or
- **≥ 15** strict headlines with the `conflict` topic.

Counts use `news_energy_articles` rows with GKG time in [open − 75 min, open − 15 min] and `seen_at` ≤ the window's freeze. Both thresholds are the study's top quarter (75th percentile) over the Nov 19 – Dec 6 Kalshi oil windows; the median prior hour had 35 and 10.

In the study, all raw trades after loud hours made +9.0¢ (103 trades) and after calm hours +3.9¢ (208). That's in-sample, so it's a lead, not a finding. The spec's third trigger, P(turbulent) > 0.5 from a nightly Markov fit, is left out of v1 because no nightly fit exists yet.

## side50-calm-only-v1
Keep a side50 buy only after a calm prior hour.

## side50-loud-only-v1
Keep a side50 buy only after a loud prior hour: the mirror of calm-only, so the split is visible.

If no news can be read, both skip the window (`no_news`).

## Verdict
The anytime band vs +2¢ (`edge_stats.band_read`, the board family), the same as every 15-minute test. A pass is only proposed; any live use (the spec's Phase 5 skip rule) needs Kevin's yes. Thresholds are fixed and do not change after the first counted window.
