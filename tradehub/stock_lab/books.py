"""Book roles and Broken demotion (plan task 10). Paper books only.

Holds belong on the $1M book (big); timed and option ideas on Main. Nothing here ever puts an idea
on a book: going live stays the existing go-live tap. It only switches orders off.
"""
from __future__ import annotations

from tradehub import gate_alerts
from tradehub.workshop import store

ROLE = {"hold": "big", "timed": "main", "option": "main"}
BOOKS = ("main", "big")
BROKEN_BY, ROLES_BY = "strategy-lab:broken", "strategy-lab:roles"
ON_TRACK_ALERT_DAYS = 60


def _on(a: dict) -> bool:
    return bool(a.get("auto_orders")) and not a.get("killed_at") and bool(a.get("live_at"))


def role_moves(activations_by_book: dict[str, list[dict]], kinds: dict[int, str]) -> list[tuple[str, int]]:
    return [(book, a["idea_id"]) for book in BOOKS for a in activations_by_book.get(book, [])
            if _on(a) and kinds.get(a["idea_id"]) in ROLE and ROLE[kinds[a["idea_id"]]] != book]


def demotions(board: list[dict], activations_by_book: dict[str, list[dict]],
              demoted_before: set[tuple[str, int]] = frozenset()) -> list[tuple[str, int]]:
    broken = {r["idea_id"] for r in board if r.get("status") == "broken"}
    return [(book, a["idea_id"]) for book in BOOKS for a in activations_by_book.get(book, [])
            if a["idea_id"] in broken and _on(a) and (book, a["idea_id"]) not in demoted_before]


def activations_by_book(supa) -> dict[str, list[dict]]:
    return {b: store.activations(supa, b) for b in BOOKS}


def _demoted_before(supa) -> set[tuple[str, int]]:
    rows = supa.table(store.SWITCHES).select("idea_id,book").eq("by", BROKEN_BY).execute().data or []
    return {(r["book"], r["idea_id"]) for r in rows}


def apply_demotions(supa, board: list[dict]) -> list[tuple[str, int]]:
    """Switch Broken ideas off on every book they trade, and alert. A row On track for 60+ days alerts
    only: promoting a hold stays Kevin's go-live tap until a pass rule for holds is preregistered."""
    moves = demotions(board, activations_by_book(supa), _demoted_before(supa))
    for book, idea_id in moves:
        store.set_auto_book(supa, book, idea_id, False, by=BROKEN_BY)
        gate_alerts.write_gate_alert(
            supa, family="stock-lab", version=f"idea-{idea_id}", event="broken",
            title=f"Idea {idea_id} broken: orders off on {book}",
            body="10 trading days in a row under the backtest range (p5). Paper orders switched off.",
            evidence={"book": book, "idea_id": idea_id})
    for r in board:
        # ponytail: current status + days live, not an on-track streak; the alert dedupes per idea.
        if r.get("status") == "on_track" and (r.get("days") or 0) >= ON_TRACK_ALERT_DAYS:
            gate_alerts.write_gate_alert(
                supa, family="stock-lab", version=f"idea-{r['idea_id']}", event="on_track_60",
                title=f"Idea {r['idea_id']} on track for {r['days']} days",
                body="At or above the backtest middle. Alert only: going live stays your tap.",
                evidence={"idea_id": r["idea_id"], "days": r["days"]})
    return moves
