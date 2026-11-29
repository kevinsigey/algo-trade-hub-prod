"""Cron entrypoint: one 15-minute-model pass -- freeze, settle and score
for the fifteen_min forecasters only.

Kevin's call 2026-11-04: the model predicts EVERY 15-minute window, not
just the one window per hour the journal's run phase happened to sample.
The journal's own runner does the work (same freeze/settle/score path,
same dedupe), so this script only narrows the roster. It runs on the
VPS's deploy crontab every 5 minutes: the freeze band opens 1.5 minutes
into a window, so the +5 pass lands the freeze and the +10 pass dedupes.
The hourly journal run keeps passing over the same rows harmlessly.

Amendment 2026-11-08: after the journal passes, the same run also writes
the trade rule's tracking (tradehub/fifteen_tracking.py) -- one persisted
decision per targeted window and the per-offset shadow track for settled
windows. Same invocation, no new arguments; a tracking failure is reported
in the summary, never allowed to fail the freeze pass it rides on.

Amendment 2026-11-09: the same run also writes the oil minute-1 shadow
variant's grid and its once-a-day promotion evaluation
(tradehub/fifteen_shadow.py, preregistration
docs/superpowers/specs/2026-11-09-fifteen-shadow-oil-minute1-prereg.md),
under the same fail-soft rule.

Amendment 2026-11-18: the oil shadow (v2-oil-shadow) is KILLED on
Kevin's ruling of 2026-11-17 -- 246 fresh trades, net -4.8c per
contract, low95 -0.108, paired low95 -0.025, and deteriorating. Its
record and evaluation steps no longer run: nothing scores it, writes
its decisions, or can promote it, from this amendment on. The stored
rows stay as the record; the module stays for its readers (the
tracking gate-state reads and the blend's shared helpers). The kill
is terminal.

Amendment 2026-11-09 (metals): the roster itself now carries the metals
forecasters (gold/silver/copper-15m-v1, preregistration
docs/superpowers/specs/2026-11-09-metals-fifteen-prereg.md), so the freeze
pass covers them with no new invocation; the same run additionally writes
their tracking through the generalized fifteen_tracking passes, under the
same fail-soft rule. Their record is separate and is read from
tradehub/metals_fifteen_rule.py.

Amendment 2026-11-11: the same run also writes the self-weighting blend
shadow (tradehub/fifteen_blend.py, preregistration
docs/superpowers/specs/2026-11-11-fifteen-blend-shadow-prereg.md) -- its
decision record for all six series and its once-a-day promotion
evaluation, under the same fail-soft rule.

Amendment 2026-11-12: the same run also writes the volatility-regime
challenger (tradehub/fifteen_volregime.py, preregistration
docs/superpowers/specs/2026-11-13-fifteen-volregime-shadow-prereg.md) -- its
decision record and its once-a-day evaluation (a record only, it never
promotes), under the same fail-soft rule.

Amendment 2026-11-14: the same run also writes the Binance-tape gold
shadow (tradehub/fifteen_binance.py, preregistration
docs/superpowers/specs/2026-11-14-fifteen-binance-gold-shadow-prereg.md) --
its decision record and its once-a-day evaluation (a record only, it never
promotes), under the same fail-soft rule.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import Any

from tradehub import (
    fifteen_binance,
    fifteen_blend,
    fifteen_tracking,
    fifteen_volregime,
    metals_fifteen_rule,
)
from tradehub.core.env import load_local_env
from tradehub.core.supabase_client import get_client
from tradehub.data.kalshi_live import KalshiLive
from tradehub.journal.forecasters.fifteen_min import build_fifteen_min
from tradehub.journal.runner import run_forecaster


def run(supa, forecasters, now: datetime) -> dict[str, Any]:
    # Freeze every series before settling or scoring any of them (2026-11-29). The tape is fetched once at
    # `now`, but each series reads its Kalshi quote when its turn comes. Run in one pass, Brent's quote was
    # read only after WTI's full settle-and-score passes, so the frozen model price lagged the quote it was
    # compared with -- the likely source of the live lane's "edge gone at the live ask" skips on Brent.
    summary = {f.name: run_forecaster(supa, f, now, settle=False) for f in forecasters}
    for f in forecasters:
        scored = run_forecaster(supa, f, now, freeze=False)
        summary[f.name].update({k: scored[k] for k in ("settled", "gate_status")})
    for key, fn in (("fifteen_decisions", fifteen_tracking.record_decisions),
                    ("fifteen_offsets", fifteen_tracking.record_offsets),
                    ("fifteen_blend", fifteen_blend.record_blend),
                    ("fifteen_blend_eval", fifteen_blend.evaluate_daily),
                    ("fifteen_volregime", fifteen_volregime.record_volregime),
                    ("fifteen_volregime_eval", fifteen_volregime.evaluate_daily),
                    ("fifteen_binance", fifteen_binance.record_binance),
                    ("fifteen_binance_eval", fifteen_binance.evaluate_daily),
                    ("fifteen_metals_decisions",
                     lambda s, n: fifteen_tracking.record_decisions(
                         s, n, series_set=metals_fifteen_rule.SERIES, live_gate=False)),
                    ("fifteen_metals_offsets",
                     lambda s, n: fifteen_tracking.record_offsets(
                         s, n, series_set=metals_fifteen_rule.SERIES))):
        try:
            summary[key] = fn(supa, now)
        except Exception as exc:  # noqa: BLE001 -- tracking reports, it never blocks the freeze
            summary[key] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    return summary


def main() -> int:
    load_local_env()
    summary = run(get_client(), build_fifteen_min(KalshiLive()), datetime.now(UTC))
    print(json.dumps(summary, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
