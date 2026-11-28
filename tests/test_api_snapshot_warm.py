"""Boot warm-up of the page snapshots: rebuilt only when one is missing or stale."""
from tradehub.api import main


def test_warm_rebuilds_only_when_a_snapshot_is_stale(monkeypatch):
    calls = []
    monkeypatch.setattr("tradehub.precompute.write_all", lambda supa, now: calls.append(supa) or {})
    monkeypatch.setattr(main, "get_supabase", lambda: "client")
    fresh = {"health": {}, "macro": {}, "weather": {}}
    monkeypatch.setattr("tradehub.api.shared._snapshot", lambda n: fresh.get(n))
    main._warm_page_snapshots()
    assert calls == []
    fresh.pop("macro")
    main._warm_page_snapshots()
    assert calls == ["client"]


def test_warm_never_raises(monkeypatch):
    def boom(_n):
        raise RuntimeError("disk")
    monkeypatch.setattr("tradehub.api.shared._snapshot", boom)
    main._warm_page_snapshots()  # logs, never raises
