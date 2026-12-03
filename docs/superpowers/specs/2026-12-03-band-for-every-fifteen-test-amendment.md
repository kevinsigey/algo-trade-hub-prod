# One band for every 15-minute test: amendment (2026-12-03)

Kevin approved judging every 15-minute test by the anytime band on 2026-12-03, with one scoreboard on the Strategies page. Paper only: no orders, no migration, nothing live changes. The band and why it replaced trade counts are in [the Dec 2 amendment](2026-12-02-band-verdicts-amendment.md).

**The rule.** The approximate anytime 95% band on net P&L per contract, pooled over a test's markets, trades clustered by ET day, at least 5 days, read once at the end of each day. Low end above +2c: proposed to Kevin. High end under +2c: dropped. Otherwise it keeps recording, with no time limit. The first verdict stands.

**Every trade since a test's own preregistration counts, but the band is read from the close of Dec 3**, the day the rule was adopted. A day it would have cleared before the rule existed decides nothing.

| Test | Old verdict | Band widened for |
|---|---|---|
| `v4-edge20-shadow`, `v4-side50-shadow`, `v4-spread3-shadow` | n >= 100, own and paired low95 > 0; killed at 60 days or 300 trades | 47 (the board's family on Dec 2, frozen) |
| `oil-trend-agree-v1`, `oil-big-gap-v1` | n >= 150, own and paired low95 > 0; no stop | 47 |
| `v2-blend-shadow` | n >= 100, own and paired low95 > 0, then it switched the paper gate to itself | 47 |
| `v3-volregime-shadow` | the same bar, and only after the blend | 47 |
| `v5-binance-gold-shadow` | the same bar; stopped at 300 trades or 2027-01-15 | 47 |
| The main rule, each market (WTI and Brent as one) | 300 trades and low95 > 0, shown on the page | 1 (one preregistered rule) |

- **Nothing switches itself on.** The blend's automatic switch is removed: a pass is an alert and a decision for Kevin, like every other test.
- The paired comparison against the old baseline is still reported, not required.
- Tests already killed by their old rules stay killed: `v4-no-gold-shadow`, `v4-late-window-shadow`, `v4-per-commodity-shadow`, `v2-oil-shadow`.
- The real-money lane and its own checks are untouched. The old 300-trade bar stays in the API; the page no longer judges by it.

**Seen before this change** (Dec 3, net per contract): edge20 142 trades +1.9c, side50 147 +10.3c, spread3 52 +9.5c, trend-agree 101 +8.1c, big-gap 67 +5.0c, blend 12 -10.5c, vol-regime 35 +14.9c, Binance gold 8. Main rule: oil 311 +5.8c, gas 280 +0.2c, gold 199 -0.8c, silver 103 +1.3c, copper 424 -1.4c. No test had reached its old verdict and every band was inconclusive on Dec 3.

**What reading the past would have done.** Replaying the band over earlier days, side50 would have passed at the close of Nov 30 (117 trades, +15.2c, band +2.3 to +28.2) and been inconclusive the next day (+12.1c, -4.9 to +29.0). The main rule on copper would have been dropped at the close of Nov 18 (200 trades, band -11.4 to +1.2) and been inconclusive the next day. That is why reading starts on Dec 3 for both. It is also a warning: with few days the band is approximate and can be too narrow, so a pass is a proposal to check, not proof.

**How long it takes** (47c SD): a true +10c edge needs about 330 trades alone and 610 in the family of 47.
