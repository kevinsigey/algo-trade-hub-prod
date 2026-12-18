"""Cron entrypoint: the hourly page snapshots (tradehub.precompute), apart from the journal job.

Dec 18: inside the journal job, Macro and Weather alone took 10+ minutes after scoring and ran the
job past its 20-minute systemd limit. Run by the deploy user's crontab at :45 as a compose-run job.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime

from tradehub.core.env import load_local_env
from tradehub.core.supabase_client import get_client
from tradehub.precompute import write_all


def main() -> int:
    load_local_env()
    out = write_all(get_client(), datetime.now(UTC))
    print(json.dumps({"at": datetime.now(UTC).isoformat(), **out}))
    return 0 if all(v == "written" or v.startswith("degraded") for v in out.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
