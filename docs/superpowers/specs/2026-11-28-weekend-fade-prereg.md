# Weekend fade: paper shadow preregistration (#640)

Approved by Kevin on 2026-11-28; frozen at merge. Recorded only: no
orders, no migration, no table, no change to any book.

## Rule (`tradehub/weekend_fade.py`)

- **When:** the first NYSE session after a closure of two or more nights,
  meaning the previous session is 3+ calendar days earlier
  (`tradehub.journal.nyse`).
- **BTC move:** from the close of the hourly candle ending at the
  previous session's 4:00 PM ET to the close of the hourly candle ending
  at 9:00 AM ET on the trading day. Coinbase BTC-USD 1h first, then
  Hyperliquid BTC 1h as the fallback; the source is recorded. A missing
  anchor means no trade.
- **Trade when |move| > 0.5%:** SPY and QQQ, each opposite BTC's sign
  (BTC up means short open-to-close; BTC down means long).
- **Score:** official open and close (Yahoo daily, unadjusted). P&L =
  signed open-to-close return − 0.02%.
- **Primary:** SPY. QQQ is reported beside it and does not decide.

## Bar and stopping rule

- **PREREG_AT = 2026-12-01 08:00 UTC.** Only sessions from Dec 1, 2026
  on count.
- **At 40 forward SPY trades:** eligible when the mean > 0 and
  mean − 1.645·SE > 0. Killed when not eligible at 60 trades, or at 40 if
  the mean is ≤ 0. A kill is terminal: the verdict is read only on the
  first 40 trades, then the first 60, so later trades never change it.
- Eligible notifies only (a gate_switch alert, family `weekend`).
  Promotion to a paper-book rule is Kevin's call under its own amendment.

## Record

`python -m tradehub.scripts.weekend_fade_run`, daily after the close.
It writes the `weekend_fade` snapshot, served as the Strategies trial
`weekend-fade` and as a row in the Crypto page's Tested card.

## In-sample replay (2 years to Nov 30, 2026; not counted)

| | Trades | Mean after 0.02% cost | SE | Win rate |
|---|---|---|---|---|
| SPY | 90 | +0.134% | 0.076% | 54.4% |
| QQQ | 90 | +0.153% | 0.104% | 53.3% |

This reproduces the study's table: +0.154% and +0.171% before cost on
89 trades; one more session lands inside the window. 15 qualifying
sessions were below the 0.5% threshold. Every anchor came from Coinbase.
