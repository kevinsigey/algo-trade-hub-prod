from datetime import UTC, datetime, timedelta

import pytest

from tradehub import whale_fade as wf

BASE = "https://kalshi.test"
ANCHOR = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)
TICKER = "KXNFLSPREAD-26DEC14PITJAC-PIT7"


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def trade(ts, side="yes", yes=0.25, count=5000.0, tid="t"):
    return {"created_time": iso(ts), "taker_side": side, "yes_price_dollars": f"{yes:.4f}",
            "no_price_dollars": f"{1 - yes:.4f}", "count_fp": f"{count:.2f}", "trade_id": tid}


class FakeKalshi:
    def __init__(self):
        self.markets = {s: [] for s in wf.SERIES}
        self.trades = {}
        self.books = {}
        self.results = {}
        self.calls = []

    def __call__(self, url, params=None):
        self.calls.append((url, dict(params or {})))
        path = url.removeprefix(BASE)
        if path == "/markets":
            return {"markets": self.markets[params["series_ticker"]], "cursor": ""}
        if path == "/markets/trades":
            lo = params.get("min_ts", 0)
            hi = params.get("max_ts", 10**12)
            rows = [t for t in self.trades.get(params["ticker"], [])
                    if lo <= wf.parse_ts(t["created_time"]).timestamp() <= hi]
            return {"trades": sorted(rows, key=lambda t: t["created_time"], reverse=True), "cursor": ""}
        if path.endswith("/orderbook"):
            return self.books[path.split("/")[2]]
        return {"market": {"ticker": path.split("/")[2], "result": self.results.get(path.split("/")[2], "")}}

    def tape_reads(self):
        return [p for u, p in self.calls if u.endswith("/markets/trades")]


class FakeStore(wf.Store):
    def __init__(self):
        self.rows = []

    def open_rows(self):
        return [dict(r) for r in self.rows if r["status"] in ("triggered", "observed", "no_book")]

    def tickers(self):
        return {r["ticker"] for r in self.rows}

    def insert(self, row):
        if any(r["ticker"] == row["ticker"] and r["version"] == row["version"] for r in self.rows):
            return
        self.rows.append({**row, "id": len(self.rows) + 1})

    def update(self, row_id, patch):
        next(r for r in self.rows if r["id"] == row_id).update(patch)


def market(vol, ticker=TICKER):
    return {"ticker": ticker, "event_ticker": "EV", "volume_fp": f"{vol:.2f}",
            "expected_expiration_time": iso(ANCHOR), "close_time": iso(ANCHOR + timedelta(days=2))}


def run(k, store, state, now):
    return wf.run_pass(now, k, store, state, base=BASE, clock=lambda: 0.0, budget=1e9)


def test_trigger_is_the_first_qualifying_yes_print_in_the_window():
    t0 = ANCHOR - timedelta(hours=20)
    tape = wf.parse_tape([
        trade(ANCHOR - timedelta(hours=49), tid="early"),           # before the window
        trade(t0, side="no", tid="no-side"),                        # taker bought NO
        trade(t0 + timedelta(minutes=1), yes=0.31, tid="too-pricey"),
        trade(t0 + timedelta(minutes=2), count=3000, tid="too-small"),  # $750
        trade(t0 + timedelta(minutes=3), tid="first"),
        trade(t0 + timedelta(minutes=4), tid="second"),
        trade(ANCHOR - timedelta(minutes=5), tid="too-late"),
    ])
    assert wf.detect_trigger(tape, ANCHOR)["id"] == "first"
    assert wf.detect_trigger(tape[-1:], ANCHOR) is None


def test_no_ask_is_one_minus_best_yes_bid_and_fees_ceil_to_cent():
    book = {"orderbook_fp": {"yes_dollars": [["0.20", "50"], ["0.27", "12.5"]], "no_dollars": [["0.70", "9"]]}}
    assert wf.no_ask_of(book) == (0.73, 12.5)
    assert wf.no_ask_of({"orderbook_fp": {"yes_dollars": [], "no_dollars": [["0.7", "1"]]}}) is None
    assert wf.taker_fee(1, 0.73) == 0.02          # 0.07*.73*.27 = 0.0138 -> 0.02
    fill = wf.fill_at(0.73, 12.5)
    assert fill["cap_contracts"] == 12 and fill["cost_one"] == 0.75
    assert wf.fill_at(0.73, 500)["cap_contracts"] == 136   # $100 cap binds
    assert wf.pnl("no", 0.73, 1) == round(1 - 0.73 - 0.02, 4)
    assert wf.pnl("yes", 0.73, 1) == -0.75


def test_full_lifecycle_trigger_then_book_then_settle():
    k, store, state = FakeKalshi(), FakeStore(), {}
    trig_ts = ANCHOR - timedelta(hours=3)
    k.trades[TICKER] = [trade(trig_ts, tid="whale"), trade(trig_ts + timedelta(minutes=12), yes=0.24, count=10)]
    k.markets["KXNFLSPREAD"] = [market(5000)]
    k.books[TICKER] = {"orderbook_fp": {"yes_dollars": [["0.26", "40"]], "no_dollars": []}}

    s = run(k, store, state, trig_ts + timedelta(minutes=1))
    assert s["triggers"] == 1 and store.rows[0]["status"] == "triggered"
    assert store.rows[0]["trigger_notional"] == 1250.0 and store.rows[0]["detect_lag_s"] == 60.0

    run(k, store, state, trig_ts + timedelta(minutes=5))            # before fade time: no book read
    assert store.rows[0]["status"] == "triggered"

    run(k, store, state, trig_ts + timedelta(minutes=11))
    row = store.rows[0]
    assert row["status"] == "observed" and row["no_ask"] == 0.74 and row["ask_depth"] == 40.0
    assert row["read_lag_s"] == 60.0 and row["read_late"] is False and row["cap_contracts"] == 40

    run(k, store, state, ANCHOR + timedelta(hours=1))                 # too soon to settle
    assert store.rows[0]["status"] == "observed"
    k.results[TICKER] = "no"
    s = run(k, store, state, ANCHOR + timedelta(hours=5))
    row = store.rows[0]
    assert s["settled"] == 1 and row["status"] == "settled" and row["outcome"] == "no"
    assert row["pnl_one"] == wf.pnl("no", 0.74, 1) and row["pnl_cap"] == wf.pnl("no", 0.74, 40)
    assert row["tape_no_price"] == 0.76 and row["pnl_tape_one"] == wf.pnl("no", 0.76, 1)


def test_tape_is_read_only_on_a_big_volume_jump_and_never_twice_per_market():
    k, store, state = FakeKalshi(), FakeStore(), {}
    now = ANCHOR - timedelta(hours=10)
    k.markets["KXNFLTOTAL"] = [market(100, "TOT")]
    run(k, store, state, now)
    assert k.tape_reads() == []                                       # 100 contracts: no print can qualify
    k.markets["KXNFLTOTAL"] = [market(3000, "TOT")]
    run(k, store, state, now + timedelta(minutes=1))
    assert k.tape_reads() == []                                       # +2,900 < 3,334
    k.trades["TOT"] = [trade(now + timedelta(minutes=1, seconds=30), count=4000)]
    k.markets["KXNFLTOTAL"] = [market(7000, "TOT")]
    run(k, store, state, now + timedelta(minutes=2))
    reads = k.tape_reads()
    assert len(reads) == 1 and reads[0]["min_ts"] == int((now + timedelta(minutes=-1)).timestamp())
    assert len(store.rows) == 1
    k.markets["KXNFLTOTAL"] = [market(20000, "TOT")]                  # already triggered: never re-read
    run(k, store, state, now + timedelta(minutes=3))
    assert len(k.tape_reads()) == 1 and len(store.rows) == 1


def test_first_sight_reads_the_whole_window_so_an_earlier_whale_wins():
    k, store, state = FakeKalshi(), FakeStore(), {}
    now = ANCHOR - timedelta(hours=2)
    k.trades[TICKER] = [trade(ANCHOR - timedelta(hours=30), tid="old"), trade(now - timedelta(minutes=1), tid="new")]
    k.markets["KXNFLGAME"] = [market(50000)]
    run(k, store, state, now)
    assert k.tape_reads()[0]["min_ts"] == int((ANCHOR - wf.WINDOW_BEFORE).timestamp())
    assert store.rows[0]["trigger_trade_id"] == "old"


def test_game_started_before_the_book_read_is_missed_and_no_bids_is_no_book():
    k, store, state = FakeKalshi(), FakeStore(), {}
    trig = ANCHOR - timedelta(minutes=15)
    k.trades[TICKER] = [trade(trig)]
    k.markets["KXNFLGAME"] = [market(9000)]
    run(k, store, state, trig + timedelta(minutes=1))
    run(k, store, state, ANCHOR + timedelta(minutes=1))               # job was down past kickoff
    assert store.rows[0]["status"] == "missed"

    k2, store2 = FakeKalshi(), FakeStore()
    k2.trades[TICKER] = [trade(ANCHOR - timedelta(hours=5))]
    k2.markets["KXNFLGAME"] = [market(9000)]
    k2.books[TICKER] = {"orderbook_fp": {"yes_dollars": [], "no_dollars": []}}
    run(k2, store2, {}, ANCHOR - timedelta(hours=5) + timedelta(minutes=1))
    run(k2, store2, {}, ANCHOR - timedelta(hours=4))
    assert store2.rows[0]["status"] == "no_book"


def test_window_closed_volume_and_unready_markets_skip_the_tape():
    k, store = FakeKalshi(), FakeStore()
    k.markets["KXNFLGAME"] = [market(50000, "FAR")]
    far = dict(k.markets["KXNFLGAME"][0], expected_expiration_time=iso(ANCHOR + timedelta(days=5)))
    late = market(80000, "LATE")
    k.markets["KXNFLGAME"] = [far, late]
    state = {"vols": {"LATE": 1000.0}, "read_at": {"LATE": iso(ANCHOR - timedelta(minutes=5))}}
    run(k, store, state, ANCHOR - timedelta(minutes=4))
    assert k.tape_reads() == []
    assert state["vols"] == {"LATE": 80000.0, "FAR": 50000.0}


@pytest.mark.parametrize("anchor_field", ["expected_expiration_time", "occurrence_datetime"])
def test_anchor_never_uses_the_placeholder_close_time(anchor_field):
    m = {anchor_field: iso(ANCHOR), "close_time": iso(ANCHOR + timedelta(days=2))}
    assert wf.anchor_of(m) == ANCHOR
    assert wf.anchor_of({"close_time": iso(ANCHOR)}) is None


def test_failed_tape_reads_retry_from_the_last_good_read_so_the_first_print_wins():
    k, store, state = FakeKalshi(), FakeStore(), {}
    now = ANCHOR - timedelta(hours=10)
    k.markets["KXNFLGAME"] = [market(1000)]
    run(k, store, state, now)                                         # covered up to `now`
    whale = now + timedelta(seconds=30)
    k.trades[TICKER] = [trade(whale, tid="first"), trade(now + timedelta(minutes=4), tid="later")]
    k.markets["KXNFLGAME"] = [market(20000)]
    real = k.__call__

    def flaky(url, params=None):
        if url.endswith("/markets/trades"):
            raise RuntimeError("429")
        return real(url, params)

    for minute in (1, 2, 3):                                          # three failed reads
        s = wf.run_pass(now + timedelta(minutes=minute), flaky, store, state, base=BASE,
                        clock=lambda: 0.0, budget=1e9)
        assert s["errors"] and not store.rows
    run(k, store, state, now + timedelta(minutes=5))
    assert k.tape_reads()[-1]["min_ts"] == int((now - wf.OVERLAP).timestamp())
    assert store.rows[0]["trigger_trade_id"] == "first"


def test_a_yes_bid_at_one_dollar_is_no_book_not_a_zero_price():
    assert wf.no_ask_of({"orderbook_fp": {"yes_dollars": [["1.00", "5"]]}}) is None
