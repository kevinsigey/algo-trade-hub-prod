"""Count the hourly oil v7 trial's settled pairs into the `oil_v7_pairs` snapshot the Lab trials row reads.

~80s of paged reads at 24k targets, so it runs hourly in a throwaway container
(`docker compose run --rm`), not in the API or the journal job (which already runs past its timeout).

    python -m tradehub.scripts.oil_v7_pairs_run
"""
from __future__ import annotations

import sys
import time

from tradehub import snapshots
from tradehub.api import main as _app  # noqa: F401 -- the routers import the app module; load it first
from tradehub.api.routers.strategies import v7_pairs
from tradehub.core.supabase_client import get_client


def main() -> int:
    t = time.monotonic()
    n = v7_pairs(get_client())
    snapshots.write_snapshot("oil_v7_pairs", {"n": n})
    print(f"oil_v7_pairs={n} written in {time.monotonic() - t:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
