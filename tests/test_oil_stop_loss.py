"""#647: the oil stop-loss paper shadow."""
import gzip
import json
from datetime import UTC, datetime, timedelta

import pytest

from tradehub import oil_fifteen_rule as rule
from tradehub import oil_stop_loss as osl
from tradehub import snapshots

OPEN = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
NOW = OPEN + timedelta(hours=10)
TK = "KXWTI15M-26DEC071015-15"


def ns(seconds: float) -> int:
    """Seconds into the window."""
    return int((OPEN.timestamp() + seconds) * 1e9)


def q(s, bid, ask, bid_sz=50.0, ask_sz=40.0, tk=TK):
    return {"recv_ns": ns(s), "tk": tk, "bid": bid, "ask": ask, "bid_sz": bid_sz, "ask_sz": ask_sz}


def tape(*quotes):
    """The quotes over a trade print every 5 s, so nothing reads as a gap."""
    beat = [{"recv_ns": ns(s), "trade": {"tk": "other"}} for s in range(250, 900, 5)]
    return sorted([*beat, *quotes], key=lambda r: r["recv_ns"])


def run(ticks, side="yes"):
    return osl.replay(ticks, TK, side, ns(310), ns(900))


def decision(**kw):
    return {"series": "KXWTI15M", "target": f"kalshi:{TK}", "side": "yes", "cost": 0.55, "outcome": 0, "model_prob": 0.70,
            "window_open": OPEN.isoformat(), "frozen_at": (OPEN + timedelta(seconds=310)).isoformat(),
            "close_time": (OPEN + timedelta(seconds=900)).isoformat(), **kw}


def save(root, ticks, name="2026-12-07T15.120000"):
    folder = root / "kalshi_top"
    folder.mkdir(exist_ok=True)
    with gzip.open(folder / f"{name}.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(t) + "\n" for t in ticks)


def save_now(root):
    """The recorder is running: a tick from this hour."""
    now = datetime.now(UTC)
    save(root, [{"recv_ns": int(now.timestamp() * 1e9)}], now.strftime("%Y-%m-%dT%H") + ".000000")


def test_touch_sells_at_the_bid_one_second_later():
    got = run(tape(q(300, .54, .55), q(400, .35, .37), q(400.6, .33, .36, bid_sz=7), q(401.2, .20, .25)))
    assert got == {"status": "stopped", "fill": .33, "fill_size": 7, "touch_ns": ns(400)}


def test_no_side_bid_is_one_minus_the_yes_ask():
    ticks = tape(q(300, .44, .45), q(400, .63, .65, ask_sz=9), q(402, .80, .82))
    assert run(ticks, "no") == {"status": "stopped", "fill": .35, "fill_size": 9, "touch_ns": ns(400)}
    assert run(ticks, "yes") == {"status": "held"}


def test_holds_without_a_sellable_touch():
    assert run(tape(q(300, .54, .55), q(400, .36, .38)))["status"] == "held"
    # Touched before entry but back above it; touched with no second left to sell; touched, no buyer.
    assert run(tape(q(290, .30, .32), q(305, .54, .55)))["status"] == "held"
    assert run(tape(q(300, .54, .55), q(899.2, .10, .12)))["status"] == "held"
    assert run(tape(q(300, .54, .55), q(400, .34, .36), q(400.5, None, .02, bid_sz=0)))["status"] == "no_bid"


def test_already_at_the_stop_is_not_scored():
    assert run(tape(q(300, .35, .40)))["status"] == "no_stop"
    row = osl.score(decision(cost=0.35), "/nowhere", NOW)  # decided on the cost alone, no tape needed
    assert row["status"] == "no_stop" and "diff" not in row


def without(ticks, a, b):
    return [t for t in ticks if not ns(a) < t["recv_ns"] < ns(b)]


def test_a_gap_is_unmeasurable_only_when_it_hides_the_touch_or_fill():
    ticks = tape(q(300, .54, .55), q(400, .34, .36), q(700, .10, .12))
    assert run(without(ticks, 350, 380))["status"] == "gap"      # before the touch
    assert run(without(ticks, 400, 420))["status"] == "gap"      # over the fill
    assert run(without(ticks, 300, 320))["status"] == "gap"      # over the entry
    assert run(without(ticks, 500, 600))["status"] == "stopped"  # after the sale
    held = tape(q(300, .54, .55))
    assert run(without(held, 800, 901))["status"] == "gap"       # the tape ends early
    assert run(tape(q(320, .54, .55)))["status"] == "gap"        # no quote by entry
    assert run([])["status"] == "gap"


def test_pnl_charges_the_exit_fee_and_the_entry_cancels(tmp_path):
    save(tmp_path, tape(q(300, .54, .55), q(400, .34, .36)))
    lost = osl.score(decision(), str(tmp_path), NOW)
    assert lost["hold_pnl"] == rule.pnl("yes", .55, 0)
    assert lost["diff"] == pytest.approx(.34 - .07 * .34 * .66, abs=2e-4)
    won = osl.score(decision(outcome=1), str(tmp_path), NOW)
    assert won["diff"] == pytest.approx(lost["diff"] - 1, abs=2e-4)


def test_hour_files_are_read_in_time_order(tmp_path):
    ticks = tape(q(300, .54, .55), q(400, .34, .36))
    # Yesterday's 23:55 run, then a 15:08 restart: name order is the wrong way round.
    save(tmp_path, [t for t in ticks if t["recv_ns"] < ns(500)], "2026-12-07T15.235503")
    save(tmp_path, [t for t in ticks if t["recv_ns"] >= ns(500)], "2026-12-07T15.150820")
    assert osl.score(decision(), str(tmp_path), NOW)["status"] == "stopped"


def test_rerun_never_duplicates_or_changes_a_scored_trade(tmp_path):
    save(tmp_path, tape(q(300, .54, .55), q(400, .34, .36)))
    late = decision(target="kalshi:LATE", outcome=None)
    early = decision(target="kalshi:EARLY", window_open="2026-12-04T23:45:00+00:00")
    one = osl.update(None, [decision(), late, early], str(tmp_path), NOW)
    assert [r["status"] for r in one["trades"]] == ["stopped"] and one["summary"]["waiting"] == 1
    # Same again with the tape gone and the decision rewritten: the stored row stands.
    two = osl.update(json.loads(json.dumps(one)), [decision(outcome=1, cost=.9), late], "/nowhere", NOW)
    assert two == one
    stale = osl.update(one, [late], "/nowhere", NOW + timedelta(days=5))
    assert stale["summary"]["by_status"] == {"stopped": 1, "unsettled": 1} and stale["summary"]["n"] == 1


def _rows(days, diff, per_day=20):
    return [{"status": "stopped", "diff": diff + (.01 if i % 2 else -.01), "hold_pnl": -.5, "stop_pnl": -.3,
             "close_time": (OPEN + timedelta(days=d)).isoformat()} for d in range(days) for i in range(per_day)]


def test_verdict_is_against_zero_on_whole_days_and_terminal():
    assert osl.summary(_rows(5, .30), [])["state"] == "recording"  # the fifth day is still open
    won = osl.summary(_rows(6, .30), [])
    assert (won["state"], won["verdict_trades"]) == ("eligible", 100)
    assert osl.summary(_rows(6, -.30), [])["state"] == "killed"
    assert osl.summary(_rows(40, .0), [])["state"] == "recording"
    # An earlier trade still waiting holds the read back; a reached verdict stands.
    assert osl.summary(_rows(6, .30), [{"close_time": OPEN.isoformat()}])["state"] == "recording"
    assert osl.summary(_rows(40, -.30), [], won)["state"] == "eligible"


def test_job_writes_once_and_refuses_a_missing_tape_or_broken_record(tmp_path, monkeypatch):
    from tradehub.core import supabase_client
    from tradehub.scripts import oil_stop_loss_run as job

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    monkeypatch.setattr(job, "TICK_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_client, "get_client", lambda: None)
    monkeypatch.setattr(job, "fetch_decisions", lambda _supa: [decision()])
    with pytest.raises(SystemExit):
        job.main()
    path = snapshots.snapshot_path(job.NAME)
    save(tmp_path, tape(q(300, .54, .55), q(400, .34, .36)))
    with pytest.raises(SystemExit, match="last hour"):  # the recorder has stalled
        job.main()
    assert not path.exists()
    save_now(tmp_path)
    job.main()
    first = json.loads(path.read_text())["payload"]
    job.main()
    assert json.loads(path.read_text())["payload"] == first and first["summary"]["n"] == 1
    path.write_text("{")
    with pytest.raises(SystemExit):
        job.main()
    assert path.read_text() == "{"


def test_only_the_v1_gates_oil_buys_are_read():
    from tradehub.scripts import oil_stop_loss_run as job

    class Supa:
        def table(self, _name):
            return self

        def __getattr__(self, name):
            if name == "execute":
                return lambda: type("R", (), {"data": [decision(), decision(gate_version="v2-blend"),
                                                       decision(gate_version="v1")]})()
            return lambda *a, **k: self

    assert [r.get("gate_version") for r in job.fetch_decisions(Supa())] == [None, "v1"]


def test_served_trial_row(tmp_path, monkeypatch):
    from tradehub.api.routers import strategies

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    read = lambda: {t["id"]: t for t in strategies.strategies_trials(None)["trials"]}["oil-stop-loss"]
    assert read()["status"] == "no_read"
    rows = [*_rows(6, .30), {"status": "gap"}, {"status": "no_stop"}]
    snapshots.write_snapshot("oil_stop_loss", {"summary": osl.summary(rows, [])})
    row = read()
    assert set(row) == {"id", "name", "tests", "n", "needed", "unit", "score", "score_label", "status", "note"}
    assert (row["name"], row["n"], row["status"], row["score"]) == ("Oil stop-loss at 35¢", 120, "eligible", 30.0)
    assert row["note"].startswith("120 stopped, band +") and "1 bought at 35¢ or less, 1 unmeasurable" in row["note"]
