"""Rebuild the page snapshots (health, macro, weather, weather map) now.

    python -m tradehub.scripts.precompute_warm

The hourly journal run writes these snapshots; a deploy that restarts the
container mid-run kills that write, and the pages then fall back to their
slow live builds (/api/macro took 19-90s cold) until the next hourly run.
The deploy workflow starts this right after a deploy, detached, so the
first visitor never pays the cold build. Read-only apart from the snapshot
files; never fatal.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime

from tradehub.core.env import load_local_env
from tradehub.core.supabase_client import get_client
from tradehub.precompute import write_all


def main() -> int:
    load_local_env()
    print(json.dumps({"precompute_warm": write_all(get_client(), datetime.now(UTC))}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
