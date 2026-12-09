from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.workshop_fake import DB
from tradehub import snapshots
from tradehub.api import main
from tradehub.scripts import stock_lab_run

NOW = datetime(2026, 12, 8, 23, tzinfo=UTC)
CURVE = [{"t": f"2020-{1 + i // 20:02d}-{1 + i % 20:02d}", "idea": 0.0, "benchmark": 0.0} for i in range(40)]


@pytest.fixture(autouse=True)
def snap_dir(tmp_path, monkeypatch):
    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    return tmp_path


def _db():
    db = DB()
    db.db["ideas"] = [{"id": 58, "title": "Chips", "live_at": "2026-11-02T15:00:00Z", "live_run_id": 7}]
    db.db["idea_runs"] = [{"id": 7, "idea_id": 58, "variation": 1, "spec": {"rules": None, "options": []},
                           "result": {"curve": CURVE}}]
    db.db["idea_shadow_days"] = [{"idea_id": 58, "day": "2026-12-07", "ret": 0.01, "bench": 0.0, "spy": 0.0},
                                 {"idea_id": 58, "day": "2026-12-08", "ret": 0.0, "bench": 0.0, "spy": 0.01}]
    return db


def _ideas(_supa):
    return [{"id": 58, "title": "Chips", "status": "live", "live_books": ["main", "big"], "killed_at": None,
             "untracked_at": None, "hindsight_selected": True, "critic": {"main": {"recommendation": "HOLD"}},
             "live": {"as_of": "2026-12-08"}},
            {"id": 59, "title": "Oil", "status": "killed", "killed_at": "2026-11-20T00:00:00Z", "live_books": []}]


def _closes(tickers, start, **_):
    import pandas as pd
    return pd.DataFrame({"QQQ": [100.0, 102.0, 102.0]},
                        index=pd.to_datetime(["2026-12-04", "2026-12-07", "2026-12-08"]))


def _run(now=NOW):
    return stock_lab_run.run(now, _db(), ideas_fn=_ideas, closes=_closes,
                             trials_fn=lambda _s: [{"id": "leaps", "status": "recording", "n": 0, "needed": 4}])


def _get(path, now=NOW, monkeypatch=None):
    return TestClient(main.app).get(path)


def test_run_writes_snapshot():
    payload = _run()
    env = snapshots.read_snapshot("stock_lab", max_age_seconds=10 ** 9)
    assert env["payload"]["board"][0]["idea_id"] == 58 == payload["board"][0]["idea_id"]
    row = payload["board"][0]
    assert row["vs_qqq"] == pytest.approx((1.01 / 1.02 - 1) * 100) and row["status"] == "on_track"
    assert payload["graveyard"][0]["id"] == "idea-59" and payload["trials"][0]["id"] == "leaps"


def test_stocks_endpoint_reads_snapshot(monkeypatch):
    _run()
    monkeypatch.setattr("tradehub.api.routers.lab._today", lambda: NOW.date())
    body = _get("/api/lab/stocks").json()
    assert body["stale"] is False and body["board"][0]["id"] == "idea-58"
    assert "daily" not in body["board"][0]


def test_stocks_stale_snapshot_shown(monkeypatch):
    _run()
    monkeypatch.setattr("tradehub.api.routers.lab._today", lambda: datetime(2026, 12, 11).date())
    r = _get("/api/lab/stocks")
    assert r.status_code == 200 and r.json()["stale"] is True and r.json()["board"]


def test_stocks_no_snapshot_is_503_with_message():
    r = _get("/api/lab/stocks")
    assert r.status_code == 503 and "not been built" in r.json()["detail"]


def test_entry_detail_has_daily():
    _run()
    body = _get("/api/lab/stocks/idea-58").json()
    assert [d["day"] for d in body["daily"]] == ["2026-12-07", "2026-12-08"]
    assert body["daily"][0]["qqq"] == pytest.approx(0.02)


def test_entry_detail_404_unknown():
    _run()
    assert _get("/api/lab/stocks/idea-999").status_code == 404


def test_public_payload_has_no_dollars():
    _run()
    text = _get("/api/lab/stocks").text.lower()
    assert not any(k in text for k in ("usd", "equity", "notional", "market_value"))


def test_stale_when_the_data_lags_though_the_job_ran(monkeypatch):
    # ideas-shadow failed for days but stock_lab still ran tonight: the board is stale, by its data date.
    _run(now=datetime(2026, 12, 11, 23, tzinfo=UTC))  # last shadow day is Dec 8
    monkeypatch.setattr("tradehub.api.routers.lab._today", lambda: datetime(2026, 12, 11).date())
    body = _get("/api/lab/stocks").json()
    assert body["stale"] is True and body["data_as_of"] == "2026-12-08"


def test_one_bad_idea_does_not_sink_the_run(monkeypatch):
    real = stock_lab_run.store.shadow_days

    def boom(supa, idea_id):
        raise RuntimeError("db hiccup") if idea_id == 58 else real(supa, idea_id)
    monkeypatch.setattr(stock_lab_run.store, "shadow_days", boom)
    payload = _run()
    row = payload["board"][0]
    assert row["idea_id"] == 58 and row["status"] == "pending" and row["error"] == "RuntimeError"


def test_qqq_fetch_failure_leaves_vs_qqq_empty():
    def no_prices(*_a, **_k):
        raise OSError("yahoo down")
    payload = stock_lab_run.run(NOW, _db(), ideas_fn=_ideas, closes=no_prices, trials_fn=lambda _s: [])
    assert payload["board"][0]["vs_qqq"] is None and payload["board"][0]["vs_spy"] is not None


def test_job_loads_the_ideas_builder_in_a_fresh_interpreter():
    # The cron runs the job alone, not inside the API app: the ideas router must import cleanly.
    import subprocess
    import sys as _sys
    code = "from tradehub.scripts import stock_lab_run as s; assert callable(s._ideas_builder())"
    done = subprocess.run([_sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-400:]


def test_list_strips_trial_series_detail_keeps_it(tmp_path, monkeypatch):
    from tradehub import snapshots
    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    snapshots.write_snapshot("stock_lab", {"as_of": "2026-12-08T23:00:00+00:00", "data_as_of": "2026-12-08",
                                           "counts": {}, "board": [], "filings": [], "graveyard": [],
                                           "trials": [{"id": "uw-flow", "source": "muse", "series": [{"date": "2026-12-08", "value": 1.0}]}]})
    monkeypatch.setattr("tradehub.api.routers.lab._today", lambda: datetime(2026, 12, 9).date())
    assert "series" not in _get("/api/lab/stocks").json()["trials"][0]
    assert _get("/api/lab/stocks/uw-flow").json()["series"] == [{"date": "2026-12-08", "value": 1.0}]


def test_job_grades_filing_reads(monkeypatch):
    import numpy as np
    import pandas as pd
    idx = pd.bdate_range("2026-06-01", periods=40)
    up = np.r_[100.0, np.linspace(100, 103, 21), np.full(18, 103.0)]

    def closes(tickers, start, **_):
        return pd.DataFrame({t: (up if t == "UP" else np.full(40, 100.0)) for t in tickers}, index=idx)
    db = _db()
    db.db["forward_file_classifications"] = [
        {"ticker": "UP", "classification": "improved", "as_of": "2026-06-01"},
        {"ticker": "ZZ", "classification": "intact", "as_of": "2026-06-01"}]
    payload = stock_lab_run.run(NOW, db, ideas_fn=_ideas, closes=closes, trials_fn=lambda _s: [])
    f = payload["filings"][0]
    assert f["id"] == "classifications" and f["n_graded"] == 1 and f["spread_20"] == pytest.approx(3.0)
    assert payload["counts"]["filing_n"] == 1


def test_filing_failure_leaves_the_board(monkeypatch):
    monkeypatch.setattr(stock_lab_run, "_filing", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    payload = _run()
    assert payload["board"] and payload["counts"]["filing_n"] is None


def _idx_closes(up_tickers=("UP",)):
    import numpy as np
    import pandas as pd
    from tradehub.workshop.data import UnknownSymbol
    idx = pd.bdate_range("2026-06-01", periods=40)
    up = np.r_[100.0, np.linspace(100, 103, 21), np.full(18, 103.0)]

    def closes(tickers, start, **_):
        if "BAD" in tickers:
            raise UnknownSymbol("no daily prices for BAD")
        return pd.DataFrame({t: (up if t in up_tickers else np.full(40, 100.0)) for t in tickers}, index=idx)
    return closes


def test_one_unknown_ticker_does_not_stop_the_filing_grade():
    db = _db()
    db.db["forward_file_classifications"] = [
        {"ticker": "UP", "classification": "improved", "as_of": "2026-06-01"},
        {"ticker": "BAD", "classification": "improved", "as_of": "2026-06-01"}]
    payload = stock_lab_run.run(NOW, db, ideas_fn=_ideas, closes=_idx_closes(), trials_fn=lambda _s: [])
    assert payload["filings"][0]["n_graded"] == 1



def test_detail_route_finds_a_filing_row():
    snapshots.write_snapshot("stock_lab", {"as_of": "2026-12-08T23:00:00+00:00", "counts": {}, "board": [],
                                           "trials": [], "graveyard": [],
                                           "filings": [{"id": "valuation-debates", "name": "Valuation debates"}]})
    assert _get("/api/lab/stocks/valuation-debates").status_code == 200
