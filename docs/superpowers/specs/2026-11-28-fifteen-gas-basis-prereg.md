# Gas 15-minute basis shadow: preregistration (#633)

Approved by Kevin on 2026-11-28; frozen at merge. Shadow only: no orders,
no migration, and the live lane's gas pause (`PAUSED_SERIES`) stays.

## Why

The gas model reads Hyperliquid `xyz:NATGAS`, but Kalshi settles on Pyth
NATGAS. Over 1,788 windows (Nov 4–27), the open-to-close basis change has
an SD of **0.40×** a typical 15-minute Pyth move (WTI: 0.11×). Direction
agrees only 75.9% of the time when Hyperliquid's move is under 0.25 SD.

## Candidates (`tradehub/fifteen_candidates.py`, `KXNATGAS15M` only, minute 5)

1. **`v6-gas-basis-shadow`.** Recover z = Φ⁻¹(prob_up), with prob_up
   clipped to [1e-6, 1−1e-6]. T = 15 − offset_min, floored at
   `MIN_REMAINING`. Then p′ = Φ(z·√(T / (T + 15·k²))) with **k = 0.40**.
   Re-pick the side with `oil_fifteen_rule.pick_net(p′)` on the row's own
   quote, using the same fee, and trade when the net edge is at least 10¢.
   P&L is scored with `rule.pnl` on that side.
2. **`v6-gas-move-gate-shadow`.** The live gate's minute-5 trade, skipped
   when |z|·√(T/15) < 0.5.

A row missing prob_up, a quote or an outcome does not trade.

## Bar and stopping rule

- **PREREG_AT = 2026-12-01 07:00 UTC** (`GAS_PREREG_AT`). Only windows
  opening at or after it count.
- **Bar:** n ≥ 100 fresh trades; own clustered low95 > 0 (clusters are
  series × ET day); paired low95 > 0 against the live gate's minute-5 row
  on the same windows.
- **Stop:** killed at 60 days or 300 trades without eligibility. A kill is
  terminal.
- **Eligibility** only notifies, through the gate_switch alerts. Promotion
  and lifting the gas pause are Kevin's call under their own amendment.
- **Multiple testing:** two candidates, one family, the same bar. k is
  frozen at the in-sample measurement.

## In-sample replay (offset track, Nov 6 – Nov 30; not counted)

| | n | Net ¢/trade | Win rate | Live minute-5 trades skipped |
|---|---|---|---|---|
| Live gate, minute 5 | 223 | +4.77 | 47.5% | — |
| v6-gas-basis-shadow | 221 | +5.30 | 44.3% | 21 |
| v6-gas-move-gate-shadow | 75 | +10.05 | 69.3% | 148 |

**Amended 2026-12-02** ([band verdicts](2026-12-02-band-verdicts-amendment.md)): the bar and stopping rule are replaced by the band.
