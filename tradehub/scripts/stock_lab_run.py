"""Rebuild the Strategy Lab stocks board and write the "stock_lab" snapshot.

    python -m tradehub.scripts.stock_lab_run

Weekdays after ideas-shadow (22:30 UTC) has appended the day. Reads the
public idea rows, each board idea's anchored run (spec + stored backtest
curve) and its shadow days, QQQ closes and the hub trials. One idea at a
time, named columns where it matters (container memory limit). No orders,
no table writes.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from tradehub import snapshots
from tradehub.stock_lab import books
from tradehub.stock_lab.board import build_board, muse_trials, on_board
from tradehub.workshop import data
from tradehub.workshop import store

NAME = "stock_lab"


def _ideas_builder():
    # Load the app first: routers.ideas imports api.main, which imports routers.ideas — entering the
    # cycle from the router side (as a standalone cron does) fails with a partially initialised module.
    from tradehub.api import main  # noqa: F401
    from tradehub.api.routers.ideas import _build_ideas
    return _build_ideas


def _default_ideas(supa) -> list[dict]:
    _build_ideas = _ideas_builder()
    return _build_ideas(supa, ())


def _default_trials(supa) -> list[dict]:
    from tradehub.api.routers.strategies import strategies_trials
    return strategies_trials(supabase=supa)["trials"]


def _anchored_run(supa, idea_id: int) -> dict | None:
    got = store.get_idea(supa, idea_id)
    row = (got or {}).get("idea") or {}
    run_id = row.get("live_run_id") if row.get("live_at") else row.get("tracked_run_id")
    return store.get_run(supa, run_id) if run_id else None


def _qqq(closes, start: date) -> dict[str, float]:
    frame = closes(["QQQ"], start - timedelta(days=10))
    rets = frame["QQQ"].pct_change().dropna()
    return {d.strftime("%Y-%m-%d"): float(v) for d, v in rets.items()}


def _read_all(supa, table: str, cols: str) -> list[dict]:
    rows, page = [], 1000
    while True:  # PostgREST caps a read at 1000 rows: page through, or the grade runs on a partial set
        got = (supa.table(table).select(cols).range(len(rows), len(rows) + page - 1).execute().data or [])
        rows += got
        if len(got) < page:
            break
    return rows


def _filing(supa, closes, now: datetime) -> dict | None:
    """The forward-file classifications graded vs SPY/QQQ (plan task 9). None when there are none yet."""
    from tradehub.valuation import classifications

    return _grade(_read_all(supa, classifications.TABLE, "ticker,classification,as_of,recorded_at"), closes, now)


def _free_filings(supa, closes, now: datetime) -> list[dict]:
    """The free model's reads (free_reads.py), graded the same way: the test from its start, and the
    backfill apart (a model may already know how those stocks moved)."""
    from tradehub.stock_lab import free_reads

    rows = [dict(r, recorded_at=r["created_at"]) for r in
            _read_all(supa, free_reads.TABLE, "ticker,classification,as_of,backfill,created_at")]
    return [{"id": "classifications-free", "name": "Free model (NVIDIA) vs SPY", "source": "hub",
             **_grade([r for r in rows if not r["backfill"]], closes, now)},
            {"id": "classifications-free-backfill", "name": "Free model, past filings (may know outcomes)",
             "source": "hub", **_grade([r for r in rows if r["backfill"]], closes, now)}]


def _grade(rows: list[dict], closes, now: datetime) -> dict:
    from tradehub.stock_lab.filings import grade_classifications

    rows = [r for r in rows if r.get("classification") in ("improved", "deteriorated")]
    if not rows:
        return grade_classifications([], pd.DataFrame(columns=["SPY", "QQQ"]), now.date())
    start = min(date.fromisoformat(str(r["as_of"])[:10]) for r in rows) - timedelta(days=10)
    names = sorted({str(r["ticker"]).upper() for r in rows})
    try:
        frame = closes(names + ["SPY", "QQQ"], start)
    except data.UnknownSymbol:
        # One delisted or mistyped name must not stop the grade every night: read names one by one.
        frame = closes(["SPY", "QQQ"], start)
        for t in names:
            try:
                frame = frame.join(closes([t], start)[[t]], how="left")
            except data.UnknownSymbol:
                print(f"stock_lab: filing reads skip {t}: no prices", flush=True)
    return grade_classifications(rows, frame, now.date())


def run(now: datetime, supa, *, ideas_fn=_default_ideas, closes=data.closes, trials_fn=_default_trials) -> dict:
    ideas = ideas_fn(supa)
    specs, curves, shadow, errors = {}, {}, {}, {}
    for idea in ideas:
        if not on_board(idea):
            continue
        try:  # one idea failing never stops the others (same rule as ideas_shadow)
            got = _anchored_run(supa, idea["id"])
            specs[idea["id"]] = (got or {}).get("spec") or {}
            curves[idea["id"]] = ((got or {}).get("result") or {}).get("curve") or []
            shadow[idea["id"]] = sorted(store.shadow_days(supa, idea["id"]), key=lambda r: r["day"])
        except Exception as exc:  # noqa: BLE001 -- retried tomorrow
            # Full text to the job log only; the public row gets the class name (no DB detail leaks).
            print(f"stock_lab: idea {idea['id']} not read: {type(exc).__name__}: {exc}", flush=True)
            errors[idea["id"]] = type(exc).__name__
    first = min((rows[0]["day"] for rows in shadow.values() if rows), default=None)
    try:
        qqq = _qqq(closes, date.fromisoformat(first[:10])) if first else {}
    except Exception:  # noqa: BLE001 -- no QQQ tonight: vs QQQ reads as a dash
        qqq = {}
    try:
        filing = _filing(supa, closes, now)
    except Exception as exc:  # noqa: BLE001 -- the board still builds; the card reads as a dash
        print(f"stock_lab: filing reads not graded: {type(exc).__name__}: {exc}", flush=True)
        filing = None
    try:
        free = _free_filings(supa, closes, now)
    except Exception as exc:  # noqa: BLE001 -- e.g. the table is not there yet: the rows are left out
        print(f"stock_lab: free filing reads not graded: {type(exc).__name__}: {exc}", flush=True)
        free = []
    payload = build_board(ideas, specs, curves, shadow, qqq, trials_fn(supa), now, errors, muse=muse_trials(now),
                          filing=filing, free_filings=free)
    snapshots.write_snapshot(NAME, payload, now=now)
    try:  # Broken ideas: paper orders off and an alert (plan task 10). Never stops the board.
        payload["demoted"] = [list(m) for m in books.apply_demotions(supa, payload["board"])]
    except Exception as exc:  # noqa: BLE001
        print(f"stock_lab: demotions not run: {type(exc).__name__}: {exc}", flush=True)
    return payload


def main() -> int:
    from tradehub.core.env import load_local_env  # same bootstrap as ideas_shadow
    from tradehub.core.supabase_client import get_client
    load_local_env()
    try:
        payload = run(datetime.now(UTC), get_client())
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"stock_lab": "failed", "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    print(json.dumps({"stock_lab": "ok", "board": len(payload["board"]), "counts": payload["counts"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
