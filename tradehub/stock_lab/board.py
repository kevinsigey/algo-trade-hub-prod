"""The Strategy Lab stocks board: pure, from rows the nightly job reads.

Every Workshop idea on a paper book (live or tracking) gets a row with its
backtest-range status and its record against SPY and QQQ; killed and
untracked ideas go to the graveyard; the equity hub trials ride alongside.
Percentages only -- no account-derived dollars, so the payload is public.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np

from tradehub.stock_lab.range import cone, live_excess, range_status
from tradehub.stock_lab.registry import TRIAL_ENTRIES, workshop_entry

_ORDER = {"broken": 0, "lagging": 1, "on_track": 2, "pending": 3, "waiting": 4}
_TRIAL_IDS = [e.id for e in TRIAL_ENTRIES]


def _vs(rows: list[dict], other: list[float | None]) -> float | None:
    if not rows or any(v is None for v in other):
        return None
    idea = np.prod([1 + float(r["ret"]) for r in rows])
    return float((idea / np.prod([1 + float(v) for v in other]) - 1) * 100)


def _row(idea: dict, spec: dict, curve: list[dict] | None, days: list[dict], qqq: dict[str, float]) -> dict:
    entry = workshop_entry(idea, spec)
    c = cone(curve or [])
    live = live_excess(days) if days else []
    st = range_status(live, c)
    live_meta = idea.get("live") or {}
    return {
        "id": entry.id, "idea_id": idea["id"], "label": entry.label, "kind": entry.kind,
        "book": list(idea.get("live_books") or []), "days": len(days),
        "return_pct": float((np.prod([1 + float(r["ret"]) for r in days]) - 1) * 100) if days else None,
        "vs_bench": st["pct"],
        "vs_spy": _vs(days, [r.get("spy") for r in days]),
        "vs_qqq": _vs(days, [qqq.get(str(r["day"])[:10]) for r in days]),
        "status": st["status"], "under_days": st["under_days"],
        "cone": c, "live": live, "hindsight": bool(idea.get("hindsight_selected")),
        "claim": live_meta.get("claim"), "critic": idea.get("critic") or None,
        "since": days[0]["day"] if days else None, "as_of": days[-1]["day"] if days else live_meta.get("as_of"),
        "spec": entry.spec,
        "daily": [{**{k: r.get(k) for k in ("day", "ret", "bench", "spy")}, "qqq": qqq.get(str(r["day"])[:10])}
                  for r in days],
    }


def on_board(idea: dict) -> bool:
    if idea.get("killed_at") or idea.get("untracked_at"):
        return False
    return bool(idea.get("live_books")) or idea.get("status") in ("live", "tracking")


def build_board(ideas: list[dict], specs: dict[int, dict], curves: dict[int, list[dict]],
                shadow: dict[int, list[dict]], qqq: dict[str, float], trials: list[dict],
                now: datetime, errors: dict[int, str] | None = None) -> dict:
    """`errors`: ideas the job could not read tonight; their rows say so (status pending) instead of
    passing for a fresh record or dropping off the board."""
    errors = errors or {}
    board, graveyard = [], []
    for idea in ideas:
        if idea.get("killed_at") or idea.get("untracked_at"):
            why = "killed" if idea.get("killed_at") else "untracked"
            graveyard.append({"id": f"idea-{idea['id']}", "label": idea.get("title"), "why": why,
                              "at": idea.get("killed_at") or idea.get("untracked_at")})
        elif on_board(idea):
            row = _row(idea, specs.get(idea["id"]) or {}, curves.get(idea["id"]), shadow.get(idea["id"]) or [], qqq)
            if idea["id"] in errors:
                row.update(status="pending", error=errors[idea["id"]])
            board.append(row)
    board.sort(key=lambda r: (_ORDER[r["status"]], -r["under_days"], -r["days"]))
    graveyard.sort(key=lambda g: g["at"] or "", reverse=True)
    stock_trials = sorted((dict(t, source="hub") for t in trials if t.get("id") in _TRIAL_IDS),
                          key=lambda t: _TRIAL_IDS.index(t["id"]))
    counts = {s: sum(r["status"] == s for r in board) for s in ("on_track", "lagging", "broken")}
    counts["trials_recording"] = sum(t.get("status") == "recording" for t in stock_trials)
    counts["filing_n"] = counts["filing_needed"] = None  # phase 2
    days = [str(r["as_of"])[:10] for r in board if r["days"]]
    return {"as_of": now.isoformat(), "data_as_of": max(days, default=None), "counts": counts, "board": board, "trials": stock_trials,
            "filings": [], "graveyard": graveyard}
