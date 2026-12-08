"""One pass of the GDELT energy-news ingest (tradehub/news_ingest.py, news spec Phase 2).

Run every 5 minutes by tradehub-news.timer through `tradehub-job news`, in its own throwaway
container (not the site's). Public GETs to GDELT and writes to news_energy_articles; no orders.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from tradehub import news_ingest

STATE = Path(os.getenv("TRADEHUB_NEWS_STATE", "/cache/news_ingest_state.json"))


def main() -> int:
    from tradehub.core.supabase_client import get_client

    out = news_ingest.run_pass(get_client(), datetime.now(UTC), STATE)
    print(json.dumps(out))
    return 1 if out["failed"] and not out["files"] else 0


if __name__ == "__main__":
    sys.exit(main())
