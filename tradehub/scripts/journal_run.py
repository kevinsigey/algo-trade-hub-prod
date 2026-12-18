"""Cron entrypoint: one prediction-journal run (freeze -> settle -> score for every forecaster).

Run hourly by the VPS `tradehub-journal.timer` (vps-stack). Each forecaster decides from its own
calendar whether anything is due, so an hourly run is cheap when nothing is.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime

from tradehub.core.env import load_local_env
from tradehub.core.supabase_client import get_client, new_client
from tradehub.health import collect_health
from tradehub.health_alerts import alert_on_failures
from tradehub.journal.preview import run_previews
from tradehub.journal.registry import FORECASTERS, RETIRED
from tradehub.journal.runner import run_journal


def run_apart(keys: list[str], timeout: float = 900) -> dict:
    """Score `keys` in a child process (see run_journal). A crash or timeout fails just those keys."""
    try:
        done = subprocess.run([sys.executable, "-m", "tradehub.scripts.journal_run", "--only", ",".join(keys)],
                              stdout=subprocess.PIPE, text=True, timeout=timeout, check=True)
        return json.loads(done.stdout.strip().splitlines()[-1])
    except Exception as exc:  # noqa: BLE001
        return {k: {"error": f"apart: {type(exc).__name__}: {exc}"} for k in keys}


def only(keys: str) -> int:
    want = set(keys.split(","))
    pick = [f for f in FORECASTERS if f"{f.name}@{f.version}" in want]
    gone = [f for f in RETIRED if f"{f.name}@{f.version}" in want]
    out = run_journal(get_client(), pick, datetime.now(UTC), retired=gone, new_client=new_client)
    print(json.dumps(out["forecasters"], default=str))
    return 0


def main() -> int:
    load_local_env()
    if sys.argv[1:2] == ["--only"]:
        return only(sys.argv[2])
    supa = get_client()
    summary = run_journal(supa, FORECASTERS, datetime.now(UTC), retired=RETIRED, new_client=new_client,
                          run_apart=run_apart, halves=True)

    # Preview of the next jobs/CPI release: never scored, never fatal to the run above.
    try:
        summary["previews"] = run_previews(supa, datetime.now(UTC))["previews"]
    except Exception as exc:  # noqa: BLE001
        summary["previews"] = f"failed: {exc}"

    # The gap tracker: a paper ledger beside the journal, on the same clock. Never fatal to the run above.
    try:
        from tradehub.gaps.run import run_tracker

        summary["gap_tracker"] = run_tracker(supa, datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001
        summary["gap_tracker"] = f"failed: {exc}"

    # Failure notifier, scoped to the two things this job is asked to alert on: the run itself failing,
    # and a daily family freezing nothing for 24h. Timer staleness and the order-book file are on the
    # /health page but are NOT alerts here -- a scan that has not run for 3h is a fact about the scan
    # job, and paging about it from the journal cron would report someone else's outage under our name.
    report = collect_health(supa)
    alertable = [p for p in report["problems"] if "froze nothing" in p]
    gaps = summary["gap_tracker"]
    if isinstance(gaps, str) or gaps.get("errors"):
        alertable.append(f"gap tracker: {gaps if isinstance(gaps, str) else '; '.join(gaps['errors'])}")
    if summary["failures"]:
        alertable.append(f"journal run failed for: {', '.join(summary['failures'])}")
    alert_on_failures({**report, "problems": alertable})

    # Page precompute (step 5): persist the slow read-only pages' payloads
    # for the API to serve. Reuses the health report computed above; never
    # fatal to the run.
    try:
        from tradehub.precompute import write_all

        summary["precompute"] = write_all(supa, datetime.now(UTC), health_report=report)
    except Exception as exc:  # noqa: BLE001
        summary["precompute"] = f"failed: {exc}"

    print(json.dumps(summary, default=str))
    return 1 if summary["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
