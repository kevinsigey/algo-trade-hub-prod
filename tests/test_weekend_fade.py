"""#640: the weekend-fade scorer."""
from datetime import UTC, date, datetime

from tradehub import weekend_fade as wf


def test_qualifying_sessions_weekends_and_holidays():
    got = wf.qualifying_sessions(date(2026, 11, 24), date(2026, 12, 1))
    # Mon Nov 30 follows Fri Nov 27; Fri Nov 27 follows Wed Nov 25 (Thanksgiving) -- 2 days, no.
    assert got == [(date(2026, 11, 30), date(2026, 11, 27))]
    # A Monday holiday: Tue Jan 20 2026 follows Fri Jan 16 (MLK day closed).
    assert (date(2026, 1, 20), date(2026, 1, 16)) in wf.qualifying_sessions(date(2026, 1, 19), date(2026, 1, 21))
    # A weekday holiday that leaves a 2-night gap does not qualify: Fri Jul 3 2026 closed, Mon Jul 6 does (4 days).
    assert wf.qualifying_sessions(date(2026, 7, 6), date(2026, 7, 6)) == [(date(2026, 7, 6), date(2026, 7, 2))]


def test_anchors_are_the_candles_ending_at_4pm_and_9am_et():
    a, b = wf.anchors(date(2026, 11, 30), date(2026, 11, 27))
    assert datetime.fromtimestamp(a, UTC) == datetime(2026, 11, 27, 20, tzinfo=UTC)  # 15:00 EST open
    assert datetime.fromtimestamp(b, UTC) == datetime(2026, 11, 30, 13, tzinfo=UTC)  # 08:00 EST open


def _closes(move_pct):
    a, b = wf.anchors(date(2026, 11, 30), date(2026, 11, 27))
    return {a: 100.0, b: 100.0 * (1 + move_pct / 100)}


BARS = {"SPY": {date(2026, 11, 30): (100.0, 101.0)}, "QQQ": {date(2026, 11, 30): (100.0, 99.0)}}


def test_sign_convention_fades_btc():
    up = wf.trade(date(2026, 11, 30), date(2026, 11, 27), _closes(2.0), BARS, "coinbase")
    assert up["pnl_pct"] == {"SPY": round(-1.0 - 0.02, 4), "QQQ": round(1.0 - 0.02, 4)}  # BTC up: short
    down = wf.trade(date(2026, 11, 30), date(2026, 11, 27), _closes(-2.0), BARS, "coinbase")
    assert down["pnl_pct"]["SPY"] == round(1.0 - 0.02, 4)  # BTC down: long


def test_threshold_and_missing_anchor():
    at = wf.trade(date(2026, 11, 30), date(2026, 11, 27), _closes(0.5), BARS, "coinbase")
    assert at["skip"] == "below_threshold" and not at["pnl_pct"]
    assert wf.trade(date(2026, 11, 30), date(2026, 11, 27), _closes(0.51), BARS, "c")["pnl_pct"]
    a, _ = wf.anchors(date(2026, 11, 30), date(2026, 11, 27))
    miss = wf.trade(date(2026, 11, 30), date(2026, 11, 27), {a: 100.0}, BARS, "none")
    assert miss["skip"] == "missing_anchor" and miss["btc_move_pct"] is None


def test_gate_transitions():
    assert wf.summary([0.1] * 39 + [0.2])["state"] == "eligible"
    assert wf.summary([0.1, 0.2] * 19)["state"] == "recording"  # 38 trades
    noisy = [1.0, -0.9] * 20  # mean > 0 at 40, lower bound <= 0
    assert wf.summary(noisy)["state"] == "recording"
    assert wf.summary(noisy + [1.0, -0.9] * 10)["state"] == "killed"  # 60, not eligible
    assert wf.summary([-0.1, 0.05] * 20)["state"] == "killed"  # mean <= 0 at 40


def test_build_counts_only_closed_sessions():
    def closes(a, b):
        return {a: 100.0, b: 102.0}, "coinbase"
    now = datetime(2026, 11, 30, 20, tzinfo=UTC)  # 3 PM ET: today's session not closed yet
    out = wf.build(now, start=date(2026, 11, 28), end=date(2026, 11, 30),
                   fetch_closes=closes, fetch_bars=lambda s, e: BARS)
    assert out["spy"]["n"] == 0
    out = wf.build(datetime(2026, 11, 30, 23, tzinfo=UTC), start=date(2026, 11, 28), end=date(2026, 11, 30),
                   fetch_closes=closes, fetch_bars=lambda s, e: BARS)
    assert out["spy"]["n"] == 1 and out["sessions"][0]["source"] == "coinbase"


def test_served_trial_reads_the_snapshot(tmp_path, monkeypatch):
    from tradehub import snapshots
    from tradehub.api.routers import strategies

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    row = strategies._row("weekend-fade", "Weekend fade", "t", 40, "forward trades")
    try:
        strategies._weekend_fade(None, row)
        raise AssertionError("no snapshot must not read")
    except LookupError:
        pass
    snapshots.write_snapshot("weekend_fade", {"state": "recording",
                             "forward": {"spy": {"n": 2, "mean_pct": 0.1}},
                             "in_sample": {"spy": {"n": 90, "mean_pct": 0.134}}})
    strategies._weekend_fade(None, row)
    assert (row["n"], row["status"], row["score"]) == (2, "recording", 0.1)
    assert "90 SPY trades" in row["note"]


def test_verdicts_are_terminal():
    killed40 = [-0.1, 0.05] * 20
    assert wf.summary(killed40 + [5.0] * 10)["state"] == "killed"  # later luck never revives it
    killed60 = [1.0, -0.9] * 30
    assert wf.summary(killed60 + [0.5] * 30)["state"] == "killed"
    eligible = [0.1] * 39 + [0.2]
    assert wf.summary(eligible + [-5.0] * 30)["state"] == "eligible"


def test_recorded_sessions_and_verdicts_are_frozen():
    from tradehub.scripts.weekend_fade_run import freeze

    old = {"session": "2026-12-07", "pnl_pct": {}, "skip": "missing_anchor"}
    new_day = {"session": "2026-12-14", "pnl_pct": {"SPY": 0.3}, "skip": None}
    backfilled = {"session": "2026-12-07", "pnl_pct": {"SPY": -1.0}, "skip": None}
    prev = {"state": "recording", "forward": {"sessions": [old]}}
    out = freeze({"sessions": [backfilled, new_day]}, prev)
    assert out["spy"]["n"] == 1 and out["sessions"][0]["skip"] == "missing_anchor"
    killed = freeze({"sessions": [new_day]}, {"state": "killed", "forward": {"sessions": []}})
    assert killed["spy"]["state"] == "killed"


def test_served_trial_runs_without_supabase(tmp_path, monkeypatch):
    from tradehub import snapshots
    from tradehub.api.routers import strategies

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    snapshots.write_snapshot("weekend_fade", {"state": "recording",
                             "forward": {"spy": {"n": 1, "mean_pct": 0.2}},
                             "in_sample": {"spy": {"n": 89, "mean_pct": 0.1377}}})
    rows = {t["id"]: t for t in strategies.strategies_trials(None)["trials"]}
    assert rows["weekend-fade"]["status"] == "recording" and rows["oil-hourly-v7"]["status"] == "no_read"
