"""The freeze runner freezes every series before it settles or scores any (2026-11-29)."""
from datetime import UTC, datetime

from tradehub.scripts import fifteen_min_run


class _Fc:
    def __init__(self, name):
        self.name = name


def test_every_series_freezes_before_any_settles(monkeypatch):
    calls = []

    def fake(supa, fc, now, *, freeze=True, settle=True):
        calls.append((fc.name, freeze, settle))
        return {"registered": 0, "frozen": int(freeze), "missed": 0, "settled": int(settle), "gate_status": "ok"}

    monkeypatch.setattr(fifteen_min_run, "run_forecaster", fake)
    for mod, fn in ((fifteen_min_run.fifteen_tracking, "record_decisions"),
                    (fifteen_min_run.fifteen_tracking, "record_offsets")):
        monkeypatch.setattr(mod, fn, lambda *a, **k: {})
    out = fifteen_min_run.run(None, [_Fc("wti"), _Fc("brent")], datetime(2026, 11, 30, 15, 5, tzinfo=UTC))

    assert calls[:2] == [("wti", True, False), ("brent", True, False)]
    assert calls[2:] == [("wti", False, True), ("brent", False, True)]
    assert out["brent"] == {"registered": 0, "frozen": 1, "missed": 0, "settled": 1, "gate_status": "ok"}
