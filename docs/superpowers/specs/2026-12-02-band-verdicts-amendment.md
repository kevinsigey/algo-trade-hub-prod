# Band verdicts for the newer paper tests: amendment (2026-12-02)

> The older 15-minute tests moved to the same band on 2026-12-03: [that amendment](2026-12-03-band-for-every-fifteen-test-amendment.md).

Kevin approved moving the newer paper tests from fixed trade counts to the board's band on 2026-12-02. Paper only: no orders, no migration, nothing live changes.

**Why.** A contract's P&L has an SD of about 47c, so a 50-150 trade check only sees an edge of 10c or more, and the fixed checks were read daily.

**The rule** (`tradehub/edge_stats.first_verdict`). The approximate anytime 95% band on net P&L per contract, trades clustered by ET day, at least 5 days. It is read once at the end of each day; the first day it clears decides, and later trades never reopen it. Once a gas candidate's verdict has been announced it stands, even if an older window settles late. Low end above +2c: proposed to Kevin. High end under +2c: dropped. Otherwise it keeps recording, with no time limit.

| Test | Old verdict | New verdict | Band widened for |
|---|---|---|---|
| Market-confirms (`confirm-shadow-v1`) | low95 > 0 at the first 150 settled, else kill | the band | 1 (one hypothesis) |
| `v6-gas-basis-shadow`, `v6-gas-move-gate-shadow` | n >= 100, own and paired low95 > 0; killed at 60 days or 300 trades | the band; paired low95 is reported, not required | 2 (the prereg's own family) |
| Skip-if-price-fell (#625) | at 50 fills, flagged mean P&L < 0 with upper 95% < 0 | the band on what skipping saves per contract (minus the flagged fill's P&L), against 0 rather than +2c | 1 |
| `v7-side50-late-shadow` | already the band; the scorer still applied the 60-day / 300-trade stop | the scorer now follows its prereg | 47 (the board's family on Dec 2, frozen) |

**Not moved: weekend fade (#640), confirmed by Kevin on Dec 2.** It makes about 45 trades a year, measured in percent. A band would need about 280 trades (6 years) to confirm its in-sample +0.134%. Its verdict is already read only at 40 and 60 trades, so daily looking does not bias it. It keeps its own rule.

**Seen before this change.** Market-confirms had 13 settled trades (-2.6c, 6 wins); late side50 had 11 (-3.4c); gas move-gate had 12 (+12.2c) and gas basis 15 (+10.8c), neither with a verdict; skip-if-price-fell had none, because live trading is paused and it only records live fills. Rules, entry times and preregistration times are unchanged, and no test had reached its old verdict.

**How long it takes** (47c SD): a true +10c edge needs about 330 trades alone, 380 in the gas family and 610 in the family of 47. A true +5c edge needs thousands.
