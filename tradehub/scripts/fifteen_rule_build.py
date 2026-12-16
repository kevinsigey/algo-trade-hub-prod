"""Build the /api/oil/fifteen-rule payload (the Strategy Lab scoreboard) outside the web server.

Run every 10 minutes in a throwaway container (`docker compose run --rm`), so the ~2-minute,
memory-heavy build never runs inside the API container the live lane shares. The API serves
this snapshot while it is under 30 minutes old (routers/oil.py FIFTEEN_RULE_JOB_SNAPSHOT).

    python -m tradehub.scripts.fifteen_rule_build
"""
from __future__ import annotations

import sys
import time

from fastapi.encoders import jsonable_encoder

from tradehub import snapshots
from tradehub.api import main as _app  # noqa: F401 -- the routers import the app module; load it first
from tradehub.api.routers.oil import FIFTEEN_RULE_JOB_SNAPSHOT, _fifteen_rule_payload
from tradehub.core.supabase_client import get_client


def main() -> int:
    t = time.monotonic()
    payload = _fifteen_rule_payload(get_client(), strict=True)  # strict: a failed read keeps the last good copy
    snapshots.write_snapshot(FIFTEEN_RULE_JOB_SNAPSHOT, jsonable_encoder(payload))
    print(f"fifteen-rule snapshot written in {time.monotonic() - t:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
