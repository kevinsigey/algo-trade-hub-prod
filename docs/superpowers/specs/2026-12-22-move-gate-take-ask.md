# Move gate + take the ask (live) and the loss study's paper tests — preregistration

Kevin, 2026-12-22: "implement the live changes that improve the performance and decision making of current models so we are sure to be picking where we actually have edge … and also run all the new paper tests". Evidence: the loss study, `Projects.nosync/model-studies/loss-anatomy/report.md`.

## Evidence (paper side50/trend decisions at the 1 s ask, live-eligible: WTI YES, metals NO, Brent by schedule)

| period | all | HL ≥2 bp our way in 10 s | the rest |
|---|---|---|---|
| Dec 1–14 | +12.0c [+7.1, +16.8] n 237 | +10.9c [+3.6, +18.3] n 114 | +12.9c [+6.1, +19.7] n 123 |
| Dec 15+ | +6.7c [+3.1, +10.4] n 464 | **+15.8c [+9.7, +21.9] n 162** | +1.9c [−2.1, +5.9] n 302 |

Across all paper decisions the gate held in both periods: +11.7c vs +2.5c (Dec 1–14), +13.0c vs −0.1c (Dec 15+). On the live-eligible set it did **not** help before Dec 15. That is the main risk.

Live: a bid resting 1c under the ask filled gated decisions only 31–43% of the time against 73–76% for the rest. The unfilled gated orders would have won about 71%. Live fills since Dec 18: −3.8c [−5.6, −1.9].

## Live change (from the deploy of this PR)

1. **Move gate:** a recorder decision is sent only if `hl_10s_bp ≥ 2.0`, the Hyperliquid perp's move toward our side over the prior 10 s, measured by the recorder at the decision. Missing counts as no move. A skipped decision is logged as `skipped_no_depth` / `no_hl_move_10s` with no alert.
2. **Take the ask:** gated decisions cross IOC at the decision's ask + 1c, inside the existing edge cap (`max_price`), instead of resting 1c under for 30 s. There is no re-cross.

Unchanged: series and side rules, the schedule, sizing, window cap, $4 block stop, $8 day cap, floor, natgas pause.

**Review after 10 ET days of live orders (about Jan 5):** settled live P&L per contract with a day-clustered band against the paper gated record at the 1 s ask. **Revert** (set `TAKE_ASK = False` and `MOVE_GATE_BP = -1e9`) if the live band's upper end is below 0 after 10 days or 60 fills, whichever comes later.

## Paper tests (schedule board → `schedule_board.json` → `loss_tests`, from 2026-12-23 ET)

Set: the first live-eligible decision per window from either rule, ungated, at the 1 s send. Band: `edge_stats.band_read`, family 1.

| # | test | split | pass |
|---|---|---|---|
| 1 | Move gate | `gated` vs `not_gated` | `gated` band low > 0 and gated mean > `all` mean, over ≥ 10 ET days |
| 2 | Calibrated edge | `calibrated` vs `calibrated_dropped`: p′ = mid + 0.5·(p − mid), keep if p′ − ask − fee ≥ 10c | `calibrated` beats `all` with its band low > 0, over ≥ 10 days |
| 3 | Kalshi chase tag | our side's Kalshi mid up ≥ 3c in the prior 60 s (`k_chase`) vs not | descriptive; a skip rule needs ≥ 150 tagged trades and Kevin |
| 4 | Mid-price tag | ask 0.50–0.69 (`mid_price`) vs other | hypothesis only; same bar as 3 |

The recorder stores `hl_10s_bp`, `yes_bid`, `yes_ask` and `k_chase60_c` on every decision from this deploy on. Thresholds are fixed here and not tuned later.
