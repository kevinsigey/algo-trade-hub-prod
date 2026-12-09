"""Strategy Lab stocks board: read-only, from the nightly "stock_lab"
snapshot (tradehub/scripts/stock_lab_run.py). Percentages only, so public.
A board whose data is past one weekday is served with stale=true."""

from __future__ import annotations

from datetime import date, datetime, timezone

import numpy as np
from fastapi import APIRouter, HTTPException

from tradehub import snapshots

router = APIRouter()
NAME = "stock_lab"
KEEP_SECONDS = 30 * 86400


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _payload() -> dict:
    env = snapshots.read_snapshot(NAME, max_age_seconds=KEEP_SECONDS)
    if env is None:
        raise HTTPException(status_code=503, detail="Strategy Lab has not been built yet; the nightly job writes it")
    return env["payload"]


@router.get("/api/lab/stocks", tags=["Strategy Lab"])
def lab_stocks() -> dict:
    payload = _payload()
    # Stale by the data's own date (the last shadow day), not by when the job ran: a job that runs on
    # top of a failed ideas-shadow must not present old rows as live.
    as_of = date.fromisoformat(str(payload.get("data_as_of") or payload["as_of"])[:10])
    stale = int(np.busday_count(as_of, _today())) > 1
    board = [{k: v for k, v in r.items() if k != "daily"} for r in payload["board"]]
    trials = [{k: v for k, v in t.items() if k != "series"} for t in payload.get("trials", [])]
    return {**payload, "board": board, "trials": trials, "stale": stale}


@router.get("/api/lab/stocks/{entry_id}", tags=["Strategy Lab"])
def lab_stock(entry_id: str) -> dict:
    payload = _payload()
    for group in ("board", "trials", "filings", "graveyard"):
        for row in payload.get(group, []):
            if row.get("id") == entry_id:
                return {**row, "group": group, "as_of": row.get("as_of") or payload["as_of"]}
    raise HTTPException(status_code=404, detail=f"no Strategy Lab entry {entry_id!r}")
