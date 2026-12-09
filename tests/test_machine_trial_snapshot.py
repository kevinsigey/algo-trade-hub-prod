"""Plan task 7: Muse pushes its VM trials (retest-short, uw-flow, dissonance-gauge) to the hub as snapshots."""
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tradehub import snapshots
from tradehub.api import machine_keys, main
from tradehub.api.dependencies import get_supabase
from tradehub.stock_lab.board import build_board, muse_trials
from tests.test_valuation_verdicts import FakeClient

URL = "/api/v1/lab/trial-snapshot"
BODY = {
    "trial_id": "retest-short", "name": "Retest short", "status": "running", "as_of": "2026-12-08",
    "sessions_done": 12, "sessions_target": 40, "obs_count": 9, "obs_target": 60,
    "stats": {"mean_r": 0.21, "hit_rate": 0.56, "worst": None},
    "latest": {"date": "2026-12-08", "value": 0.4, "detail": "NVDA retest held"},
    "gates": {"promote": "mean R > 0.15 over 60 obs", "kill": "mean R < 0 after 30 obs"},
    "series": [{"date": "2026-12-05", "value": -0.2}, {"date": "2026-12-08", "value": 0.4}],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    c = FakeClient()
    main.app.dependency_overrides[get_supabase] = lambda: c
    yield c, TestClient(main.app), tmp_path
    main.app.dependency_overrides.clear()


def _key(c, scopes=("trials:write",)):
    _row, plaintext = machine_keys.create_key(c, "muse", list(scopes))
    return {"Authorization": f"Bearer {plaintext}"}


def test_snapshot_stored(env):
    c, client, tmp = env
    resp = client.post(URL, headers=_key(c), json=BODY)
    assert resp.status_code == 201, resp.text
    assert resp.json() == {"stored": "retest-short", "as_of": "2026-12-08"}
    stored = snapshots.read_snapshot("muse_trial_retest-short", max_age_seconds=1e9)["payload"]
    assert stored["series"][-1] == {"date": "2026-12-08", "value": 0.4}


def test_wrong_scope_403(env):
    c, client, tmp = env
    resp = client.post(URL, headers=_key(c, ("classifications:write",)), json=BODY)
    assert resp.status_code == 403
    assert not list(tmp.glob("muse_trial_*"))


@pytest.mark.parametrize("change", [
    {"surprise": 1},                                 # extra field
    {"stats": {"mean_r": "high"}},                   # string stat
    {"status": "winning"},                           # bad status
    {"trial_id": "../../etc"},                       # not an id
    {"series": [{"date": "2026-12-08", "value": 1}] * 2001},  # over the cap
])
def test_bad_body_422_nothing_stored(env, change):
    c, client, tmp = env
    resp = client.post(URL, headers=_key(c), json={**BODY, **change})
    assert resp.status_code == 422
    assert not list(tmp.glob("muse_trial_*"))


def test_board_includes_muse_trial_and_marks_stale(env):
    c, client, tmp = env
    client.post(URL, headers=_key(c), json=BODY)
    client.post(URL, headers=_key(c), json={**BODY, "trial_id": "uw-flow", "name": "UW flow", "as_of": "2026-12-01"})
    rows = muse_trials(datetime(2026, 12, 9, 23, tzinfo=UTC))
    by = {r["id"]: r for r in rows}
    assert by["retest-short"]["source"] == "muse" and by["retest-short"]["stale"] is False
    assert by["retest-short"]["n"] == 9 and by["retest-short"]["needed"] == 60
    assert by["retest-short"]["status"] == "recording"
    assert by["retest-short"]["gates"] == BODY["gates"]
    assert by["uw-flow"]["stale"] is True  # Dec 1 -> Dec 9 is past 2 weekdays
    board = build_board([], {}, {}, {}, {}, [], datetime(2026, 12, 9, 23, tzinfo=UTC), muse=rows)
    assert [t["id"] for t in board["trials"]] == ["retest-short", "uw-flow"]
    assert board["counts"]["trials_recording"] == 2


@pytest.mark.parametrize("raw", [
    '"stats": {"mean_r": NaN}', '"stats": {"mean_r": Infinity}',
    '"latest": {"date": "2026-12-08", "value": NaN, "detail": null}',
    '"series": [{"date": "2026-12-08", "value": -Infinity}]',
])
def test_non_finite_numbers_422_nothing_stored(env, raw):
    # A NaN stored in the snapshot would break the public board's JSON every night (security review).
    import json
    c, client, tmp = env
    key = raw.split(":")[0].strip('"')
    base = json.dumps({k: v for k, v in BODY.items() if k != key})
    resp = client.post(URL, headers={**_key(c), "Content-Type": "application/json"},
                       content=base[:-1] + ", " + raw + "}")
    assert resp.status_code == 422, resp.text
    assert not list(tmp.glob("muse_trial_*"))
