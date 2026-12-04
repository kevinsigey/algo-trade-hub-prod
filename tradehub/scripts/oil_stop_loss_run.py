"""Score new oil paper trades on the recorded ticks: the stop-loss test into
the "oil_stop_loss" snapshot (#647) and the real-price test into "oil_real_ask".

    python -m tradehub.scripts.oil_stop_loss_run

Daily, inside the container that holds /cache/ticks. Reads the gated
rule's decisions, replays the recorded ticks, appends the new trades to
each snapshot. Rerunning changes nothing already scored, and a missed day
is caught up (kalshi_top is kept 60 days). Writes only the two
snapshot files; one test failing never stops the other.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime

from tradehub import oil_fifteen_rule as rule
from tradehub import oil_real_ask, snapshots
from tradehub import oil_stop_loss as osl
from tradehub.journal import store
from tradehub.scripts.tick_recorder import TICK_DIR

NAME = "oil_stop_loss"
TESTS = {NAME: osl, oil_real_ask.NAME: oil_real_ask}


def fetch_decisions(supa) -> list[dict]:
    return [r for r in store.select_all(
        supa, rule.DECISIONS_TABLE,
        lambda q: q.eq("action", "buy").in_("series", list(osl.SERIES))
                   .gte("window_open", osl.PREREG_AT.isoformat()), ("id",))
        if (r.get("gate_version") or "v1") == osl.GATE_VERSION]


def run_test(name: str, test, decisions: list[dict], now: datetime) -> dict:
    prev = snapshots.read_snapshot(name, max_age_seconds=float("inf"), now=now)
    if prev is None and snapshots.snapshot_path(name).exists():
        # Going on would start the record over and write it down for good.
        raise RuntimeError(f"{snapshots.snapshot_path(name)} exists but cannot be read")
    payload = osl.update((prev or {}).get("payload"), decisions, TICK_DIR, now, test.score, test.summary)
    snapshots.write_snapshot(name, payload, now=now)
    return payload["summary"]


def main() -> int:
    from tradehub.core.supabase_client import get_client

    # A missing tape must stop the job: it would be written down for good as gaps.
    if not os.path.isdir(os.path.join(TICK_DIR, "kalshi_top")):
        raise SystemExit(f"no kalshi_top ticks under {TICK_DIR}")
    now = datetime.now(UTC)
    decisions = fetch_decisions(get_client())
    failed = []
    for name, test in TESTS.items():
        try:
            print(json.dumps({"test": name, "at": now.isoformat(), **run_test(name, test, decisions, now)}))
        except Exception as exc:  # noqa: BLE001 -- the other test still runs; the exit code reports it
            failed.append(f"{name}: {type(exc).__name__}: {exc}")
    if failed:
        raise SystemExit("; ".join(failed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
