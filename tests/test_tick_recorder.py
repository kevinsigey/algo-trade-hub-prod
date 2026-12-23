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
    old = tmp_path / "hl" / "2026-09-01T00.jsonl.gz"
    old.parent.mkdir(parents=True)
    old.write_bytes(gzip.compress(b"{}\n"))
    sink = tr.Sink(str(tmp_path), "hl", run_tag="150000")
    sink.write({"recv_ns": NS, "msg": {"a": 1}})
    sink.write({"recv_ns": NS + 3600 * 10**9, "msg": {"a": 2}})
    sink.close()
    names = sorted(os.listdir(tmp_path / "hl"))
    assert names == ["2026-11-30T15.150000.jsonl.gz", "2026-11-30T16.150000.jsonl.gz"]  # the Sep 1 file is past KEEP_DAYS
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
    # BTC/ETH take bbo only, every other coin trades + bbo + l2Book.
    assert len(tr.hl_subscriptions()) == 3 * (len(tr.HL_COINS) - 2) + 2


def test_crypto_coins_subscribe_bbo_only():
    subs = tr.hl_subscriptions(("BTC", "ETH", "xyz:CL"))
    assert [(s["subscription"]["coin"], s["subscription"]["type"]) for s in subs] == [
        ("BTC", "bbo"), ("ETH", "bbo"),
        ("xyz:CL", "trades"), ("xyz:CL", "bbo"), ("xyz:CL", "l2Book")]
    assert set(tr.HL_CHANNELS) == {"BTC", "ETH"}


def test_raw_sink_drops_crypto_and_keeps_futures():
    def frame(series):
        return {"type": "orderbook_snapshot",
                "msg": {"market_ticker": f"{series}-26DEC121830-00", "yes_dollars_fp": [],
                        "no_dollars_fp": []}}
    assert tr.raw_keep(frame("KXBTC15M")) is False
    assert tr.raw_keep(frame("KXETH15M")) is False
    assert tr.raw_keep(frame("KXWTI15M")) is True
    assert not (set(tr.RAW_SERIES) & {"KXBTC15M", "KXETH15M"})
    assert tr.raw_keep({"type": "subscribed", "msg": {"channel": "orderbook_delta"}}) is True


def test_record_only():
    """The recorder signs the websocket handshake and nothing else."""
    from tradehub.research import side50_live_price as shadow
    src = ""
    for path in (tr.__file__, shadow.__file__):   # the stage 2 shadow runs inside the recorder
        with open(path) as fh:
            src += fh.read()
    for word in ("create_order", "_post(", "_write(", "cancel_order", "/portfolio/orders"):
        assert word not in src


def test_read_lines_survives_a_killed_run(tmp_path):
    sink = tr.Sink(str(tmp_path), "hl", run_tag="150000")
    sink.write({"recv_ns": NS, "msg": {"a": 1}})
    sink.write({"recv_ns": NS, "msg": {"a": 2}})
    sink._fh.flush()  # flushed, then the process dies: no gzip trailer
    assert [r["msg"]["a"] for r in tr.read_lines(sink.path_for(NS))] == [1, 2]


def test_raw_kalshi_keeps_one_day_the_rest_four_and_shadows_forever(tmp_path):
    now = datetime(2026, 11, 30, 15, tzinfo=UTC)
    for feed, day in (("kalshi", "2026-11-28"), ("kalshi", "2026-11-30"),
                      ("kalshi_top", "2026-11-27"), ("kalshi_top", "2026-11-25"),
                      ("trend", "2026-09-01")):
        (tmp_path / feed).mkdir(exist_ok=True)
        (tmp_path / feed / f"{day}T00.1.jsonl.gz").write_bytes(b"")
    assert tr.prune(str(tmp_path), now) == 2
    assert os.listdir(tmp_path / "kalshi") == ["2026-11-30T00.1.jsonl.gz"]
    assert os.listdir(tmp_path / "kalshi_top") == ["2026-11-27T00.1.jsonl.gz"]
    assert os.listdir(tmp_path / "trend") == ["2026-09-01T00.1.jsonl.gz"]


def test_top_book_tracks_best_quotes_and_ignores_float_dust():
    book = tr.TopBook()
    snap = {"type": "orderbook_snapshot", "msg": {"market_ticker": "W", "yes_dollars_fp": [["0.40", "10"], ["0.45", "5"]],
                                                  "no_dollars_fp": [["0.50", "7"]]}}
    assert book.apply(snap) == {"tk": "W", "bid": 0.45, "ask": 0.5, "bid_sz": 5.0, "ask_sz": 7.0}

    def delta(side, price, qty):
        return {"type": "orderbook_delta", "msg": {"market_ticker": "W", "side": side,
                                                   "price_dollars": price, "delta_fp": qty}}
    assert book.apply(delta("yes", "0.30", "4")) is None  # below the top: nothing to record
    # 5 - 4.9 - 0.1 leaves float dust, not a quote: the bid falls back to 0.40
    book.apply(delta("yes", "0.45", "-4.9"))
    assert book.apply(delta("yes", "0.45", "-0.1"))["bid"] == 0.40
    assert book.apply(delta("no", "0.52", "3"))["ask"] == 0.48
    assert book.apply(delta("yes", "0.99", "1")) is not None
    assert book.apply({"type": "ticker", "msg": {"market_ticker": "W"}}) is None
    trade = {"type": "trade", "msg": {"market_ticker": "W", "yes_price_dollars": "0.47", "count_fp": "2.5",
                                      "taker_side": "no"}}
    assert book.apply(trade) == {"trade": {"tk": "W", "yes": 0.47, "n": 2.5, "taker": "no"}}


def test_a_failing_shadow_is_logged_not_raised(tmp_path):
    sh = tr.Shadow(str(tmp_path))
    sh.call(lambda: 1 / 0)
    sh.call(lambda: 1 / 0)                       # rate-limited: one line a minute
    sh.sink.close()
    events = [r.get("event") for p in (tmp_path / "side50").iterdir() for r in tr.read_lines(str(p))]
    assert events.count("shadow_error") == 1 and "warmed" in events


def test_each_rule_publishes_its_own_decision_file(tmp_path):
    side50, trend = tr.Shadow(str(tmp_path)), tr.Shadow(str(tmp_path), "trend")
    assert side50.live_path.endswith("side50_live.json") and trend.live_path.endswith("trend_live.json")
    assert trend.live.study.kind == "trend" and side50.live.study.kind == "side50"
    trend.live.study.decided["KXWTI15M-26DEC311000-00"] = {
        "series": "KXWTI15M", "side": "yes", "p": 0.7, "cost": 0.5, "decided_ns": 1}
    trend.publish()
    import json
    assert [d["ticker"] for d in json.load(open(trend.live_path))["decisions"]] == ["KXWTI15M-26DEC311000-00"]
    assert not (tmp_path / "side50_live.json").exists()               # side50 published nothing new


def test_the_recorder_covers_every_fifteen_minute_series():
    from tradehub.engines.fifteen_min import SERIES_COINS
    assert set(SERIES_COINS) <= set(tr.KALSHI_SERIES)                 # oil, gas, metals and crypto (+ book-only coins)
    assert set(tr.HL_COINS) == set(SERIES_COINS.values())


def test_a_gold_trend_decision_is_published_like_a_wti_one(tmp_path):
    trend = tr.Shadow(str(tmp_path), "trend")
    trend.live.study.decided["KXGOLD15M-26DEC311000-00"] = {
        "series": "KXGOLD15M", "side": "yes", "p": 0.7, "cost": 0.5, "decided_ns": 1}
    trend.publish()
    import json
    rows = json.loads((tmp_path / "trend_live.json").read_text())["decisions"]
    assert [(d["ticker"], d["series"]) for d in rows] == [("KXGOLD15M-26DEC311000-00", "KXGOLD15M")]
    assert not (tmp_path / "side50_live.json").exists()


def test_rti_row_reads_both_index_channels_and_skips_the_rest():
    fast = {"type": "cfbenchmarks_value_5hz", "sid": 1, "msg": {"index_id": "BRTI", "value_usd": "47799.32",
            "data": "{\"type\":\"value\",\"time\":1797201220200,\"id\":\"BRTI\",\"value\":\"47799.32\"}"}}
    slow = {"type": "cfbenchmarks_value", "sid": 2, "msg": {"index_id": "HYPEUSD_RTI",
            "data": "{\"type\":\"value\",\"time\":1797201221000,\"id\":\"HYPEUSD_RTI\",\"value\":\"61.6983\"}"}}
    assert tr.rti_row(fast) == {"id": "BRTI", "v": 47799.32, "src_ms": 1797201220200}
    assert tr.rti_row(slow) == {"id": "HYPEUSD_RTI", "v": 61.6983, "src_ms": 1797201221000}
    assert tr.rti_row({"type": "subscribed", "msg": {}}) is None


def test_shadows_see_only_series_they_price():
    assert "KXWTI15M" in tr.SHADOW_SERIES and "KXBTC15M" in tr.SHADOW_SERIES
    assert "KXSOL15M" in tr.KALSHI_SERIES and "KXSOL15M" not in tr.SHADOW_SERIES
    assert "KXSOL15M" not in tr.RAW_SERIES


def test_shadow_filter_takes_trades_and_tops_without_raising():
    from tradehub.scripts.tick_recorder import TopBook, shadow_wants
    trade = TopBook().apply({"type": "trade", "msg": {"market_ticker": "KXWTI15M-26DEC140930-30",
                             "yes_price_dollars": "0.31", "count_fp": "5", "taker_side": "yes"}})
    assert shadow_wants(trade)
    assert shadow_wants({"tk": "KXBRENT15M-26DEC140930-30", "bid": 0.3, "ask": 0.32})
    assert not shadow_wants({"tk": "KXNOPE15M-26DEC140930-30", "bid": 0.5, "ask": 0.51})
    assert not shadow_wants({"trade": {"tk": "KXNOPE15M-26DEC140930-30"}})


def test_incremental_top_matches_a_full_rescan():
    import random
    rng = random.Random(7)
    book = tr.TopBook()
    book.apply({"type": "orderbook_snapshot", "msg": {"market_ticker": "W",
                "yes_dollars_fp": [["0.40", "10"]], "no_dollars_fp": [["0.50", "7"]]}})
    for _ in range(5000):
        side = rng.choice(("yes", "no"))
        price = f"{rng.randint(1, 99) / 100:.2f}"
        have = book.books["W"][side].get(round(float(price), 4), 0.0)
        qty = rng.choice((rng.randint(1, 50), -have, -have / 2))
        book.apply({"type": "orderbook_delta", "msg": {"market_ticker": "W", "side": side,
                    "price_dollars": price, "delta_fp": str(qty)}})
        for s in ("yes", "no"):
            assert book.best["W"][s] == tr.TopBook._best(book.books["W"][s])


def test_raw_frames_are_written_as_received(tmp_path):
    sink = tr.Sink(str(tmp_path), "kalshi")
    raw = '{"type":"orderbook_delta","sending_ts_ms":5,"msg":{"market_ticker":"W"}}\n'   # Kalshi's trailing newline
    sink.write_raw(123, raw)
    sink.close()
    (path,) = (tmp_path / "kalshi").iterdir()
    assert list(tr.read_lines(str(path))) == [{"recv_ns": 123, "msg": json.loads(raw)}]


def test_lag_meter_writes_the_worst_lag_each_second_and_unknown_on_close(tmp_path):
    path = str(tmp_path / tr.LAG_FILE)
    meter = tr.LagMeter(path)
    t = 1_000_000 * 10**9
    meter.see(t, {"sending_ts_ms": t / 1e6 - 30})
    assert json.loads(open(path).read())["lag_ms"] == 30.0
    meter.see(t + 10**8, {"sending_ts_ms": (t + 10**8) / 1e6 - 900})   # same second: held
    meter.see(t + 2 * 10**8, {"type": "ok"})                            # no send time: not counted
    meter.see(t + 10**9, {"sending_ts_ms": (t + 10**9) / 1e6 - 10})
    assert json.loads(open(path).read())["lag_ms"] == 900.0             # the second's worst
    meter.close()
    assert json.loads(open(path).read())["lag_ms"] is None


def test_lag_meter_publishes_a_crossing_of_the_bar_at_once(tmp_path):
    path = str(tmp_path / tr.LAG_FILE)
    meter = tr.LagMeter(path)
    t = 1_000_000 * 10**9
    meter.see(t, {"sending_ts_ms": t / 1e6 - 20})
    meter.see(t + 10**8, {"sending_ts_ms": (t + 10**8) / 1e6 - 1500})   # mid-second, over the bar
    assert json.loads(open(path).read())["lag_ms"] == 1500.0


def test_read_lines_joins_records_split_by_a_frame_newline(tmp_path):
    path = tmp_path / "x.jsonl.gz"
    with gzip.open(path, "wb") as fh:
        fh.write(b'{"recv_ns":1,"msg":{"a":1}\n}\n{"recv_ns":2,"msg":{"a":2}}\n{"recv_ns":3,"msg":{"a":3}\n}\n')
    assert [r["recv_ns"] for r in tr.read_lines(str(path))] == [1, 2, 3]
