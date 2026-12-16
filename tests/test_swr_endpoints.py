"""Endpoint wiring for the SWR caches: /api/oil/fifteen-rule composes its
four builds at most once per TTL per client, and /api/gaps/desk serves its
last good payload when a rebuild fails instead of 500ing the visitor."""

from __future__ import annotations

import threading
import time

import pytest
from fastapi import HTTPException

from tradehub.api import main
from tradehub.api.swr import SwrCache


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met within timeout")


@pytest.fixture()
def fifteen_builds(monkeypatch):
    calls = {"record": 0, "fail": False}

    def record(_supa):
        calls["record"] += 1
        if calls["fail"]:
            raise RuntimeError("canceling statement due to statement timeout")
        return {"record_build": calls["record"]}

    monkeypatch.setattr("tradehub.oil_fifteen_rule.record", record)
    monkeypatch.setattr("tradehub.fifteen_blend.summary", lambda _s: {"blend": True})
    monkeypatch.setattr("tradehub.fifteen_volregime.summary", lambda _s: {"volregime": True})
    monkeypatch.setattr("tradehub.fifteen_volregime.decline_monitor", lambda _s, _n: [])
    monkeypatch.setattr("tradehub.metals_fifteen_rule.record", lambda _s: {"metals": True})
    monkeypatch.setattr("tradehub.fifteen_board.board", lambda _s: {"board": True})
    monkeypatch.setattr(main, "_FIFTEEN_RULE_CACHE", SwrCache(120))
    return calls


def test_fifteen_rule_composes_once_per_ttl(fifteen_builds):
    fake = object()
    first = main.oil_fifteen_rule(supabase=fake)
    second = main.oil_fifteen_rule(supabase=fake)
    assert first == second == {"record_build": 1,
                               "blend": {"blend": True}, "volregime": {"volregime": True},
                               "decline": [], "metals": {"metals": True}, "board": {"board": True}}
    assert fifteen_builds["record"] == 1


def test_fifteen_rule_rebuilds_for_a_new_client(fifteen_builds):
    assert main.oil_fifteen_rule(supabase=object())["record_build"] == 1
    assert main.oil_fifteen_rule(supabase=object())["record_build"] == 2


def test_fifteen_rule_failed_rebuild_keeps_the_last_good_payload(fifteen_builds, monkeypatch):
    cache = SwrCache(0.05)
    monkeypatch.setattr(main, "_FIFTEEN_RULE_CACHE", cache)
    fake = object()
    assert main.oil_fifteen_rule(supabase=fake)["record_build"] == 1

    fifteen_builds["fail"] = True
    time.sleep(0.08)  # past the TTL: the next hit serves stale and rebuilds
    assert main.oil_fifteen_rule(supabase=fake)["record_build"] == 1
    wait_for(lambda: cache.last_error is not None)
    # The failed (fail-soft, unavailable) build was never cached over the
    # last good payload, and serving it does not count as a fresh build.
    served = main.oil_fifteen_rule(supabase=fake)
    assert served["record_build"] == 1
    assert "unavailable" not in served


def test_fifteen_rule_cold_failure_serves_the_fail_soft_record_uncached(fifteen_builds):
    fifteen_builds["fail"] = True
    fake = object()
    first = main.oil_fifteen_rule(supabase=fake)
    assert first["unavailable"] is True
    # Nothing was cached: the next hit builds again rather than serving
    # the degraded payload for a TTL. (Each hit reads record twice: the
    # cache's strict build, then the route's fail-soft fallback.)
    second = main.oil_fifteen_rule(supabase=fake)
    assert second["unavailable"] is True
    assert fifteen_builds["record"] == 4


def test_a_restart_serves_the_saved_build_at_once_then_the_new_one(fifteen_builds, monkeypatch, tmp_path):
    from tradehub import snapshots
    from tradehub.api.routers import oil

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    assert main.oil_fifteen_rule(supabase=object())["record_build"] == 1  # saved on the way out

    cache, fake, gate = SwrCache(120), object(), threading.Event()
    monkeypatch.setattr(main, "_FIFTEEN_RULE_CACHE", cache)
    monkeypatch.setattr("tradehub.fifteen_board.board", lambda _s: gate.wait(5) and {"board": True})
    oil._seed_fifteen_rule(fake)
    assert main.oil_fifteen_rule(supabase=fake)["record_build"] == 1  # the new build is still running
    gate.set()
    wait_for(lambda: main.oil_fifteen_rule(supabase=fake)["record_build"] == 2)

    # A broken or failed save changes nothing: the cache just starts cold.
    snapshots.snapshot_path(oil._FIFTEEN_RULE_SNAPSHOT).write_text("{")
    monkeypatch.setattr(main, "_FIFTEEN_RULE_CACHE", SwrCache(120))
    oil._seed_fifteen_rule(fake)
    assert main.oil_fifteen_rule(supabase=fake)["record_build"] == 3


@pytest.fixture()
def gap_desk(monkeypatch):
    clock = Clock()
    calls = {"n": 0, "fail": False}

    def desk(_supa, _now):
        calls["n"] += 1
        if calls["fail"]:
            raise RuntimeError("canceling statement due to statement timeout")
        return {"desk_build": calls["n"]}

    monkeypatch.setattr("tradehub.gaps.report.desk", desk)
    cache = SwrCache(120, clock=clock)
    monkeypatch.setattr(main, "_GAP_DESK_CACHE", cache)
    return calls, clock, cache


def test_gap_desk_serves_last_good_when_the_rebuild_fails(gap_desk):
    calls, clock, cache = gap_desk
    fake = object()
    assert main.get_gap_desk(supabase=fake) == {"desk_build": 1}
    assert main.get_gap_desk(supabase=fake) == {"desk_build": 1}
    assert calls["n"] == 1

    clock.now = 200.0
    calls["fail"] = True
    # Stale payload served; the background rebuild's failure stays invisible.
    assert main.get_gap_desk(supabase=fake) == {"desk_build": 1}
    wait_for(lambda: cache.last_error is not None)
    assert main.get_gap_desk(supabase=fake) == {"desk_build": 1}


def test_gap_desk_cold_failure_still_raises_the_table_fault(gap_desk):
    calls, _clock, _cache = gap_desk
    calls["fail"] = True
    with pytest.raises(HTTPException):
        main.get_gap_desk(supabase=object())


def test_fifteen_rule_serves_the_jobs_snapshot_without_building(fifteen_builds, monkeypatch, tmp_path):
    from tradehub import snapshots
    from tradehub.api.routers import oil

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    snapshots.write_snapshot(oil.FIFTEEN_RULE_JOB_SNAPSHOT, {"board": {"from": "job"}})
    assert main.oil_fifteen_rule(supabase=object()) == {"board": {"from": "job"}}
    assert fifteen_builds["record"] == 0                       # nothing built in the server


def test_fifteen_rule_build_job_writes_the_snapshot(fifteen_builds, monkeypatch, tmp_path):
    from tradehub import snapshots
    from tradehub.api.routers import oil
    from tradehub.scripts import fifteen_rule_build

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    monkeypatch.setattr(fifteen_rule_build, "get_client", object)
    assert fifteen_rule_build.main() == 0
    saved = snapshots.read_snapshot(oil.FIFTEEN_RULE_JOB_SNAPSHOT, max_age_seconds=60)
    assert saved["payload"]["board"] == {"board": True}


def test_fifteen_rule_build_imports_on_its_own():
    """The job runs in a fresh interpreter: importing it must not hit the routers' circular import."""
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "import tradehub.scripts.fifteen_rule_build"],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-500:]
