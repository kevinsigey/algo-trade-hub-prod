# Improvements log

Newest first. One line per change: what changed, why, the measured effect. Add a line with every PR.

## 2026-12-22

- **Live: move gate + take the ask** (this PR): the lane sends only decisions after a 2 bp Hyperliquid move our way in the prior 10 s, and takes the ask instead of resting 1c under. Paper tests started (move gate, calibrated edge, Kalshi chase and mid-price tags). Spec docs/superpowers/specs/2026-12-22-move-gate-take-ask.md.
- **#786** Markout read on raw shadows and the pooled Oil card.
- **#785** Early read on the Strategy Lab: each model shows its 1-minute markout (Kalshi mid a minute after entry minus price paid) with a band, labelled screen only. Dec 21 study: tracks settle P&L (r +0.40) but can be off by ~6c per model.

## 2026-12-21

- **Heavy reads, round 2** (this PR): the predictions track-record read, the daily 15-min candidate scorer and the Ideas saved-run read stop using offset pages or reading every run.
- **#783** The Journal weather panel and hourly macro read only their own settlements, not all 613k. Panel: 502 after 166 s → 200 in 14 s.
- **#782** The scoreboard account replay sorts same-minute trades in a fixed order; balances stop depending on read order.
- **#781** The level watcher skips the minute with one line when the DB returns 5xx, instead of printing a traceback each minute.
- **#780** Keyset paging wins over id paging (fixes a #779 regression on the 1M-row forecasts read).
- **#779** Big id-ordered reads page on the primary key. Scoreboard build 6–10 min → about 2 min.
- **#778** Share-class tickers (BF.B) map to Yahoo's BF-B; valuation gets prices for them.
- **#777** The nightly Mac archive pull includes `rti` ticks (Dec 14–17 rti was lost before this).
- **#776** Retention: ticks 7 → 4 days, orderbooks 60 → 14 days (disk was at 99%).
- **#775** Plain wording for paper-protect and paper-orders failures on Health.
- **#774** Outage root cause: `latest_sheets` read 79 MB in one call and crashed PostgREST (128 MB). Now one sheet per ticker. Health skips its snapshot when the DB is unreadable. Plain-language background-check text.
- **#773** Background checks: a host checker every minute, a site banner, a Health card and a nav badge; orderbook recorder memory fix.
- **predictor-hub #231** The server keeps no rollback images (rollback = re-pull by sha). Disk 86% → 77%.
- **Server** The gateway re-resolves PostgREST every 10 s (Muse), so a PostgREST restart no longer leaves 502s.
- **Recorder lag guard** The tick recorder got Kalshi frames up to ~8 s late in busy hours, so 22 of 29 gated IOCs missed and 6 of 7 fills lost. The Kalshi loop is ~5x cheaper per frame (no per-frame wait_for, raw frames written as received, incremental best quote, gzip 3, hour path cached). It writes `kalshi_lag.json` each second, and the lane skips fast decisions when that lag is over 1 s, old or unknown (`feed_lag` / `feed_lag_unknown`).
- **#790** The lag file is written as soon as a frame crosses the 1 s bar, not at the end of that second (security review on #789).
- **#791** Raw Kalshi frames end with a newline, so #789 split each raw record over two lines (19:04 to the deploy of this fix, Dec 23). The writer strips it, and `read_lines` joins the split records, so those files read whole.
- **Gate off, gold noon-6 ET off, clean-only paper scores** Review (Dec 23): the move gate's edge came from seconds the Kalshi feed lagged (clean: gated +6.6c n=149 vs not +6.8c n=291), so `MOVE_GATE_BP = None` (take-the-ask and the lag guard stay). Gold is not traded 12-18 ET (live -11c n=14, clean shadow -42c n=16). Paper scores (schedule board, metals, new markets, loss tests, side50/trend shadow verdicts) count only decisions made on an on-time feed: the recorder tags `k_lag_ms`, older decisions use `shadow_clean_seed.json` built from the archive.
- **Silver NO paused live** (Kevin, Dec 28): `KXSILVER15M` joins `PAUSED_SERIES` until the Jan 5 review. Live silver NO went +10c (n=32) Dec 11-16 to -11.7c ±5.5 (n=58) Dec 17-23, the clearest leak; recorder shadows still record it.
- **3-day loss stop + Telegram** (Kevin, Dec 28): net settled live loss over 72 h (from the last re-enable, if later) warns at $3 and halts at $6 until Kevin turns Auto-trading back on. Dec 22-27 lost ~$18 under the $4 block and $8 day stops. The 3-day, floor, day-cap and block-stop alerts also go straight to Telegram once `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` are set on the VPS.
- **Orders go out faster** (Kevin, Dec 28): fast decisions older than 3 s are dropped (was 15 s), and the lane cron runs one ~55 min loop (`--loop 3300`) instead of restarting every minute with `--loop 45`. About 21% of orders were sent over 4 s after the decision; those fills lost all month (Dec 1-16: -2.4c n=38 vs +8.7c under 1.5 s). Kalshi catches up to Hyperliquid within 1-2 s.
- **Daily Telegram trade summary** (Kevin, Dec 28): `tradehub.scripts.kalshi_daily_summary` runs at 00:05 ET and sends yesterday's settled live trades by market, model (the schedule rule that owned the ET block) and side, plus 7-day and since-Dec-1 totals per model, and the count of picks not sent.
- **Brent NO paused live** (Kevin, Dec 28): `PAUSED_SERIES_SIDES = {("KXBRENT15M", "no")}` in `wanted()`, so trend NO 06-12 ET and side50 NO 12-18 ET no longer trade live. Since Dec 1 live: side50 NO -18.4c (n=23), trend NO -13.5c (n=20). Brent YES still trades.
- **Glanceable Telegram summary + commands** (Kevin, Dec 28): the 00:05 ET message is now 5 lines (yesterday, 7 days, since Dec 1, best/worst model this week). `/status` gives today so far and `/details` the per-model breakdown; a 1-minute `--poll` cron answers commands, from the configured chat only.
- **Brent YES only live** (Kevin, Dec 28): gold and WTI join `PAUSED_SERIES`; Brent YES trades from either rule at any hour (`YES_ANY_RULE_SERIES`). On clean paper only Brent YES stayed positive Dec 1-16 and Dec 17-27; no time-of-day block held beyond chance.
- **$1 per-exchange floor** (Kevin, Dec 29): `EXCHANGE_FLOOR_USD = 1.00` replaces the $5 account floor for the market's own exchange. Brent's exchange held $4.95 of $8.59 and skipped every pick since Dec 27; the $5 account floor and 3-day stop are unchanged.
- **Health alerts once, not hourly** (Kevin, Dec 30): `alert_on_failures` sends a problem list only when it changes, plus one "all clear" when it empties; the last list sent is kept in `/cache/health_alert_last.txt`.
- 2026-12-31: weather journals stop failing hourly — a market Kalshi has delisted (KXRAIN-26OCT30-PHX) is skipped like a voided one instead of crashing the settle step.
- 2026-12-31: silver late entry marked dropped on the 15-minute scoreboard (tick replay: paper +7.8c → ~0c at real prices), plus a What we learned line.
- 2026-12-31: /api/crypto/sniper-verdict 503 fixed — default snapshot path pointed one folder too deep (tradehub/api/data); test now covers the default path.
- 2026-12-31: Strategy Lab → Price map tab: Kalshi's own price vs settlement for 21 markets × 10 price bands, with taker P&L after spread and fee (clustered by event); leads need z ≥ 3 and 30+ events. Nightly host cron runs tradehub/sql/calibration_map.sql.
- 2026-12-31: new paper test v10-silver-cheap-yes-shadow: silver 15m, buy NO when YES ≤ 10¢ at minutes 2–5 (price-map lead, tick replay +3.4 to +5.2¢); scored from Jan 1 03:00 UTC, board-wide band.
