from datetime import UTC, datetime, timedelta

import pytest
from journal_fakes import FakeJournalDB

from tradehub.journal.contract import CalendarEntry, Forecast, Settlement
from tradehub.journal.runner import run_journal

T0 = datetime(2026, 10, 1, 13, 0, tzinfo=UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class StubForecaster:
    """Three daily targets, one per day; forecasts 0.8 unless told otherwise; settles to 1."""

    name, version, cadence = "stub", "v1", "daily"

    def __init__(self, prob=0.8, missing=(), outcome=1):
        self.prob, self.missing, self.outcome = prob, set(missing), outcome

    def targets(self, now):
        return [CalendarEntry(f"test:day{i}", "test", "daily", T0 + timedelta(days=i), market_linked=True)
                for i in range(1, 4)]

    def forecast(self, entry, now):
        if entry.target in self.missing:
            return None
        return Forecast(self.name, self.version, entry.target, self.prob, market_prob=0.6, payload={"t": entry.target})

    def settle(self, target, now):
        return Settlement(target, self.outcome, "stub-source")


class Boom(StubForecaster):
    name = "boom"

    def targets(self, now):
        raise RuntimeError("feed down")


def test_freezes_every_open_target_once_and_never_twice():
    clock = Clock(T0)
    db = FakeJournalDB(clock)
    first = run_journal(db, [StubForecaster()], clock())
    again = run_journal(db, [StubForecaster()], clock())
    assert first["forecasters"]["stub@v1"]["frozen"] == 3
    assert again["forecasters"]["stub@v1"]["frozen"] == 0
    assert len(db.tables["journal_forecasts"]) == 3


def test_a_missing_input_is_a_gap_not_a_backfill():
    clock = Clock(T0)
    db = FakeJournalDB(clock)
    out = run_journal(db, [StubForecaster(missing={"test:day2"})], clock())
    assert out["forecasters"]["stub@v1"]["missed"] == 1
    clock.t = T0 + timedelta(days=5)  # day2's cutoff is long gone; the input "arrives" now
    later = run_journal(db, [StubForecaster()], clock())
    assert later["forecasters"]["stub@v1"]["frozen"] == 0
    assert "test:day2" not in {r["target"] for r in db.tables["journal_forecasts"]}


def test_settles_only_after_the_cutoff_and_scores_idempotently():
    clock = Clock(T0)
    db = FakeJournalDB(clock)
    run_journal(db, [StubForecaster()], clock())
    clock.t = T0 + timedelta(days=1, hours=1)  # only day1's cutoff has passed
    out = run_journal(db, [StubForecaster()], clock())
    assert out["forecasters"]["stub@v1"]["settled"] == 1
    card = db.tables["journal_scores"][0]
    assert card["n_settled"] == 1 and card["brier"] == pytest.approx(0.04)
    assert card["baseline"] == "market" and card["bss"] == pytest.approx(1 - 0.04 / 0.16)
    run_journal(db, [StubForecaster()], clock())
    assert len(db.tables["journal_scores"]) == 1 and db.tables["journal_scores"][0]["brier"] == card["brier"]


def test_one_failing_forecaster_does_not_stop_the_others():
    clock = Clock(T0)
    db = FakeJournalDB(clock)
    out = run_journal(db, [Boom(), StubForecaster()], clock())
    assert out["failures"] == ["boom@v1"]
    assert out["forecasters"]["stub@v1"]["frozen"] == 3


def test_the_already_frozen_check_asks_the_database_about_this_runs_targets_only():
    """The runner reads the frozen rows twice per run. The second read is the scorecard's and needs
    everything; the first is `entry.target in frozen` for the entries in hand, so it is a question
    about THIS run's targets and was paying for the forecaster's entire frozen history to answer it.

    Equivalence is what makes this safe, and it is why the filter is not a behaviour change: the set
    that comes back is only ever consulted through `entry.target`, and `entry.target` is one of the
    targets asked for. Recorded here rather than asserted on row counts, because a test that only
    counted rows would pass just as happily against the unfiltered read.
    """
    from tradehub.journal import store

    asked: list[list[str] | None] = []
    real = store.fetch_forecasts

    def spy(supa, forecaster, version, targets=None, columns="*"):
        asked.append(targets)
        return real(supa, forecaster, version, targets, columns)

    clock = Clock(T0)
    db = FakeJournalDB(clock)
    fc = StubForecaster()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(store, "fetch_forecasts", spy)
        first = run_journal(db, [fc], clock())
        again = run_journal(db, [fc], clock())

    assert [e.target for e in fc.targets(clock())] == ["test:day1", "test:day2", "test:day3"]
    # One filtered read per run; the scorecard read after it is the unfiltered one.
    assert asked == [["test:day1", "test:day2", "test:day3"], None] * 2, asked
    assert first["forecasters"]["stub@v1"]["frozen"] == 3
    assert again["forecasters"]["stub@v1"]["frozen"] == 0, "the filtered read lost the no-double-freeze rule"


def test_now_must_be_timezone_aware():
    with pytest.raises(ValueError, match="timezone-aware"):
        run_journal(FakeJournalDB(lambda: T0), [], datetime(2026, 10, 1, 8))  # noqa: DTZ001


def test_the_gate_uses_the_journal_scorecard_alone_once_a_forecaster_is_on_it():
    from tradehub.gate_status import latest_gate_statuses

    db = FakeJournalDB(lambda: T0)
    # Legacy tables say PROMOTED; the journal says SHADOW. The journal is the ledger of record.
    db.tables["backtest_runs"].append({"engine": "cpi", "engine_version": "v1", "gate_status": "PROMOTED",
                                       "created_at": "2026-09-01"})
    db.tables["track_record"].append({"engine": "cpi", "engine_version": "v1", "gate_status": "PROMOTED"})
    assert latest_gate_statuses(db, {("cpi", "v1")}) == {("cpi", "v1"): "PROMOTED"}  # not on the journal yet
    db.tables["journal_scores"].append({"forecaster": "cpi", "forecaster_version": "v1", "gate_status": "SHADOW"})
    assert latest_gate_statuses(db, {("cpi", "v1")}) == {("cpi", "v1"): "SHADOW"}


def test_the_gate_falls_back_when_the_journal_table_is_not_deployed_yet():
    from tradehub.gate_status import latest_gate_statuses

    class NoJournal(FakeJournalDB):
        def table(self, name):
            if name == "journal_scores":
                raise RuntimeError("Could not find the table 'public.journal_scores' in the schema cache")
            return super().table(name)

    assert latest_gate_statuses(NoJournal(lambda: T0), {("cpi", "v1")}) == {("cpi", "v1"): "SHADOW"}


def test_same_name_forecasters_run_in_registry_order_across_threads(monkeypatch):
    # v7 needs v4's row from this run and a cautious wrapper needs its inner's: one group, in order.
    import threading
    import time
    from types import SimpleNamespace

    from tradehub.journal import runner

    seen, lock = [], threading.Lock()

    def fake(supa, fc, now, freeze=True):
        time.sleep(0.05 if fc.version == "v4" else 0)
        with lock:
            seen.append(f"{fc.name}@{fc.version}")
        return {"frozen": 0}

    monkeypatch.setattr(runner, "run_forecaster", fake)

    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    fcs = [SimpleNamespace(name="oil_wti_hourly", version="v4"), SimpleNamespace(name="oil_wti_hourly_cautious", version="w"),
           SimpleNamespace(name="oil_wti_hourly", version="v7"), SimpleNamespace(name="gold", version="a")]
    out = runner.run_journal(None, fcs, datetime(2026, 12, 17, tzinfo=UTC))
    grp = [k for k in seen if k.startswith("oil_wti_hourly")]
    assert grp == ["oil_wti_hourly@v4", "oil_wti_hourly_cautious@w", "oil_wti_hourly@v7"]
    assert list(out["forecasters"]) == [f"{f.name}@{f.version}" for f in fcs] and out["failures"] == []


def test_each_thread_group_gets_its_own_client(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    used = []
    monkeypatch.setattr(runner, "run_forecaster", lambda supa, fc, now, freeze=True: used.append(supa) or {})
    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    fcs = [SimpleNamespace(name=n, version="v") for n in ("a", "b", "c")]
    runner.run_journal("shared", fcs, datetime(2026, 12, 17, tzinfo=UTC), new_client=object)
    assert len(set(map(id, used))) == 3 and "shared" not in used


def test_failed_forecasters_are_retried_once_after_the_parallel_pass(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    calls = []

    def flaky(supa, fc, now, freeze=True):
        calls.append(fc.name)
        if fc.name == "big" and calls.count("big") == 1:
            raise TimeoutError("statement timeout")
        return {}

    monkeypatch.setattr(runner, "run_forecaster", flaky)
    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    fcs = [SimpleNamespace(name=n, version="v") for n in ("big", "small")]
    out = runner.run_journal(None, fcs, datetime(2026, 12, 17, tzinfo=UTC))
    assert calls.count("big") == 2 and calls.count("small") == 1
    assert out["failures"] == [] and list(out["forecasters"]) == ["big@v", "small@v"]


class RateLimited(StubForecaster):
    """Settles day1, then the source answers 429 (Kalshi, Dec 18)."""

    def settle(self, target, now):
        if target != "test:day1":
            import requests
            raise requests.HTTPError("429", response=type("R", (), {"status_code": 429})())
        return super().settle(target, now)


def test_a_rate_limited_settle_still_scores_what_settled():
    clock = Clock(T0)
    db = FakeJournalDB(clock)
    run_journal(db, [RateLimited()], clock())
    clock.t = T0 + timedelta(days=5)
    out = run_journal(db, [RateLimited()], clock())
    assert out["failures"] == [] and out["forecasters"]["stub@v1"]["settled"] == 1
    assert db.tables["journal_scores"][0]["n_settled"] == 1


def test_the_big_turn_runs_first(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    order = []
    monkeypatch.setattr(runner.store, "count_forecasts", lambda supa, n, v: 200_000 if n == "big" else 10)
    monkeypatch.setattr(runner, "run_forecaster", lambda supa, fc, now, freeze=True: order.append(fc.name) or {})
    fcs = [SimpleNamespace(name=n, version="v") for n in ("big", "a", "b")]
    out = runner.run_journal(None, fcs, T0)
    assert order[0] == "big" and list(out["forecasters"]) == ["big@v", "a@v", "b@v"]


def test_a_spent_settle_budget_still_scores(monkeypatch):
    from tradehub.journal import runner

    clock = Clock(T0)
    db = FakeJournalDB(clock)
    run_journal(db, [StubForecaster()], clock())
    clock.t = T0 + timedelta(days=5)
    monkeypatch.setattr(runner, "SETTLE_BUDGET_S", -1)
    out = run_journal(db, [StubForecaster()], clock())
    assert out["failures"] == [] and out["forecasters"]["stub@v1"]["settled"] == 0
    assert db.tables["journal_scores"][0]["n_settled"] == 0


def test_big_groups_take_turns_scoring_by_hour(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    calls = []
    monkeypatch.setattr(runner.store, "count_forecasts", lambda supa, n, v: 200_000 if n.startswith("big") else 10)
    monkeypatch.setattr(runner, "run_forecaster",
                        lambda supa, fc, now, freeze=True, settle=True: calls.append((fc.name, settle)) or {})
    fcs = [SimpleNamespace(name=n, version="v") for n in ("big1", "big2", "a")]
    runner.run_journal(None, fcs, T0.replace(hour=4))
    assert calls[:2] == [("big1", True), ("big2", False)]
    calls.clear()
    out = runner.run_journal(None, fcs, T0.replace(hour=5), run_apart=lambda keys, timeout=900: {k: {"apart": True} for k in keys})
    assert calls[0] == ("big1", False) and out["forecasters"]["big2@v"] == {"apart": True}


def test_halves_score_alternate_light_groups_by_hour(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    calls = {}
    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    monkeypatch.setattr(runner, "run_forecaster",
                        lambda supa, fc, now, freeze=True, settle=True: calls.__setitem__(fc.name, settle) or {})
    fcs = [SimpleNamespace(name=n, version="v") for n in ("a", "b", "c")]
    runner.run_journal(None, fcs, T0.replace(hour=4), halves=True)
    assert calls == {"a": True, "b": False, "c": True}
    runner.run_journal(None, fcs, T0.replace(hour=5), halves=True)
    assert calls == {"a": False, "b": True, "c": False}


def test_settling_light_groups_run_apart_in_chunks(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    calls, apart = {}, []
    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    monkeypatch.setattr(runner, "run_forecaster",
                        lambda supa, fc, now, freeze=True, settle=True: calls.__setitem__(fc.name, settle) or {})
    fcs = [SimpleNamespace(name=n, version="v") for n in "abcdefghij"]
    out = runner.run_journal(None, fcs, T0.replace(hour=4), halves=True,
                             run_apart=lambda keys, timeout=900: apart.append(keys) or {k: {"apart": True} for k in keys})
    assert len(apart) == runner.CHUNKS and sorted(k for ks in apart for k in ks) == [f"{n}@v" for n in "acegi"]
    assert calls == {n: False for n in "bdfhj"} and out["failures"] == []


def test_chunks_past_the_budget_or_dead_still_freeze(monkeypatch):
    from types import SimpleNamespace

    from tradehub.journal import runner

    calls = []
    monkeypatch.setattr(runner.store, "count_forecasts", lambda *a: 0)
    monkeypatch.setattr(runner, "run_forecaster",
                        lambda supa, fc, now, freeze=True, settle=True: calls.append((fc.name, settle)) or {})
    fcs = [SimpleNamespace(name=n, version="v") for n in "ab"]
    dead = lambda keys, timeout=900: {k: {"error": "apart: TimeoutExpired"} for k in keys}  # noqa: E731
    out = runner.run_journal(None, fcs, T0.replace(hour=4), run_apart=dead)
    assert sorted(calls) == [("a", False), ("b", False)] and out["failures"] == ["a@v", "b@v"]
    calls.clear()
    monkeypatch.setattr(runner, "RUN_BUDGET_S", 0)
    out = runner.run_journal(None, fcs, T0.replace(hour=4), run_apart=dead)
    assert sorted(calls) == [("a", False), ("b", False)] and out["failures"] == []
