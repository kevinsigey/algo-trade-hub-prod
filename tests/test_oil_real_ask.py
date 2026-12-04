"""Oil at the real price: the main rule's decisions at the ask 7 s later."""
import json
from datetime import timedelta

import pytest

from tests.test_oil_stop_loss import NOW, OPEN, TK, decision, ns, q, save, save_now, tape, without
from tradehub import oil_fifteen_rule as rule
from tradehub import oil_real_ask as ora
from tradehub import oil_stop_loss as osl
from tradehub import snapshots

# decision(): YES at a saved 55c, model 70%, frozen 310 s in, so the order goes out at 317 s.


def run(tmp_path, *quotes, ticks=None, **kw):
    save(tmp_path, ticks or tape(*quotes))
    return ora.score(decision(**kw), str(tmp_path), NOW)


def test_buys_at_the_ask_standing_when_the_order_goes_out(tmp_path):
    got = run(tmp_path, q(300, .54, .55), q(316.9, .55, .57), q(317.1, .30, .32), outcome=1)
    assert (got["status"], got["ask"]) == ("bought", .57)
    assert got["pnl"] == got["real_pnl"] == rule.pnl("yes", .57, 1)
    assert got["recorded_pnl"] == rule.pnl("yes", .55, 1)


def test_no_side_pays_one_minus_the_yes_bid_and_needs_its_size(tmp_path):
    no = dict(side="no", cost=.45, model_prob=.40)
    got = run(tmp_path, q(300, .54, .56), **no)
    assert (got["status"], got["ask"], got["pnl"]) == ("bought", .46, rule.pnl("no", .46, 0))
    assert run(tmp_path, q(300, .54, .56, bid_sz=.5), **no)["status"] == "no_quote"
    assert run(tmp_path, q(300, .54, .56, ask_sz=0), **no)["status"] == "bought"


def test_the_lanes_own_checks_decide_what_is_bought(tmp_path):
    gone = run(tmp_path, q(300, .60, .61))                  # under 10c left at the real ask
    assert gone["status"] == "edge_gone" and "pnl" not in gone and gone["real_pnl"] == rule.pnl("yes", .61, 0)
    ran = run(tmp_path, q(300, .57, .59), model_prob=.80)   # edge still there, price 4c up
    assert ran["status"] == "price_ran" and "pnl" not in ran
    assert run(tmp_path, q(300, .57, .58), model_prob=.80)["status"] == "bought"   # exactly 3c up
    assert run(tmp_path, q(300, .40, .42))["status"] == "bought"                   # cheaper is fine
    for bid, ask, size in ((.54, None, 0), (None, .55, 40), (.54, .55, .4), (.97, .985, 40)):
        assert run(tmp_path, q(300, bid, ask, ask_sz=size))["status"] == "no_quote"


def test_a_hole_over_the_order_or_no_tape_is_a_gap(tmp_path):
    ticks = tape(q(300, .54, .55))
    assert run(tmp_path, ticks=without(ticks, 311, 330))["status"] == "gap"
    assert run(tmp_path, ticks=without(ticks, 311, 314))["status"] == "bought"
    assert run(tmp_path, ticks=without(ticks, 301, 314))["status"] == "bought"                   # 15 s is not a hole
    ticks = tape(q(270, .54, .55))                                                               # seen, then a hole
    assert run(tmp_path, ticks=without(ticks, 276, 299))["status"] == "gap"
    assert run(tmp_path, ticks=[t for t in ticks if t["recv_ns"] < ns(316)])["status"] == "gap"  # tape ends
    assert run(tmp_path, q(318, .54, .55))["status"] == "gap"                                    # no quote yet
    assert ora.score(decision(), "/nowhere", NOW)["status"] == "gap"


def test_waits_for_the_outcome_then_gives_up():
    assert ora.score(decision(outcome=None), "/nowhere", NOW) is None
    assert ora.score(decision(outcome=None), "/nowhere", NOW + timedelta(days=5))["status"] == "unsettled"


def _rows(days, pnl, per_day=20):
    return [{"status": "bought", "pnl": pnl + (.01 if i % 2 else -.01), "real_pnl": pnl, "recorded_pnl": pnl + .05,
             "close_time": (OPEN + timedelta(days=d)).isoformat()} for d in range(days) for i in range(per_day)]


def test_verdict_is_on_bought_trades_against_two_cents():
    rows = _rows(6, .30) + [{"status": "edge_gone", "real_pnl": -.5, "recorded_pnl": -.4,
                             "close_time": OPEN.isoformat()}] * 40
    got = ora.summary(rows, [])
    assert (got["state"], got["n"], got["priced"], got["net_cents"]) == ("eligible", 120, 160, 30.0)
    assert got["all_cents"] == 10.0 and got["recorded_cents"] == 16.25
    assert ora.summary(_rows(6, -.30), [])["state"] == "killed"
    big = _rows(200, .01, 50)   # surely above zero, surely under the 2c bar
    assert ora.summary(big, [])["state"] == "killed" and osl.band_state(big, [], None, "pnl", 0.0)["state"] == "eligible"


def test_both_tests_run_and_one_broken_record_leaves_the_other_running(tmp_path, monkeypatch):
    from tradehub.core import supabase_client
    from tradehub.scripts import oil_stop_loss_run as job

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    monkeypatch.setattr(job, "TICK_DIR", str(tmp_path))
    monkeypatch.setattr(supabase_client, "get_client", lambda: None)
    monkeypatch.setattr(job, "fetch_decisions", lambda _supa: [decision()])
    save(tmp_path, tape(q(300, .54, .55)))
    save_now(tmp_path)
    snapshots.snapshot_path("oil_stop_loss").write_text("{")
    with pytest.raises(SystemExit, match="oil_stop_loss"):
        job.main()
    got = json.loads(snapshots.snapshot_path("oil_real_ask").read_text())["payload"]
    assert [t["status"] for t in got["trades"]] == ["bought"] and got["trades"][0]["target"] == f"kalshi:{TK}"


def test_served_trial_row(tmp_path, monkeypatch):
    from tradehub.api.routers import strategies

    monkeypatch.setenv(snapshots.DIR_ENV, str(tmp_path))
    read = lambda: {t["id"]: t for t in strategies.strategies_trials(None)["trials"]}["oil-real-ask"]
    assert read()["status"] == "no_read"
    snapshots.write_snapshot("oil_real_ask", {"summary": ora.summary([], [])})
    assert (read()["n"], read()["status"], read()["score"]) == (0, "recording", None)
    snapshots.write_snapshot("oil_real_ask", {"summary": ora.summary(_rows(6, .30), [])})
    row = read()
    assert (row["n"], row["status"], row["score"]) == (120, "eligible", 30.0)
    assert "all 120 decisions with a quote, bought or not: +35.0¢ at the saved price, +30.0¢ at the real one" in row["note"]
