# side50, bought a minute late — preregistration (2026-12-01)

**Why:** the Dec 1 price-moves read (`tradehub/research/fifteen_markouts.py`, #619 comment) found the market agrees with the model within a minute, so paying the moved price erases nearly every model's edge — the live rule lands at +0.5¢ buying one minute late. The exception was `v4-side50-shadow` on oil (only the side the model itself rates ≥50%, i.e. no long shots): its edge kept building after the first move. Kevin approved a forward paper test on Dec 1.

**Rule (locked):** `v7-side50-late-shadow`, WTI and Brent only. Decide exactly as `v4-side50-shadow` at minute 5 (live 10¢ floor, `min_side_prob=0.50`). Buy at minute 6's ask for that side (NO pays 1 − yes_bid), taker fee via `oil_fifteen_rule.pnl`, 1 contract, settle on the window outcome. No minute-6 quote or a cost outside 2–98¢ → no trade. Scored by the candidates scorer from `fifteen_window_offsets`; paper only, no orders, no migration.

**In-sample (Nov 19–Dec 1, not counted):** 120 trades, +8.0¢/contract, day-clustered low95 +3.0¢. Found after the fact and 1 of ~18 reads, so it needs forward data.

**Forward record:** windows opening on or after 2026-12-02 00:00 UTC.

**Verdict:** the board's anytime-valid band (edge_stats, family-widened): promote proposal to Kevin when the band's low end clears +2¢; drop when its high end is under +2¢. At ~8 trades/day across both markets, a true +8¢ edge should read in roughly 2–4 weeks. The candidates scorer's existing criterion is shown alongside. Any live change needs Kevin.

**Amended 2026-12-02** ([band verdicts](2026-12-02-band-verdicts-amendment.md)): the scorer's 60-day / 300-trade stop no longer applies. Correction: a true +8c edge needs roughly 2-4 months at ~8 trades a day, not 2-4 weeks.
