"""The tick recorder (#647): frame trimming, hourly files, pruning, and that it can never place an order."""
import gzip
import json
import os
from datetime import UTC, datetime

from tradehub.scripts import tick_recorder as tr

NS = int(datetime(2026, 11, 30, 15, 7, tzinfo=UTC).timestamp() * 1e9)


def test_trim_drops_wallets_and_deep_levels():
    trade = {"channel": "trades", "data": [{"coin": "xyz:CL", "side": "A", "px": "83.9", "sz": "30", "time": 1,
                                            "tid": 7, "hash": "0xabc", "users": ["0x1", "0x2"]}]}
    assert tr.trim_hl(trade)["data"] == [{"coin": "xyz:CL", "side": "A", "px": "83.9", "sz": "30", "time": 1, "tid": 7}]
    book = {"channel": "l2Book", "data": {"coin": "xyz:CL", "time": 2,
                                          "levels": [[{"px": str(i)} for i in range(20)]] * 2}}
    assert [len(side) for side in tr.trim_hl(book)["data"]["levels"]] == [5, 5]
    assert tr.trim_hl({"channel": "subscriptionResponse", "data": {}}) is None


def test_sink_writes_one_file_per_hour_and_prunes_old(tmp_path):
    old = tmp_path / "hl" / "2026-11-01T00.jsonl.gz"
    old.parent.mkdir(parents=True)
    old.write_bytes(gzip.compress(b"{}\n"))
    sink = tr.Sink(str(tmp_path), "hl", run_tag="150000")
    sink.write({"recv_ns": NS, "msg": {"a": 1}})
    sink.write({"recv_ns": NS + 3600 * 10**9, "msg": {"a": 2}})
    sink.close()
    names = sorted(os.listdir(tmp_path / "hl"))
    assert names == ["2026-11-30T15.150000.jsonl.gz", "2026-11-30T16.150000.jsonl.gz"]  # the Nov 1 file is past KEEP_DAYS
    with gzip.open(tmp_path / "hl" / names[0]) as fh:
        line = json.loads(fh.read())
    assert line == {"recv_ns": NS, "msg": {"a": 1}}


def test_a_restart_in_the_same_hour_writes_its_own_file(tmp_path):
    for tag in ("150000", "153000"):  # two process lifetimes in one hour
        sink = tr.Sink(str(tmp_path), "rtt", run_tag=tag)
        sink.write({"recv_ns": NS, "msg": {"v": tag}})
        sink.close()
    assert sorted(os.listdir(tmp_path / "rtt")) == ["2026-11-30T15.150000.jsonl.gz", "2026-11-30T15.153000.jsonl.gz"]


def test_subscribe_frames():
    assert tr.kalshi_subscribe(3, ["B", "A"]) == {
        "id": 3, "cmd": "subscribe",
        "params": {"channels": ["orderbook_delta", "ticker", "trade"], "market_tickers": ["A", "B"]}}
    assert len(tr.hl_subscriptions()) == 6


def test_record_only():
    """The recorder signs the websocket handshake and nothing else."""
    with open(tr.__file__) as fh:
        src = fh.read()
    for word in ("create_order", "_post(", "_write(", "cancel_order", "/portfolio/orders"):
        assert word not in src


def test_read_lines_survives_a_killed_run(tmp_path):
    sink = tr.Sink(str(tmp_path), "hl", run_tag="150000")
    sink.write({"recv_ns": NS, "msg": {"a": 1}})
    sink.write({"recv_ns": NS, "msg": {"a": 2}})
    sink._fh.flush()  # flushed, then the process dies: no gzip trailer
    assert [r["msg"]["a"] for r in tr.read_lines(sink.path_for(NS))] == [1, 2]
