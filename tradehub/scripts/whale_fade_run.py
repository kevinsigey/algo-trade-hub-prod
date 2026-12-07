"""One pass of the real-time NFL whale-fade paper record (tradehub/whale_fade.py).

Run every minute by tradehub-whale-fade.timer through `tradehub-job whale-fade`.
Paper only: public GETs and writes to the whale_fade_paper table, no orders.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from tradehub import whale_fade as wf
from tradehub.backtest.http import ThrottledGetJson
from tradehub.backtest.kalshi_history import KALSHI_PUBLIC_BASE

STATE_ENV = "TRADEHUB_WHALE_STATE"
DEFAULT_STATE = Path("/cache/whale_fade_state.json")


def main() -> int:
    from tradehub.core.supabase_client import get_client

    path = Path(os.getenv(STATE_ENV, str(DEFAULT_STATE)))
    state = wf.load_state(path)
    summary = wf.run_pass(datetime.now(UTC), ThrottledGetJson(min_interval=0.2), wf.Store(get_client()),
                          state, base=KALSHI_PUBLIC_BASE)
    wf.save_state(path, state)
    print(json.dumps(summary))
    return 0 if summary["listed"] else 1


if __name__ == "__main__":
    sys.exit(main())
