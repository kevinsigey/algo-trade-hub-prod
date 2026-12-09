from datetime import UTC, datetime

import pytest

from tradehub.api.routers import strategies
from tradehub.stock_lab.board import build_board
from tradehub.stock_lab.registry import TRIAL_ENTRIES

NOW = datetime(2026, 12, 8, 23, tzinfo=UTC)
HOLD = {"rules": None, "options": []}


def _idea(id_, **kw):
    base = {"id": id_, "title": f"Idea {id_}", "status": "live", "live_books": ["main"], "killed_at": None,
            "untracked_at": None, "hindsight_selected": True, "critic": {}, "live": {"as_of": "2026-12-08"}}
    return {**base, **kw}


def _curve(n=40, gap=0.0):
    return [{"t": f"2020-{1 + i // 20:02d}-{1 + i % 20:02d}", "idea": i * gap, "benchmark": 0.0} for i in range(n)]


def _days(rets, spy=0.0, bench=0.0):
    return [{"day": f"2026-11-{i + 1:02d}", "ret": r, "bench": bench, "spy": spy} for i, r in enumerate(rets)]


def _board(ideas, shadow, qqq=None, curves=None, trials=()):
    ids = [i["id"] for i in ideas]
    return build_board(ideas, {i: HOLD for i in ids}, curves or {i: _curve() for i in ids}, shadow,
                       qqq or {}, list(trials), NOW)


def test_board_orders_broken_first():
    b = _board([_idea(1), _idea(2)], {1: _days([0.0] * 5), 2: _days([-0.01] * 12)})
    assert [r["idea_id"] for r in b["board"]] == [2, 1]
    assert b["board"][0]["status"] == "broken" and b["board"][1]["status"] == "on_track"


def test_board_vs_spy_and_qqq():
    q = {"2026-11-01": 0.02, "2026-11-02": 0.0}
    row = _board([_idea(1)], {1: _days([0.01, 0.0])}, qqq=q)["board"][0]
    assert row["return_pct"] == pytest.approx(1.0)
    assert row["vs_spy"] == pytest.approx(1.0) and row["vs_qqq"] == pytest.approx((1.01 / 1.02 - 1) * 100)


def test_missing_qqq_day_is_none():
    row = _board([_idea(1)], {1: _days([0.01, 0.0])}, qqq={"2026-11-01": 0.0})["board"][0]
    assert row["vs_qqq"] is None


def test_board_graveyard():
    b = _board([_idea(1, status="killed", killed_at="2026-11-20T00:00:00Z", live_books=[]),
                _idea(2, untracked_at="2026-11-24T00:00:00Z", live_books=[])], {})
    assert b["board"] == []
    assert {(g["id"], g["why"]) for g in b["graveyard"]} == {("idea-1", "killed"), ("idea-2", "untracked")}


def test_board_waiting_idea():
    row = _board([_idea(1)], {1: []})["board"][0]
    assert row["status"] == "waiting" and row["return_pct"] is None and row["days"] == 0


def test_backtest_only_idea_is_not_on_board():
    assert _board([_idea(1, status="backtest", live_books=[])], {})["board"] == []


def test_board_counts():
    b = _board([_idea(1), _idea(2), _idea(3)], {1: _days([0.0] * 5), 2: _days([-0.01] * 12), 3: []},
               trials=[{"id": "leaps", "status": "recording"}, {"id": "weekend-fade", "status": "killed"},
                       {"id": "oil-real-ask", "status": "recording"}])
    assert b["counts"]["on_track"] == 1 and b["counts"]["broken"] == 1 and b["counts"]["lagging"] == 0
    assert b["counts"]["trials_recording"] == 1  # oil is not a stock trial
    assert [t["id"] for t in b["trials"]] == ["leaps", "weekend-fade"]


def test_trial_entries_match_served_ids():
    served = {t[0] for t in strategies.TRIALS}
    assert {e.id for e in TRIAL_ENTRIES} <= served
