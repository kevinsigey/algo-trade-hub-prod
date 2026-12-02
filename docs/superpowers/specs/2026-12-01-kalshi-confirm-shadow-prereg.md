# Market-confirms paper shadow — preregistration (2026-12-01)

**Question (Kevin, Nov 30, #619):** the RAW oil rule's direction is right but already priced within seconds. Does buying *only when the market has moved our way* — the live ask for our side has risen above the frozen quote — at that higher ask still make money?

**In-sample (found after the fact, not counted):** 349 RAW oil decisions Nov 7–30, priced at Kalshi's ask ~30s after freeze, after taker fee. The 224 where the ask rose: +3.6¢/contract, 64% won, low95 −1.4¢. The 113 where it fell: −9.1¢. The live lane currently buys only the second group.

**Rule (locked):**
- Every RAW oil decision (`raw_open_decisions`: WTI + Brent; gas paused) observed once, within 60s of its freeze, by the live-lane runner (8s cadence) — on every pass, including while the lane is halted.
- One read of the public production book. Confirmed = our side's ask > frozen quote (strictly). Confirmed → 1-contract paper buy at that ask (`would_fill`); else `not_confirmed`. Unreadable book or crossed/edge prices outside 2–98¢ → no record.
- Recorded in `kalshi_prod_paper_fills` under `gate_version = confirm-shadow-v1`; settled by the shared `_settle_prod_fills` via `rule.pnl` (fee-netted). No orders, no migration.
- Difference from in-sample: observed at ~8–20s instead of ~30s. The Nov 30 check showed the repricing done within the first ~7s, so this is accepted.

**Verdict (terminal):** on the first 150 settled confirmed trades by window close — day-clustered low95 (series × ET day) > 0 → propose a live amendment to Kevin; otherwise kill. Shown on the Kalshi live Performance view.

**Not decided here:** any live-money change. That needs Kevin.

**Amended 2026-12-02** ([band verdicts](2026-12-02-band-verdicts-amendment.md)): the 150-trade verdict is replaced by the band.
