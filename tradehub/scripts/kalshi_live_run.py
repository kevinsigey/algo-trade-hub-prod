"""Timer entrypoint: the Kalshi LIVE micro-pilot lane (issue #590).

Runs tradehub/kalshi_live_lane.py's run_once against Kevin's live
Kalshi account: reconcile open live rows, evaluate the pilot's gates,
then trade fresh RAW-rule buys on the three locked series at the
pilot's sizing. Refuses loudly (exit 1) whenever the live guard fails
-- a runner without KALSHI_LIVE_ENABLED=1, KALSHI_LIVE_ENV=live and
the production host places nothing. Ships with the enable flag unset;
Kevin sets it himself after reviewing the merged PR.

Execution amendment (2026-11-25, issue #619): the freeze->send gap of
the old 5-minute cadence (46-55s on the Nov 25 unfilleds) lost the
race on a moving tape, so the installed cron now runs this entrypoint
every minute with `--loop 55 --interval 8`: passes repeat inside the
minute and a frozen decision is sent within seconds of landing. Each
pass still records latency_s on its rows, so the improvement is
measured by the same field that exposed the problem. A pass that
raises is printed and the loop carries on; a guard refusal still
exits 1 at once.

Timing amendment (2026-12-07, Kevin): the 8s interval left a 6-7s
freeze->send gap on the first side50 day (15 of 20 decisions skipped
because the ask had moved). During each window's freeze minute and the
one after, passes now repeat every FAST_S seconds; the rest of the
minute keeps --interval.

Loop amendment (2026-12-28, Kevin): the cron now runs `--loop 3300` (one long loop, restarted by
the next minute's cron through flock if it ends or dies) instead of `--loop 45`. Each restart cost
~8 s of startup plus the rest of the minute, so ~21% of orders went out over 4 s after the
decision. Paired with the lane's 3 s freshness limit.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime

from tradehub.core.env import load_local_env
from tradehub.core.kalshi_live_portfolio import KalshiLivePortfolio
from tradehub.core.supabase_client import get_client
from tradehub.fifteen_candidates import LIVE_MINUTE
from tradehub.kalshi_live_lane import SCHEDULE_FILES, run_once


def _arg_value(flag: str) -> float | None:
    if flag not in sys.argv:
        return None
    try:
        return float(sys.argv[sys.argv.index(flag) + 1])
    except (IndexError, ValueError):
        return None


FAST_S = 1.0
POLL_S = 0.25


def _mtime() -> float | None:
    """Newest change to any rule's decision file (the time-of-day schedule reads all)."""
    times = []
    for path in SCHEDULE_FILES.values():
        try:
            times.append(os.stat(path).st_mtime)
        except OSError:
            continue
    return max(times) if times else None


def sleep_for(interval: float, now: datetime) -> float:
    """FAST_S in a window's freeze minute (LIVE_MINUTE) and the minute
    after, when frozen decisions land; the normal interval otherwise."""
    fast = now.minute % 15 in (LIVE_MINUTE, LIVE_MINUTE + 1)
    return min(FAST_S, interval) if fast else interval  # fast never slows a shorter interval


def main() -> int:
    load_local_env()
    try:
        portfolio = KalshiLivePortfolio()
    except ValueError as exc:
        print(json.dumps({"kalshi_live": "refused", "reason": str(exc)}))
        return 1
    supa = get_client()
    loop_s = _arg_value("--loop") or 0.0
    interval = _arg_value("--interval") or 8.0
    started = time.monotonic()
    while True:
        seen = _mtime()
        try:
            summary = run_once(supa, portfolio, datetime.now(UTC))
        except Exception as exc:  # noqa: BLE001 -- one bad pass must not kill the loop
            summary = {"errors": [f"pass raised: {exc}"]}
        print(json.dumps({"kalshi_live": summary}, default=str), flush=True)
        if "refused" in summary:
            return 1
        wait = sleep_for(interval, datetime.now(UTC))
        if loop_s <= 0 or time.monotonic() - started + wait >= loop_s:
            return 0
        # Fast decisions (2026-12-08): wake as soon as the recorder publishes one.
        left = wait
        while left > 1e-9 and _mtime() == seen:
            step = min(POLL_S, left)
            time.sleep(step)
            left -= step


if __name__ == "__main__":
    sys.exit(main())
