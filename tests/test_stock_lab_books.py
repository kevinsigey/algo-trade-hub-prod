from tests.workshop_fake import DB
from tradehub.stock_lab import books


def _act(book, idea, on=True, killed=None):
    return {"book": book, "idea_id": idea, "auto_orders": on, "killed_at": killed, "live_at": "2026-11-05"}


def test_role_moves_hold_off_main():
    acts = {"main": [_act("main", 33)], "big": [_act("big", 33)]}
    assert books.role_moves(acts, {33: "hold"}) == [("main", 33)]


def test_role_moves_option_off_big():
    assert books.role_moves({"main": [], "big": [_act("big", 16)]}, {16: "option"}) == [("big", 16)]


def test_role_moves_skip_off_and_killed():
    acts = {"main": [_act("main", 33, on=False), _act("main", 34, killed="x")], "big": []}
    assert books.role_moves(acts, {33: "hold", 34: "hold"}) == []


ROW = {"idea_id": 58, "status": "broken", "days": 30}


def test_demote_broken_only():
    acts = {"big": [_act("big", 58), _act("big", 59)], "main": []}
    board = [ROW, {"idea_id": 59, "status": "lagging", "days": 30}]
    assert books.demotions(board, acts) == [("big", 58)]


def test_demote_skips_killed_and_untracked():
    acts = {"big": [_act("big", 58, killed="x")], "main": [_act("main", 58, on=False)]}
    assert books.demotions([ROW], acts) == []


def test_demote_skips_a_manual_switch_back_on():
    # Kevin turned it back on after a demotion: it stays on.
    assert books.demotions([ROW], {"big": [_act("big", 58)]}, demoted_before={("big", 58)}) == []


def _db():
    db = DB()
    db.db["book_activations"] = [_act("big", 58)]
    db.db["order_switches"] = []
    db.db["watcher_alerts"] = []
    return db


def test_demote_idempotent():
    db = _db()
    assert books.apply_demotions(db, [ROW]) == [("big", 58)]
    assert books.apply_demotions(db, [ROW]) == []
    assert [s["by"] for s in db.db["order_switches"]] == ["strategy-lab:broken"]
    assert len([a for a in db.db["watcher_alerts"] if a.get("event") == "broken"
                or (a.get("evidence") or {}).get("event") == "broken"]) == 1


def test_on_track_60_is_an_alert_only():
    db = _db()
    books.apply_demotions(db, [{"idea_id": 58, "status": "on_track", "days": 60}])
    assert db.db["order_switches"] == [] and db.db["book_activations"][0]["auto_orders"] is True
    assert len(db.db["watcher_alerts"]) == 1


def test_dry_run_writes_nothing(capsys):
    from tradehub.scripts import lab_book_roles
    db = _db()
    db.db["book_activations"] = [_act("main", 33)]
    lab_book_roles.main([], supa=db, kinds={33: "hold"})
    assert db.db["order_switches"] == [] and db.db["book_activations"][0]["auto_orders"] is True
    assert "main 33" in capsys.readouterr().out


def test_dry_run_reads_kinds_from_the_snapshot(tmp_path, monkeypatch, capsys):
    from tradehub import snapshots
    from tradehub.scripts import lab_book_roles
    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    snapshots.write_snapshot("stock_lab", {"board": [{"idea_id": 33, "kind": "hold"}]})
    db = _db()
    db.db["book_activations"] = [_act("main", 33)]
    assert lab_book_roles.main([], supa=db) == [("main", 33)]


def test_nightly_job_demotes_a_broken_row(monkeypatch):
    from tradehub.scripts import stock_lab_run
    monkeypatch.setattr(stock_lab_run, "build_board", lambda *a, **k: {"board": [ROW], "counts": {}})
    monkeypatch.setattr(stock_lab_run.snapshots, "write_snapshot", lambda *a, **k: None)
    db = _db()
    db.db.update({"idea_shadow_days": [], "idea_runs": [], "forward_file_classifications": []})
    out = stock_lab_run.run(__import__("datetime").datetime(2026, 12, 9), db, ideas_fn=lambda _s: [],
                            trials_fn=lambda _s: [])
    assert out["demoted"] == [["big", 58]] and db.db["book_activations"][0]["auto_orders"] is False
