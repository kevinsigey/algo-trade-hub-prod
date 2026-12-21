"""The host-side background check (scripts/vps/background_check.py): no database, no app."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "background_check", Path(__file__).parents[1] / "scripts/vps/background_check.py")
bc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bc)


def passes(**kw):
    return [json.dumps({"kalshi_live": kw}).encode()] * 6


def test_a_failure_counts_after_the_grace_and_its_recovery_is_history():
    state, t = {}, 1_000_000.0
    bad, good = [("db", "Database connection", False, "HTTP 502")], [("db", "Database connection", True, "HTTP 200")]
    assert not bc.judge(bad, state, t)["checks"][0]["down"]              # a blip or a deploy
    row = bc.judge(bad, state, t + 60 * bc.GRACE_MIN)["checks"][0]
    assert row["down"] and row["since"] == t                             # since the first failure
    out = bc.judge(good, state, t + 3600)
    assert not out["checks"][0]["down"]
    assert out["events"] == [{"key": "db", "label": "Database", "start": t, "end": t + 3600, "detail": "HTTP 502"}]


def test_no_new_evidence_keeps_a_failure_failing():
    state = {}
    bc.judge([("job:scan", "scan job", False, "exit-code")], state, 0.5)
    row = bc.judge([("job:scan", "scan job", None, "")], state, 3600)["checks"][0]
    assert row["down"] and row["job"]


def test_the_502_outage_reads_as_live_trading_down():
    _, _, ok, why = bc.check_live_lane(passes(halted="state_unreadable", errors=["state read: 502"]), 5)
    assert ok is False and "state_unreadable" in why


def test_kevins_pause_and_a_loss_stop_are_not_faults_but_a_halt_and_a_dead_loop_are():
    assert bc.check_live_lane(passes(halted="paused_by_kevin", errors=[]), 5)[2]
    assert bc.check_live_lane(passes(balance=20, block_stop=4.1, errors=[]), 5)[2]
    assert not bc.check_live_lane(passes(halted="stage_floor", errors=[]), 5)[2]
    assert not bc.check_live_lane(passes(balance=20, errors=[]), 600)[2]


def test_logs_judge_only_new_output(tmp_path):
    log, offsets = tmp_path / "news.log", {}
    log.write_text("Traceback (most recent call last)\n")
    assert bc.check_logs(offsets, str(tmp_path)) == []                   # old errors are history
    assert bc.check_logs(offsets, str(tmp_path)) == []                   # quiet
    with log.open("a") as f:
        f.write('{"weather": "failed: journal_settlements"}\n')
    assert bc.check_logs(offsets, str(tmp_path))[0][2] is False
    with log.open("a") as f:
        f.write('{"weather": "written", "errors": []}\n')
    assert bc.check_logs(offsets, str(tmp_path))[0][2] is True


def test_one_broken_check_does_not_hide_the_others():
    assert bc.guarded("jobs", "Scheduled jobs", lambda: 1 / 0)[0][2] is False


def test_memory_reads_available_not_free():
    assert bc.check_memory("MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: 300 kB\n")[2]
    assert not bc.check_memory("MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: 50 kB\n")[2]


def test_a_job_that_failed_in_a_database_outage_says_so_in_plain_words():
    state = {"events": [{"key": "db", "label": "Database", "start": 1000.0, "end": 9000.0, "detail": "HTTP 502"}]}
    row = bc.judge([("job:scan", "scan job", False, "last run: exit-code (exit 1)", 5000.0, 9999.0)], state, 9500.0)["checks"][0]
    assert (row["label"], row["cause"], row["since"], row["next"]) == (
        "Hourly forecast scan", "the database was down when it ran", 5000.0, 9999.0)
    assert bc.describe("job:orderbooks", "x", "last run: exit-code (exit 137)", 1.0, [])["cause"] == "ran out of memory"
    assert bc.describe("live-lane", "x", "every pass fails: state_unreadable", 1.0, [])["cause"] == "couldn't reach the database"
    assert bc.describe("disk", "x", "96% full", 1.0, [])["cause"] == "96% full"
    assert bc.epoch("Mon 2026-12-21 19:05:41 UTC") == 1797879941.0 and bc.epoch("n/a") is None
