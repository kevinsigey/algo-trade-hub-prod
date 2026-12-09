"""Cron entrypoint: free-model reads of stored earnings releases (tradehub/stock_lab/free_reads.py)."""

from __future__ import annotations

import json
import os
import sys

from tradehub.core.env import load_local_env
from tradehub.core.supabase_client import get_client
from tradehub.scripts.guidance_extract import _fetch_html
from tradehub.stock_lab.free_reads import run


def main() -> int:
    load_local_env()
    print(json.dumps(run(get_client(), fetch=_fetch_html, key=os.getenv("OPENROUTER_API_KEY", ""))), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
