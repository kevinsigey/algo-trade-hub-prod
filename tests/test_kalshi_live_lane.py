"""Kalshi live micro-pilot lane (issue #590): sizing table, ceilings,
window cap, daily stop, floor halt, gates, idempotency, settlement and
the scoreboard. Every Kalshi call is stubbed (FakeLivePortfolio); the
DB is the house fake. No network.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tradehub import kalshi_demo, kalshi_live_lane as lane
from tradehub import oil_fifteen_rule as rule
from tradehub.core.kalshi_live_portfolio import NotLiveHostError
from tradehub.journal import store as journal_store
from tests.workshop_fake import DB

NOW = datetime(2026, 11, 23, 17, 0, tzinfo=timezone.utc)  # Mon 12:00 ET
WTI = "KXWTI15M"
BRENT = "KXBRENT15M"
GAS = "KXNATGAS15M"


class FakeLivePortfolio:
    def __init__(self, balance_cents=1000, refuse=False):
        self.balance_cents = balance_cents
        self.refuse = refuse
        self.placed: list[dict] = []
        self.fills: list[dict] = []
        self.live_ask_cents = 40.0
        self.live_market = True
        self.fill_count = "1.00"
        # Per-call schedules (issue #619 tests): popped in order, then
        # the flat attributes above apply.
        self.fill_counts: list[str] | None = None
        self.ask_cents_list: list[float] | None = None
        self.raise_on_calls: set[int] | None = None  # 1-based create calls

    def assert_live_host(self):
        if self.refuse:
            raise NotLiveHostError("KALSHI_LIVE_ENABLED is not '1'")

    def get_balance(self):
        if self.balance_cents is None:
            return None
        return {"balance": self.balance_cents}

    def get_market_data(self, ticker):
        if not self.live_market:
            return None
        ask = (self.ask_cents_list.pop(0) if self.ask_cents_list
               else self.live_ask_cents)
        return {"market": {
            "yes_ask_dollars": f"{ask / 100:.4f}",
            "yes_bid_dollars": f"{(ask - 2) / 100:.4f}",
            "no_ask_dollars": f"{(102 - ask) / 100:.4f}",
            "no_bid_dollars": f"{(100 - ask) / 100:.4f}",
        }}

    def create_order(self, **kw):
        self.placed.append(kw)
        if self.raise_on_calls and len(self.placed) in self.raise_on_calls:
            raise RuntimeError("response lost after acceptance")
        fill_count = (self.fill_counts.pop(0) if self.fill_counts
                      else self.fill_count)
        return {"order_id": f"ord-{len(self.placed)}",
                "fill_count": fill_count,
                "remaining_count": "0.00"}

    def get_orders(self, status=None, ticker=None):
        return []

    # Resting orders (2026-12-14): what the exchange's order record says now.
    order_status = "resting"
    order_fill = "0.00"
    canceled: list = []

    def get_order(self, order_id):
        return {"order_id": order_id, "status": self.order_status,
                "fill_count": self.order_fill}

    def cancel_order(self, order_id):
        self.canceled = [*self.canceled, order_id]
        return {}

    def get_historical_orders(self, ticker):
        return []

    def get_fills(self, ticker=None):
        return [f for f in self.fills if ticker is None
                or f.get("ticker", ticker) == ticker]

    def get_historical_fills(self, ticker):
        return []


def decision(series=WTI, minutes=0, **over):
    close = NOW + timedelta(minutes=10)
    ticker = f"{series}-26NOV23{1200 + minutes}-00"
    row = {
        "series": series, "target": f"kalshi:{ticker}", "ticker": ticker,
        "side": "yes", "cost": 0.40, "model_prob": 0.55,
        "frozen_at": (NOW - timedelta(minutes=2)).isoformat(),
        "close_time": close.isoformat(),
        "hl_10s_bp": 5.0,   # past the move gate (Dec 22); gate tests override it
    }
    row.update(over)
    return row


@pytest.fixture()
def db():
    return DB()


@pytest.fixture(autouse=True)
def _seams(monkeypatch):
    """Decisions, settlements and the shared prod-fills settle are
    handed in per test through the fake DB."""
    monkeypatch.setattr(lane, "raw_open_decisions",
                        lambda supa, now, **kw: list(supa.db.get("_open", [])))
    monkeypatch.setattr(lane, "fast_open_decisions",
                        lambda supa, now, **kw: list(supa.db.get("_open", [])))
    monkeypatch.setattr(journal_store, "fetch_settlements",
                        lambda supa, targets: dict(supa.db.get("_settled", {})))
    monkeypatch.setattr(kalshi_demo, "_tracked_decisions", lambda supa: {})
    monkeypatch.setattr(kalshi_demo, "_settle_prod_fills",
                        lambda supa, tracked, now, summary: None)
    monkeypatch.setattr(lane, "_utcnow", lambda: NOW)
    monkeypatch.setattr(lane, "feed_lag_reason", lambda now, path=None: None)  # a current feed; lag tests override
    from tradehub import kalshi_prod_book  # no test reaches the network
    monkeypatch.setattr(kalshi_prod_book, "read_market", lambda ticker: None)


def seed_open(db, decisions):
    db.db["_open"] = list(decisions)


def seed_rows(db, rows, table=lane.ORDERS):
    for r in rows:
        db.table(table).insert(r).execute()


def order_row(**over):
    row = {
        "series": WTI, "target": "kalshi:KXWTI15M-26NOV230900-00",
        "lane": lane.LANE, "ticker": "KXWTI15M-26NOV230900-00",
        "side": "yes", "frozen_quote": 0.40,
        "frozen_at": "2026-11-23T14:55:00+00:00",
        "window_close": (NOW - timedelta(hours=2)).isoformat(),
        "contracts_requested": 1, "contracts_filled": 0,
        "status": "filled", "created_at": "2026-11-23T15:00:00+00:00",
    }
    row.update(over)
    return row


def alerts(db):
    return db.db.get(lane.ALERTS_TABLE, [])


# -- pure terms ---------------------------------------------------------------

def test_fee_rounds_up_per_order():
    assert lane.taker_fee_usd(1, 0.40) == 0.02   # 1.68c rounds up to 2c
    assert lane.taker_fee_usd(1, 0.50) == 0.02   # 1.75c -> 2c
    assert lane.taker_fee_usd(0, 0.40) == 0.0
    assert lane.taker_fee_usd(5, 0.40) == 0.09   # 8.4c -> 9c


def test_sizing_table():
    assert lane.size_contracts(10.0, 0.40, False) == 2   # $1 bet: floor(1/0.40)
    assert lane.size_contracts(44.99, 0.40, True) == 2
    assert lane.size_contracts(45.0, 0.40, False) == 2   # gate unpassed: still $1 bets
    assert lane.size_contracts(10.0, 0.33, False) == 3
    assert lane.size_contracts(10.0, 0.05, False) == 3   # capped
    assert lane.size_contracts(10.0, 0.70, False) == 1
    assert lane.size_contracts(45.0, 0.40, True) == 5    # $2 bet: floor(2/0.40)
    assert lane.size_contracts(200.0, 0.40, True) == 5   # flat $2, not a share of balance
    assert lane.size_contracts(45.0, 0.70, True) == 2


def test_block_start_is_six_hour_et_blocks():
    from datetime import datetime, timezone
    assert lane.block_start(datetime(2026, 12, 17, 16, 30, tzinfo=timezone.utc)).hour == 6    # 11:30 ET
    assert lane.block_start(datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)).hour == 12    # 12:00 ET
    assert lane.block_start(datetime(2026, 12, 17, 4, 59, tzinfo=timezone.utc)).hour == 18    # 23:59 ET


def test_daily_spend_limit_steps_5_per_session_between_50_and_150():
    """Kevin, 2026-12-15: +$5 after a profitable session, -$5 after a losing
    one, from the Dec 16 session, never under $50 or over $150."""
    from datetime import date

    def day(d, pnl, lane_=lane.LANE):
        return order_row(status="settled", pnl=pnl, lane=lane_, target=f"kalshi:{d}{pnl}",
                         settled_at=(datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
                                     + timedelta(days=d - 1)).isoformat())
    rows = [day(15, 9.0),                  # before the ramp: ignored
            day(16, 1.0), day(16, 0.5),    # +5 -> 55
            day(17, 2.0),                  # +5 -> 60
            day(18, -1.0),                 # -5 -> 55
            day(19, 3.0, "live-raw-v1"),   # another lane: ignored
            day(20, 4.0)]                  # today: not yet counted
    assert lane.daily_spend_limit(rows, date(2026, 12, 20)) == 55.0
    assert lane.daily_spend_limit([day(16, -1.0)], date(2026, 12, 20)) == 50.0
    many = [day(d, 1.0) for d in range(16, 46)]
    assert lane.daily_spend_limit(many, date(2027, 2, 1)) == 150.0
    assert lane.max_contracts_per_day(55.0) == 220


def test_the_trading_day_starts_at_18_et():
    """Kevin, 2026-12-15: a session runs 18:00 ET to 18:00 ET, named by its end date."""
    from datetime import date
    et = lane.ET
    assert lane.session_of(datetime(2026, 12, 15, 17, 59, tzinfo=et)) == date(2026, 12, 15)
    assert lane.session_of(datetime(2026, 12, 15, 18, 0, tzinfo=et)) == date(2026, 12, 16)
    assert lane.session_start(datetime(2026, 12, 16, 3, 0, tzinfo=et)) == \
        datetime(2026, 12, 15, 18, 0, tzinfo=et)
    assert lane.session_start(datetime(2026, 12, 15, 20, 0, tzinfo=et)) == \
        datetime(2026, 12, 15, 18, 0, tzinfo=et)


def test_ceilings_env_may_lower_never_raise(monkeypatch):
    monkeypatch.setenv("KALSHI_LIVE_MAX_CONTRACTS_PER_ORDER", "50")
    assert lane.max_per_order() == 5
    monkeypatch.setenv("KALSHI_LIVE_MAX_CONTRACTS_PER_ORDER", "2")
    assert lane.max_per_order() == 2
    monkeypatch.setenv("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", "999")
    assert lane.max_notional_per_day_usd() == 50.0


# -- the pass -------------------------------------------------------------------

def test_guard_refusal_places_nothing(db):
    portfolio = FakeLivePortfolio(refuse=True)
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert "refused" in summary
    assert portfolio.placed == []
    assert db.db.get(lane.ORDERS, []) == []


def test_places_a_one_dollar_bet_under_45(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)  # $10
    portfolio.fill_count = "2.00"
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["placed"] == 1 and summary["filled"] == 1
    rows = db.db[lane.ORDERS]
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "filled"
    assert row["contracts_requested"] == 2      # $1 at a 40c ask
    assert row["contracts_filled"] == 2
    # The fake's response carries no fill price, so the lane records the
    # limit as the worst case -- since the 2026-11-25 amendment that
    # limit is the ask + 1c (41c here), not the ask itself.
    assert portfolio.placed[0]["limit_price_cents"] == 41
    assert row["fill_price"] == 0.41
    assert row["attempts"] == 1 and row["filled_attempt"] == 1
    assert row["fee_usd"] == 0.04   # ceil(7% x 2 x 0.41 x 0.59)
    assert row["client_order_id"] == f"kl-{row['ticker']}"
    assert row["latency_s"] == 120.0
    assert any(a["evidence"]["event"] == "fill" for a in alerts(db))


# -- the 2026-11-25 execution amendment (issue #619) --------------------------

def test_limit_price_helper():
    # 2026-12-07: the ceiling is the price where the edge after the fee hits zero.
    # Kalshi's fee as charged (rounded up to the cent): at .53 it is 2c, leaving no edge.
    assert lane.max_price(0.55) == 0.52
    assert lane.limit_price(0.40, 0.55) == 0.41
    assert lane.limit_price(0.52, 0.55) == 0.52  # ask + 1c would cross the zero-edge price
    assert lane.send_edge(0.55, 0.53) <= 1e-9 < lane.send_edge(0.55, 0.52)


def test_limit_never_rounds_above_the_reserve():
    """The limit never sits above what a claim reserves (worst_payable)."""
    row = {"model_prob": 0.55, "side": "yes", "frozen_quote": 0.40}
    assert lane.limit_price(0.60, 0.55) == lane.worst_payable(row) == 0.52
    no_row = {"model_prob": 0.30, "side": "no", "frozen_quote": 0.40}
    assert lane.limit_price(0.90, 0.70) == lane.worst_payable(no_row) == lane.max_price(0.70)


def test_limit_follows_a_moved_ask(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.live_ask_cents = 42.5  # 2.5c over frozen, edge still positive
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed[0]["limit_price_cents"] == 43


def test_recross_fills_on_the_second_send(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00", "1.00"]
    portfolio.ask_cents_list = [40.0, 40.0]
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 2
    assert portfolio.placed[1]["client_order_id"].endswith("-r1")
    assert summary["recrossed"] == 1 and summary["recross_filled"] == 1
    assert summary["filled"] == 1 and summary["unfilled"] == 0
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "filled"
    assert row["attempts"] == 2 and row["filled_attempt"] == 2
    assert row["client_order_id"].endswith("-r1")
    assert row["contracts_filled"] == 1


def test_recross_stops_when_the_edge_is_gone(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00"]
    portfolio.ask_cents_list = [40.0, 54.0]  # fresh edge after the fee < 0
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1
    assert summary["recrossed"] == 0
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "unfilled" and row["attempts"] == 1


def test_recross_follows_a_moved_price(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00", "1.00"]
    portfolio.ask_cents_list = [40.0, 44.0]  # 4c over frozen: no cap since Dec 7
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 2
    assert portfolio.placed[1]["limit_price_cents"] == 45


def test_recross_never_a_third_attempt(db):
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00", "0.00"]
    portfolio.ask_cents_list = [40.0, 40.0]
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 2
    assert summary["recrossed"] == 1 and summary["recross_filled"] == 0
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "unfilled" and row["attempts"] == 2
    assert row.get("filled_attempt") is None


def test_recross_error_keeps_the_claim_pending_under_the_recross_identity(db):
    """CodeRabbit on PR #620: a re-cross whose response is lost after
    acceptance must not be written off as unfilled -- the row stays
    pending under the -r1 identity and reconciliation settles which."""
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00"]
    portfolio.ask_cents_list = [40.0, 40.0]
    portfolio.raise_on_calls = {2}
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 2
    assert summary["placed"] == 1 and summary["unfilled"] == 0
    assert any("recross" in e for e in summary["errors"])
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "pending"
    assert row["attempts"] == 2
    assert row["client_order_id"].endswith("-r1")
    assert "recross:" in (row.get("last_error") or "")


def test_reservations_use_the_worst_payable_not_the_ask(db, monkeypatch):
    """CodeRabbit on PR #620: cost accounting reserves at frozen + cap
    (the worst either send can pay), so a ceiling between the ask cost
    and the cap cost refuses the order instead of letting a fill at
    the limit land over the line."""
    monkeypatch.setenv("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", "0.42")
    portfolio = FakeLivePortfolio(balance_cents=1000)
    seed_open(db, [decision()])  # frozen .40, ask .40, reserve .43
    summary = lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    assert summary["skipped_cap"] == 1
    row = db.db[lane.ORDERS][0]
    assert row["skip_reason"] == "daily_notional_cap"


def test_runner_loop_repeats_passes_inside_the_budget(monkeypatch):
    from tradehub.scripts import kalshi_live_run as runner
    clock = {"t": 0.0}
    sleeps: list[float] = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["t"] += seconds

    monkeypatch.setattr(runner, "load_local_env", lambda: None)
    monkeypatch.setattr(runner, "KalshiLivePortfolio", object)
    monkeypatch.setattr(runner, "get_client", lambda: object())
    passes: list[float] = []
    monkeypatch.setattr(runner, "run_once",
                        lambda supa, portfolio, now: passes.append(clock["t"]) or {})
    reads = {"n": 0}

    def fake_monotonic():
        # A loop that stopped sleeping would never advance the clock:
        # fail instead of hanging.
        reads["n"] += 1
        assert reads["n"] < 1000, "runner loop is not sleeping"
        return clock["t"]

    monkeypatch.setattr(runner.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(runner.time, "sleep", fake_sleep)
    monkeypatch.setattr(runner.sys, "argv",
                        ["kalshi_live_run", "--loop", "0.35", "--interval", "0.1"])
    assert runner.main() == 0
    # Passes at t=0, .1, .2, .3 exactly, with a requested sleep of the
    # full interval between each pair -- a loop that dropped its pacing
    # would spin at t=0 and fail both assertions.
    assert passes == [0.0, 0.1, 0.2, 0.30000000000000004]
    assert sleeps == [0.1, 0.1, 0.1]
    # No --loop: exactly one pass.
    passes.clear()
    monkeypatch.setattr(runner.sys, "argv", ["kalshi_live_run"])
    assert runner.main() == 0
    assert len(passes) == 1


def test_second_pass_on_same_decision_places_nothing(db):
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["candidates"] == 0
    assert len(portfolio.placed) == 1
    assert len(db.db[lane.ORDERS]) == 1


def test_window_cap_counts_open_contracts(db):
    seed_rows(db, [order_row(series=GAS, target="kalshi:KXNATGAS15M-x",
                             ticker="KXNATGAS15M-x", contracts_requested=6,
                             contracts_filled=6,
                             window_close=(NOW + timedelta(minutes=10)).isoformat(),
                             created_at="2026-11-23T16:55:00+00:00")])
    seed_open(db, [decision(WTI, 0)])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    # The window already holds its six contracts: nothing more goes in.
    assert summary["placed"] == 0
    skips = [r for r in db.db[lane.ORDERS] if r["status"] == "skipped_cap"]
    assert len(skips) == 1 and skips[0]["skip_reason"] == "window_cap"


def test_wti_and_brent_closing_together_share_six_contracts(db):
    # Kevin, 2026-12-14: two $1 bets per window across WTI and Brent, six contracts in all.
    # Four already open: WTI takes the last two, Brent is capped.
    seed_rows(db, [order_row(series=GAS, target="kalshi:KXNATGAS15M-x",
                             ticker="KXNATGAS15M-x", contracts_requested=4,
                             contracts_filled=4,
                             window_close=(NOW + timedelta(minutes=10)).isoformat(),
                             created_at="2026-11-23T16:55:00+00:00")])
    seed_open(db, [decision(WTI, 0), decision(BRENT, 1)])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["placed"] == 1 and len(portfolio.placed) == 1
    skips = [r for r in db.db[lane.ORDERS] if r["status"] == "skipped_cap"]
    assert [r["skip_reason"] for r in skips] == ["window_cap"]


def test_an_empty_window_takes_both_wti_and_brent(db):
    seed_open(db, [decision(WTI, 0), decision(BRENT, 1)])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["placed"] == 2 and len(portfolio.placed) == 2


def _state(db):
    return {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}


def test_stage_floor_waits_for_percent_sizing(db):
    # Not unlocked: no stage start, however big the balance.
    lane.run_once(db, FakeLivePortfolio(balance_cents=10000), NOW)
    assert "stage3" not in _state(db)
    # Unlocked but under $45: still no start.
    db.db.setdefault(lane.STATE_TABLE, []).append({"key": "stage3", "value": {"unlocked": True}})
    lane.run_once(db, FakeLivePortfolio(balance_cents=4000), NOW)
    assert "start_usd" not in _state(db)["stage3"]


def test_stage_floor_records_start_then_halts_under_80_percent(db):
    db.db.setdefault(lane.STATE_TABLE, []).append({"key": "stage3", "value": {"unlocked": True}})
    lane.run_once(db, FakeLivePortfolio(balance_cents=5000), NOW)
    assert _state(db)["stage3"]["start_usd"] == 50.0
    # 80% of $50 is $40: $40.50 trades on, $39.99 halts.
    summary = lane.run_once(db, FakeLivePortfolio(balance_cents=4050), NOW)
    assert summary.get("halted") is None
    summary = lane.run_once(db, FakeLivePortfolio(balance_cents=3999), NOW)
    assert summary["halted"] == "stage_floor"
    assert _state(db)["halt"]["reason"] == "stage_floor"
    # Sticky: the next pass stays halted even if the balance recovers.
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio(balance_cents=6000)
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []


def test_reenabling_after_a_stage_floor_halt_starts_a_new_stage(db):
    db.db.setdefault(lane.STATE_TABLE, []).append({"key": "stage3", "value": {"unlocked": True}})
    lane.run_once(db, FakeLivePortfolio(balance_cents=5000), NOW)
    lane.run_once(db, FakeLivePortfolio(balance_cents=3900), NOW)
    assert _state(db)["halt"]["reason"] == "stage_floor"
    lane.set_trading(db, True, NOW + timedelta(minutes=1))
    later = NOW + timedelta(minutes=2)
    summary = lane.run_once(db, FakeLivePortfolio(balance_cents=4600), later)
    assert summary.get("halted") is None
    stage = _state(db)["stage3"]
    assert stage["start_usd"] == 46.0 and "floor_hit_at" not in stage


def test_block_stop_at_exactly_four_dollars(db):
    # NOW is 12:00 ET, so the 12-18 block's orders count.
    seed_rows(db, [
        order_row(status="settled", pnl=-3.20,
                  created_at="2026-11-23T17:00:00+00:00"),
        order_row(status="settled", pnl=-0.80, target="kalshi:KXWTI15M-y",
                  ticker="KXWTI15M-y",
                  created_at="2026-11-23T17:00:00+00:00"),
    ])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["block_stop"] == 4.0 and "daily_stop" not in summary
    assert portfolio.placed == []
    assert any(a["evidence"]["event"] == "block_stop" for a in alerts(db))


def test_earlier_block_losses_do_not_stop_or_downshift_this_block(db):
    # Kevin, 2026-12-17: a bad morning (06-12 ET) needn't stop the afternoon.
    seed_rows(db, [order_row(status="settled", pnl=-4.50, created_at="2026-11-23T15:00:00+00:00")])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert "block_stop" not in summary and "downshift" not in summary
    assert len(portfolio.placed) == 1 and portfolio.placed[0]["count"] == 2   # $1 at 40c


def test_two_dollars_down_bets_one_contract(db):
    seed_rows(db, [order_row(status="settled", pnl=-2.00, created_at="2026-11-23T17:00:00+00:00")])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["downshift"] == 2.0 and "daily_stop" not in summary
    assert len(portfolio.placed) == 1 and portfolio.placed[0]["count"] == 1   # $1 at 40c would be 2
    assert any(a["evidence"]["event"] == "downshift" for a in alerts(db))


def test_daily_stop_nets_wins_against_losses(db):
    # Dec 8: $2.46 of losing trades but winners left the day down 29c.
    seed_rows(db, [
        order_row(status="settled", pnl=-1.50, created_at="2026-11-23T15:00:00+00:00"),
        order_row(status="settled", pnl=-0.96, target="kalshi:KXWTI15M-y", ticker="KXWTI15M-y",
                  created_at="2026-11-23T15:30:00+00:00"),
        order_row(status="settled", pnl=2.17, target="kalshi:KXWTI15M-z", ticker="KXWTI15M-z",
                  created_at="2026-11-23T16:00:00+00:00"),
    ])
    seed_open(db, [decision()])
    summary = lane.run_once(db, FakeLivePortfolio(), NOW)
    assert "daily_stop" not in summary


def test_floor_halt_persists(db):
    portfolio = FakeLivePortfolio(balance_cents=499)  # $4.99
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["halted"] == "floor"
    assert portfolio.placed == []
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["halt"]["reason"] == "floor"
    # A later pass with a healthy balance still refuses: halts are
    # never lifted automatically.
    portfolio.balance_cents = 5000
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["halted"] == "floor"
    assert portfolio.placed == []


class SplitBalancePortfolio(FakeLivePortfolio):
    """Kalshi's per-exchange cash: oil markets sit on exchange 2."""
    def __init__(self, oil_usd):
        super().__init__(balance_cents=1366)
        self.oil_usd = oil_usd

    def get_balance(self):
        return {"balance": 1366, "balance_breakdown": [
            {"balance": f"{13.66 - self.oil_usd:.4f}", "exchange_index": 0},
            {"balance": f"{self.oil_usd:.4f}", "exchange_index": 2}]}

    def get_market_data(self, ticker):
        got = super().get_market_data(ticker)
        got["market"]["exchange_index"] = 2
        return got


def test_oil_exchange_cash_not_account_total_gates_orders(db):
    portfolio = SplitBalancePortfolio(oil_usd=0.02)  # Dec 8, 2026
    seed_open(db, [decision(), decision(series=BRENT)])
    summary = lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    assert summary.get("halted") is None  # a skip, not the sticky halt
    rows = db.db[lane.ORDERS]
    assert {r["skip_reason"] for r in rows} == {"exchange_balance_low"}
    assert all(r["balance_at_sizing"] == 0.02 for r in rows)
    alerts = [a for a in db.db.get(lane.ALERTS_TABLE, [])
              if a["evidence"]["event"] == "exchange_balance_low"]
    assert len(alerts) == 1  # once per session, not per window
    # Funded oil exchange: the order goes and records that exchange's cash.
    db2 = DB()
    portfolio = SplitBalancePortfolio(oil_usd=10.0)
    seed_open(db2, [decision()])
    assert lane.run_once(db2, portfolio, NOW)["placed"] == 1
    assert db2.db[lane.ORDERS][0]["balance_at_sizing"] == 10.0


def test_moved_price_still_buys_while_the_edge_is_positive(db):
    portfolio = FakeLivePortfolio()
    portfolio.live_ask_cents = 51.0  # frozen 40c, live 51c: edge .55-.51-2c > 0
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["placed"] == 1
    assert portfolio.placed[0]["limit_price_cents"] == 52


def test_edge_below_bar_at_live_ask_skip(db):
    portfolio = FakeLivePortfolio()
    portfolio.live_ask_cents = 54.0  # 0.55 - 0.54 - fee < 0
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["skip_reason"] == "edge_below_bar_at_live_ask"
    assert portfolio.placed == []
    assert row["live_ask"] == 0.54  # kept so skips can be compared with fills


def test_unreadable_book_skip(db):
    portfolio = FakeLivePortfolio()
    portfolio.live_market = False
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["skip_reason"] == "live_ask_unavailable"


def test_daily_notional_ceiling_skip(db, monkeypatch):
    monkeypatch.setenv("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", "0.30")
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "skipped_cap"
    assert row["skip_reason"] == "daily_notional_cap"


def test_unfilled_orders_do_not_use_up_the_daily_caps(db, monkeypatch):
    """Kevin, 2026-12-15: orders that never filled spent nothing, so they
    no longer count toward the daily notional or contract ceilings."""
    monkeypatch.setenv("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", "1.00")
    monkeypatch.setenv("KALSHI_LIVE_MAX_CONTRACTS_PER_DAY", "3")
    seed_rows(db, [order_row(status="unfilled", contracts_requested=3,
                             contracts_filled=0, target="kalshi:KXWTI15M-old",
                             ticker="KXWTI15M-old", created_at=NOW.isoformat())])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1


def test_balance_unavailable_pauses_without_rows(db):
    portfolio = FakeLivePortfolio(balance_cents=None)
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["balance_unavailable"] is True
    assert db.db.get(lane.ORDERS, []) == []


# -- settlement -------------------------------------------------------------------

def test_settle_computes_live_and_paper_pnl(db):
    seed_rows(db, [order_row(contracts_filled=1, fill_price=0.40,
                             fee_usd=0.02, kalshi_order_id="ord-1")])
    seed_rows(db, [{"series": WTI, "target": "kalshi:KXWTI15M-26NOV230900-00",
                    "created_at": "2026-11-23T15:05:00+00:00"}],
              table=lane.DECISIONS)
    db.db["_settled"] = {"kalshi:KXWTI15M-26NOV230900-00": 1}
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["settled"] == 1
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "settled"
    assert row["pnl"] == 0.58            # 1 x (1 - 0.40) - 0.02 fee
    assert row["paper_pnl"] == rule.pnl("yes", 0.40, 1)
    assert row["decision_id"] == db.db[lane.DECISIONS][0]["id"]


# -- gates -------------------------------------------------------------------

def _seed_filled(db, n, fill_price):
    seed_rows(db, [order_row(
        target=f"kalshi:KXWTI15M-f{i}", ticker=f"KXWTI15M-f{i}",
        contracts_filled=1, fill_price=fill_price, live_ask=fill_price,
        created_at="2026-11-22T15:00:00+00:00") for i in range(n)])


def test_gate1_reports_slippage_but_never_halts(db):
    _seed_filled(db, 50, 0.43)  # +3c over the frozen 40c
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate1"] == "pass"
    assert "halted" not in summary
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["gate1"]["mean_slippage_cents"] == 3.0
    assert "halt" not in state


def test_gate1_passes_at_1c(db):
    _seed_filled(db, 50, 0.41)
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate1"] == "pass"
    assert "halted" not in summary


def _seed_settled(db, n, pnl, days=("2026-11-21", "2026-11-22")):
    rows = []
    for i in range(n):
        day = days[i % len(days)]
        rows.append(order_row(
            target=f"kalshi:KXWTI15M-s{i}", ticker=f"KXWTI15M-s{i}",
            status="settled", contracts_filled=1, pnl=pnl,
            paper_pnl=pnl, created_at=f"{day}T15:00:00+00:00",
            window_close=f"{day}T15:15:00+00:00"))
    seed_rows(db, rows)


def test_gate2_pass_unlocks_stage3(db):
    _seed_settled(db, 150, 0.05)
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate2"] == "pass"
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["stage3"]["unlocked"] is True
    assert "halt" not in state


def test_gate2_halts_on_negative_low95(db):
    _seed_settled(db, 150, -0.05)
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate2"] == "halt"
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["halt"]["reason"] == "edge_gate"


# -- prod-book observation on all three series --------------------------------

def test_prod_observation_records_wti(db, monkeypatch):
    from tradehub import kalshi_prod_book
    monkeypatch.setattr(kalshi_prod_book, "read_market", lambda ticker: {
        "yes_ask_dollars": "0.4000", "yes_bid_dollars": "0.3800",
        "no_ask_dollars": "0.6200", "no_bid_dollars": "0.6000"})
    monkeypatch.setattr(kalshi_prod_book, "read_ask_size",
                        lambda ticker, side, ask: 10)
    seed_open(db, [decision(WTI)])
    portfolio = FakeLivePortfolio()
    lane.run_once(db, portfolio, NOW)
    rows = db.db[lane.PROD_FILLS]
    assert len(rows) == 1
    assert rows[0]["series"] == WTI
    assert rows[0]["gate_version"] == lane.LANE
    assert rows[0]["status"] == "would_fill"


# -- scoreboard -----------------------------------------------------------------

def test_scoreboard_math(db):
    seed_rows(db, [
        order_row(status="settled", contracts_filled=1, fill_price=0.41,
                  live_ask=0.41, pnl=0.57, paper_pnl=0.58, latency_s=100.0,
                  window_close="2026-11-22T15:15:00+00:00",
                  created_at="2026-11-22T15:00:00+00:00"),
        order_row(status="unfilled", contracts_filled=0,
                  target="kalshi:KXWTI15M-u", ticker="KXWTI15M-u",
                  created_at="2026-11-22T16:00:00+00:00"),
    ])
    db.db[lane.STATE_TABLE] = [{"key": "balance", "value": {"usd": 10.0}}]
    board = lane.build_scoreboard(db, NOW)
    assert board["real_money"] is True
    assert board["balance"] == 10.0
    assert board["decisions"] == 2
    assert board["fills"] == 1
    assert board["fill_rate"] == 0.5
    assert board["mean_slippage_cents"] == 1.0
    assert board["live_net_per_contract"] == 0.57
    assert board["paper_net_per_contract"] == 0.58
    assert board["latency_median_s"] == 100.0
    assert board["gates"]["execution"]["state"] == "pending"
    assert board["pnl_since_start"] == 0.57


# -- review blockers (PR #591) ----------------------------------------------------

_REAL_SETTLE = kalshi_demo._settle_prod_fills


class BrokenStateDB(DB):
    def table(self, name):
        if name == lane.STATE_TABLE:
            raise RuntimeError("state read timeout")
        return super().table(name)


def test_state_read_failure_places_nothing():
    db = BrokenStateDB()
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["halted"] == "state_unreadable"
    assert portfolio.placed == []
    assert db.db.get(lane.ORDERS, []) == []
    assert any(a["evidence"]["event"] == "state_unreadable" for a in alerts(db))


def test_slippage_env_may_only_lower(monkeypatch):
    monkeypatch.setenv("KALSHI_LIVE_MAX_SLIPPAGE", "0.06")
    assert lane.max_slippage() == 0.03
    monkeypatch.setenv("KALSHI_LIVE_MAX_SLIPPAGE", "0.01")
    assert lane.max_slippage() == 0.01


def test_caps_reserved_before_send_and_kept_on_raise(db, monkeypatch):
    monkeypatch.setenv("KALSHI_LIVE_MAX_CONTRACTS_PER_DAY", "2")
    # A failed claim from earlier today still counts: it may have landed.
    seed_rows(db, [order_row(status="failed", contracts_requested=1,
                             target="kalshi:KXWTI15M-old", ticker="KXWTI15M-old",
                             created_at="2026-11-23T15:00:00+00:00")])
    seed_open(db, [decision(WTI, 0), decision(BRENT, 1)])
    portfolio = FakeLivePortfolio()
    real_create = portfolio.create_order

    def create(**kw):
        if not portfolio.placed:
            portfolio.placed.append(kw)
            raise RuntimeError("response lost")
        return real_create(**kw)
    portfolio.create_order = create
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1  # the second decision never sends
    brent = [r for r in db.db[lane.ORDERS] if r["series"] == BRENT][0]
    assert brent["skip_reason"] == "daily_contract_cap"


def test_fill_price_and_fee_from_order_response(db):
    portfolio = FakeLivePortfolio()
    real_create = portfolio.create_order
    portfolio.create_order = lambda **kw: {
        **real_create(**kw), "average_fill_price": "0.3900",
        "average_fee_paid": "0.0300"}
    seed_open(db, [decision()])
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["fill_price"] == 0.39 and row["fee_usd"] == 0.03
    assert row["slippage"] == -0.01 and not row.get("last_error")
    # Missing fields fall back to the limit, flagged -- the limit being
    # the amended ask + 1c since 2026-11-25.
    db2 = DB()
    seed_open(db2, [decision()])
    lane.run_once(db2, FakeLivePortfolio(), NOW)
    row = db2.db[lane.ORDERS][0]
    assert row["fill_price"] == 0.41
    assert row["last_error"] == "fill_price_from_limit,fee_estimated"


def test_unread_orders_never_write_off_a_claim(db):
    seed_rows(db, [order_row(status="pending", kalshi_order_id=None,
                             client_order_id="kl-KXWTI15M-26NOV230900-00")])
    portfolio = FakeLivePortfolio()

    def boom(**kw):
        raise RuntimeError("Kalshi live orders read failed")
    portfolio.get_orders = boom
    lane.run_once(db, portfolio, NOW)
    assert db.db[lane.ORDERS][0]["status"] == "pending"


def test_settles_wti_and_brent_observations(db, monkeypatch):
    monkeypatch.setattr(kalshi_demo, "_settle_prod_fills", _REAL_SETTLE)
    for series in (WTI, BRENT, GAS):
        target = f"kalshi:{series}-done"
        seed_rows(db, [{"series": series, "target": target, "outcome": 1,
                        "close_time": "2026-11-23T16:00:00+00:00"}],
                  table=lane.DECISIONS)
        seed_rows(db, [{"series": series, "target": target, "side": "yes",
                        "status": "would_fill", "would_price": 0.40,
                        "contracts": 1, "outcome": None,
                        "gate_version": lane.LANE}], table=lane.PROD_FILLS)
    summary = lane.run_once(db, FakeLivePortfolio(), NOW)
    assert summary["prod_settled"] == 3
    assert all(r["outcome"] == 1 for r in db.db[lane.PROD_FILLS])


def test_daily_stop_keys_on_settlement_session(db, monkeypatch):
    monkeypatch.setattr(lane, "ROLLING_STOP_USD", 99.0)   # the 3-day stop would fire first
    # Placed 23:50 ET yesterday, settled 00:05 ET today: today's loss, toward the $8 day cap.
    seed_rows(db, [order_row(status="settled", pnl=-8.00,
                             created_at="2026-11-23T04:50:00+00:00",
                             window_close="2026-11-23T05:05:00+00:00")])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["daily_stop"] == 8.0
    assert portfolio.placed == []


def test_close_buffer_rechecked_after_claim(monkeypatch):
    clock = {"t": NOW}

    class SlowClaimDB(DB):
        def table(self, name):
            q = super().table(name)
            if name == lane.ORDERS:
                real = q.execute

                def execute():
                    if q.row is not None and q.row.get("status") == "pending":
                        clock["t"] = NOW + timedelta(minutes=10)  # slow claim
                    return real()
                q.execute = execute
            return q
    monkeypatch.setattr(lane, "_utcnow", lambda: clock["t"])
    db = SlowClaimDB()
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "skipped_no_depth"
    assert row["skip_reason"] == "close_buffer"


def test_daily_stop_counts_delayed_settlement(db, monkeypatch):
    monkeypatch.setattr(lane, "ROLLING_STOP_USD", 99.0)   # the 3-day stop would fire first
    # Window closed yesterday ET, settled (and the loss booked) today.
    seed_rows(db, [order_row(status="settled", pnl=-8.00,
                             window_close="2026-11-22T20:00:00+00:00",
                             settled_at="2026-11-23T14:00:00+00:00")])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["daily_stop"] == 8.0
    assert portfolio.placed == []


def test_settlement_finds_decisions_beyond_newest_1000(db, monkeypatch):
    monkeypatch.setattr(kalshi_demo, "_settle_prod_fills", _REAL_SETTLE)
    seed_rows(db, [{"series": WTI, "target": "kalshi:old", "outcome": 1,
                    "close_time": "2026-11-01T16:00:00+00:00"}]
              + [{"series": WTI, "target": f"kalshi:n{i}", "outcome": 0,
                  "close_time": "2026-11-23T16:00:00+00:00"}
                 for i in range(1001)], table=lane.DECISIONS)
    seed_rows(db, [{"series": WTI, "target": "kalshi:old", "side": "yes",
                    "status": "would_fill", "would_price": 0.40,
                    "contracts": 1, "outcome": None,
                    "gate_version": lane.LANE}], table=lane.PROD_FILLS)
    summary = lane.run_once(db, FakeLivePortfolio(), NOW)
    assert summary["prod_settled"] == 1


def test_executed_reads_dollar_total_fields():
    price, fee, flag = lane._executed(
        {"taker_fill_cost_dollars": "0.7600", "taker_fees_dollars": "0.0300"},
        "yes", 2, 0.40)
    assert (price, fee, flag) == (0.38, 0.03, None)


def test_select_all_has_stable_order(db):
    seed_rows(db, [order_row(target=f"kalshi:t{i}", ticker=f"t{i}",
                             created_at="2026-11-23T15:00:00+00:00")
                   for i in range(3)])
    rows = lane._select_all(db, lane.ORDERS, page=2)
    assert [r["id"] for r in rows] == [3, 2, 1]



# -- review majors, round 2 (PR #591) -------------------------------------------

def test_adopted_ioc_resolved_from_order_record(db):
    seed_rows(db, [
        order_row(status="pending", kalshi_order_id=None, live_ask=0.40,
                  client_order_id="kl-a", target="kalshi:KXWTI15M-a",
                  ticker="KXWTI15M-a",
                  window_close=(NOW + timedelta(minutes=5)).isoformat()),
        order_row(status="pending", kalshi_order_id=None, live_ask=0.40,
                  client_order_id="kl-b", target="kalshi:KXWTI15M-b",
                  ticker="KXWTI15M-b",
                  window_close=(NOW + timedelta(minutes=5)).isoformat()),
    ])
    portfolio = FakeLivePortfolio()
    portfolio.get_orders = lambda **kw: [
        {"order_id": "o-a", "client_order_id": "kl-a", "status": "canceled",
         "fill_count": "0.00"},
        {"order_id": "o-b", "client_order_id": "kl-b", "status": "executed",
         "fill_count": "1.00", "average_fill_price": "0.3800",
         "average_fee_paid": "0.0200"}]
    lane.run_once(db, portfolio, NOW)
    by_t = {r["ticker"]: r for r in db.db[lane.ORDERS]}
    assert by_t["KXWTI15M-a"]["status"] == "unfilled"
    b = by_t["KXWTI15M-b"]
    assert b["status"] == "filled" and b["contracts_filled"] == 1
    assert b["fill_price"] == 0.38 and b["fee_usd"] == 0.02


class OneStateWriteDB(DB):
    """Every state write after the first fails, like a crash between
    two writes."""

    def __init__(self):
        super().__init__()
        self.writes = 0

    def table(self, name):
        q = super().table(name)
        if name != lane.STATE_TABLE:
            return q
        real = q.execute
        outer = self

        def execute():
            if (q.row is not None or q.patch is not None
                    or getattr(q, "upserts", None) is not None):
                outer.writes += 1
                if outer.writes > 1:
                    raise RuntimeError("crash")
            return real()
        q.execute = execute
        return q


def _no_balance_portfolio():
    """Gates run after the sends since Dec 8: no balance read means the
    gate's write is the pass's only state write."""
    p = FakeLivePortfolio()
    p.get_balance = lambda: None
    return p


def test_gate1_lands_in_one_write():
    db = OneStateWriteDB()
    _seed_filled(db, 50, 0.43)
    lane.run_once(db, _no_balance_portfolio(), NOW)
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["gate1"]["result"] == "pass"


def test_edge_gate_pass_and_unlock_land_in_one_write():
    db = OneStateWriteDB()
    db.db[lane.STATE_TABLE] = [{"key": "gate1", "value": {"result": "pass"}}]
    _seed_settled(db, 150, 0.05)
    lane.run_once(db, _no_balance_portfolio(), NOW)
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["gate2"]["result"] == "pass"
    assert state["stage3"]["unlocked"] is True


def test_scoreboard_totals_cover_all_rows(db):
    seed_rows(db, [order_row(status="settled", contracts_filled=1,
                             fill_price=0.40, pnl=0.58, paper_pnl=0.58,
                             created_at="2026-11-01T15:00:00+00:00")])
    seed_rows(db, [order_row(status="skipped_cap", target=f"kalshi:s{i}",
                             ticker=f"s{i}", contracts_requested=0,
                             created_at="2026-11-22T15:00:00+00:00")
                   for i in range(2005)])
    board = lane.build_scoreboard(db, NOW)
    assert board["pnl_since_start"] == 0.58
    assert board["fills"] == 1 and board["settled"] == 1
    # The newest 2000 orders, plus every fill however old: the book's
    # trade list never drops a trade.
    assert len(board["orders"]) == 2001
    assert board["orders"][-1]["pnl"] == 0.58
    # Each order carries its execution read (latency, sends) for the trades view.
    assert {"latency_s", "attempts"} <= set(board["orders"][-1])


def test_scoreboard_reads_stored_balance(db, monkeypatch):
    from tradehub.core import kalshi_live_portfolio as klp

    def no_exchange(*a, **k):
        raise AssertionError("scoreboard must not call the exchange")
    monkeypatch.setattr(klp, "check_live_available", lambda: True)
    monkeypatch.setattr(klp, "KalshiLivePortfolio", no_exchange)
    seed_open(db, [])
    lane.run_once(db, FakeLivePortfolio(balance_cents=1234), NOW)
    seed_rows(db, [order_row(status="settled", contracts_filled=1,
                             fill_price=0.40, pnl=0.58, fee_usd=0.02)])
    board = lane.build_scoreboard(db, NOW)
    assert board["balance"] == 12.34 and board["pnl_since_start"] == 0.58


def test_close_buffer_exact_boundary_does_not_send(db, monkeypatch):
    d = decision()
    monkeypatch.setattr(lane, "_utcnow", lambda: lane._dt(d["close_time"])
                        - lane.CANCEL_BUFFER)
    seed_open(db, [d])
    portfolio = FakeLivePortfolio()
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    assert db.db[lane.ORDERS][0]["skip_reason"] == "close_buffer"


def test_select_all_survives_insert_between_pages(db):
    seed_rows(db, [order_row(target=f"kalshi:t{i}", ticker=f"t{i}")
                   for i in range(4)])
    real = db.table

    def table(name):
        q = real(name)
        execute = q.execute

        def run():
            got = execute()
            if not getattr(db, "_inserted", False):
                db._inserted = True
                seed_rows(db, [order_row(target="kalshi:new", ticker="new")])
            return got
        q.execute = run
        return q
    db.table = table
    ids = [r["id"] for r in lane._select_all(db, lane.ORDERS, page=2)]
    assert ids == [4, 3, 2, 1]


# -- round 5: per-ticker current + historical search, fills authoritative -------

def _closed_claim(**over):
    return order_row(status="pending", kalshi_order_id=None, live_ask=0.40,
                     client_order_id="kl-h", **over)


def test_claim_found_only_in_historical_orders(db):
    seed_rows(db, [_closed_claim()])
    portfolio = FakeLivePortfolio()
    portfolio.get_historical_orders = lambda ticker: [
        {"order_id": "o-h", "client_order_id": "kl-h", "status": "executed",
         "fill_count": "1.00", "average_fill_price": "0.4000",
         "average_fee_paid": "0.0200"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["kalshi_order_id"] == "o-h" and row["status"] != "failed"


def test_historical_read_failure_keeps_claim_pending(db):
    seed_rows(db, [_closed_claim()])
    portfolio = FakeLivePortfolio()

    def boom(ticker):
        raise RuntimeError("Kalshi live orders read failed")
    portfolio.get_historical_orders = boom
    lane.run_once(db, portfolio, NOW)
    assert db.db[lane.ORDERS][0]["status"] == "pending"


def test_claim_failed_only_when_both_searches_complete_empty(db):
    seed_rows(db, [_closed_claim()])
    portfolio = FakeLivePortfolio()
    seen = []
    portfolio.get_orders = lambda **kw: seen.append(kw) or []
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "failed"
    assert row["skip_reason"] == "placement_interrupted"
    assert seen == [{"ticker": row["ticker"]}]


def test_fills_correct_price_and_fee_at_unchanged_count(db):
    seed_rows(db, [order_row(contracts_filled=1, fill_price=0.40,
                             fee_usd=0.02, kalshi_order_id="ord-1",
                             window_close=(NOW + timedelta(minutes=5)).isoformat())])
    portfolio = FakeLivePortfolio()
    portfolio.fills = [{"order_id": "ord-1", "count_fp": "1.00",
                        "yes_price_dollars": "0.3800", "fee_cost": "0.0100"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["fill_price"] == 0.38 and row["fee_usd"] == 0.01


def test_settled_provisional_row_corrected_from_fills(db):
    seed_rows(db, [order_row(status="settled", contracts_filled=1,
                             fill_price=0.40, fee_usd=0.02, outcome=1,
                             pnl=0.58, kalshi_order_id="ord-1",
                             last_error="fill_price_from_limit,fee_estimated",
                             settled_at=(NOW - timedelta(days=9)).isoformat())])
    portfolio = FakeLivePortfolio()
    portfolio.fills = [{"order_id": "ord-1", "count_fp": "1.00",
                        "yes_price_dollars": "0.3800", "fee_cost": "0.0100"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["fill_price"] == 0.38 and row["fee_usd"] == 0.01
    assert row["pnl"] == 0.61 and row["last_error"] is None


def test_gate_waits_on_provisional_rows_then_evaluates(db):
    _seed_filled(db, 50, 0.43)
    db.db[lane.ORDERS][0].update(kalshi_order_id="ord-p",
                                 last_error="fill_price_from_limit")
    portfolio = FakeLivePortfolio()
    portfolio.get_fills = lambda **kw: (_ for _ in ()).throw(
        RuntimeError("fills down"))
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate_waiting"] == "provisional_rows=1"
    assert "gate1" not in summary
    assert not [r for r in db.db.get(lane.STATE_TABLE, []) if r["key"] == "gate1"]
    portfolio.get_fills = lambda **kw: [
        {"order_id": "ord-p", "count_fp": "1.00", "yes_price_dollars": "0.4300",
         "fee_cost": "0.0200"}]
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["gate1"] == "pass" and "gate_waiting" not in summary


def test_provisional_row_corrected_from_historical_fill(db):
    seed_rows(db, [order_row(contracts_filled=1, fill_price=0.40,
                             fee_usd=0.02, kalshi_order_id="ord-1",
                             last_error="fill_price_from_limit,fee_estimated")])
    portfolio = FakeLivePortfolio()
    portfolio.get_historical_fills = lambda ticker: [
        {"order_id": "ord-1", "count_fp": "1.00",
         "yes_price_dollars": "0.3800", "fee_cost": "0.0100"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["fill_price"] == 0.38 and row["last_error"] is None


def test_historical_fills_failure_keeps_row_provisional(db):
    seed_rows(db, [order_row(contracts_filled=1, fill_price=0.40,
                             fee_usd=0.02, kalshi_order_id="ord-1",
                             last_error="fill_price_from_limit")])
    portfolio = FakeLivePortfolio()

    def boom(ticker):
        raise RuntimeError("historical fills read failed")
    portfolio.get_historical_fills = boom
    lane.run_once(db, portfolio, NOW)
    assert db.db[lane.ORDERS][0]["last_error"] == "fill_price_from_limit"


def test_provisional_row_combines_fills_split_across_endpoints(db):
    seed_rows(db, [order_row(contracts_filled=2, contracts_requested=2,
                             fill_price=0.40, fee_usd=0.03,
                             kalshi_order_id="ord-1",
                             last_error="fill_price_from_limit,fee_estimated")])
    portfolio = FakeLivePortfolio()
    portfolio.fills = [{"order_id": "ord-1", "fill_id": "f1",
                        "count_fp": "1.00", "yes_price_dollars": "0.3800",
                        "fee_cost": "0.0100"}]
    portfolio.get_historical_fills = lambda ticker: [
        {"order_id": "ord-1", "fill_id": "f1", "count_fp": "1.00",
         "yes_price_dollars": "0.3800", "fee_cost": "0.0100"},  # duplicate
        {"order_id": "ord-1", "fill_id": "f2", "count_fp": "1.00",
         "yes_price_dollars": "0.3600", "fee_cost": "0.0100"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["contracts_filled"] == 2
    assert row["fill_price"] == 0.37 and row["fee_usd"] == 0.02
    assert row["last_error"] is None


_REAL_RAW_OPEN = lane.raw_open_decisions  # the autouse seam patches it per test
_REAL_FAST_OPEN = lane.fast_open_decisions


def test_paused_series_get_no_new_live_decisions(monkeypatch):
    from datetime import datetime, timezone
    from tradehub import fifteen_tracking
    seen = []
    monkeypatch.setattr(fifteen_tracking, "fetch_targets",
                        lambda supa, name, lo, hi: seen.append(
                            fifteen_tracking._BY_NAME[name]["series"]) or [])
    _REAL_RAW_OPEN(None, datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc))
    assert "KXNATGAS15M" in lane.PAUSED_SERIES
    assert "KXNATGAS15M" not in seen
    assert "KXSILVER15M" not in seen
    assert {"KXWTI15M", "KXBRENT15M"} <= set(seen)


def test_recross_not_sent_when_the_identity_write_runs_into_the_close_buffer(db, monkeypatch):
    """CodeRabbit on PR #620: the clock is re-read after the -r1 identity
    write; inside the close buffer nothing is sent and the row keeps the
    first attempt's identity, unfilled."""
    clock = {"t": NOW}
    real_update = lane._update

    def slow_update(supa, row, patch):
        if patch.get("attempts") == 2:
            clock["t"] = NOW + timedelta(minutes=9, seconds=30)  # 30s to close
        return real_update(supa, row, patch)

    monkeypatch.setattr(lane, "_update", slow_update)
    monkeypatch.setattr(lane, "_utcnow", lambda: clock["t"])
    portfolio = FakeLivePortfolio(balance_cents=1000)
    portfolio.fill_counts = ["0.00"]
    portfolio.ask_cents_list = [40.0, 40.0]
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1
    assert summary["recrossed"] == 0
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "unfilled" and row["attempts"] == 1
    assert not row["client_order_id"].endswith("-r1")


def test_adopted_recross_fill_marks_the_second_attempt(db):
    """CodeRabbit on PR #620: a pending -r1 row adopted from the exchange
    carries filled_attempt 2, so the scoreboard counts it."""
    seed_rows(db, [order_row(status="pending", kalshi_order_id=None, live_ask=0.40,
                             attempts=2, client_order_id="kl-a-r1",
                             target="kalshi:KXWTI15M-a", ticker="KXWTI15M-a",
                             window_close=(NOW + timedelta(minutes=5)).isoformat())])
    portfolio = FakeLivePortfolio()
    portfolio.get_orders = lambda **kw: [
        {"order_id": "o-a", "client_order_id": "kl-a-r1", "status": "executed",
         "fill_count": "1.00", "average_fill_price": "0.4100",
         "average_fee_paid": "0.0200"}]
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "filled" and row["filled_attempt"] == 2
    assert row["fill_price"] == 0.41 and "last_error" not in row


def test_earlier_open_claims_count_at_the_worst_payable(db, monkeypatch):
    """CodeRabbit on PR #620: across passes, a claim with no known fill
    counts at frozen + cap, not its ask. .43 + .43 > .85 refuses; the old
    ask-based count (.40 + .43) would have placed."""
    monkeypatch.setenv("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", "0.85")
    seed_rows(db, [order_row(status="placed", live_ask=0.40, client_order_id="kl-old",
                             created_at=NOW.isoformat())])
    portfolio = FakeLivePortfolio(balance_cents=1000)
    seed_open(db, [decision()])
    summary = lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    assert summary["skipped_cap"] == 1


def test_trading_switch_off_then_on(db):
    """Kevin's site toggle: off writes the persisted halt (no buys), on clears it."""
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision()])
    lane.set_trading(db, False, NOW)
    assert lane.run_once(db, portfolio, NOW)["halted"] == "paused_by_kevin"
    assert portfolio.placed == []
    lane.set_trading(db, True, NOW)
    summary = lane.run_once(db, portfolio, NOW)
    assert "halted" not in summary
    assert len(portfolio.placed) == 1


def _fill(created, frozen, ask, pnl, status="settled", filled=1):
    return {"created_at": created, "frozen_at": created, "status": status, "contracts_filled": filled,
            "frozen_quote": frozen, "live_ask": ask, "pnl": pnl}


def test_fell_shadow_flags_at_exactly_five_cents_not_below():
    pre = "2026-11-25T15:00:00+00:00"
    rows = [_fill(pre, 0.60, 0.55, -0.55), _fill(pre, 0.60, 0.551, -0.55),
            _fill(pre, 0.60, 0.48, 0.52)]
    s = lane.fell_shadow(rows)["in_sample"]
    assert (s["flagged"], s["flagged_pnl"], s["flagged_wins"]) == (2, -0.03, 1)
    assert s["live_pnl"] == -0.58 and s["shadow_pnl"] == -0.55
    assert (s["flagged_3c"], s["flagged_10c"], s["flagged_pnl_10c"]) == (3, 1, 0.52)


def test_fell_shadow_ignores_unsettled_and_unfilled_rows():
    pre = "2026-11-25T15:00:00+00:00"
    rows = [_fill(pre, 0.6, 0.4, -1, status="skipped_no_depth", filled=0),
            _fill(pre, 0.6, 0.4, 0, status="unfilled", filled=0),
            _fill(pre, 0.6, 0.4, 0, status="filled")]
    assert lane.fell_shadow(rows)["in_sample"]["settled_fills"] == 0


def test_fell_shadow_splits_at_prereg_and_reads_the_recross_ask():
    at = lane.FELL_PREREG_AT
    before = (at - timedelta(seconds=1)).isoformat()
    # a re-cross row: live_ask is the fresh ask the second send crossed
    rows = [_fill(before, 0.6, 0.5, -0.5), _fill(at.isoformat(), 0.6, 0.55, -0.55) | {"attempts": 2}]
    s = lane.fell_shadow(rows)
    assert s["in_sample"]["flagged"] == 1 and s["forward"]["flagged"] == 1
    assert s["forward"]["settled_fills"] == 1 and s["prereg_at"].startswith("2026-12-01T06:00")
    # frozen before prereg, row written after: in-sample
    late = _fill(at.isoformat(), 0.6, 0.5, -0.5) | {"frozen_at": before}
    assert lane.fell_shadow([late])["in_sample"]["flagged"] == 1


# -- market-confirms paper shadow ---------------------------------------------

def _book(monkeypatch, yes_ask):
    from tradehub import kalshi_prod_book
    monkeypatch.setattr(kalshi_prod_book, "read_market", lambda ticker: {
        "yes_ask_dollars": f"{yes_ask:.4f}", "yes_bid_dollars": f"{yes_ask - 0.02:.4f}",
        "no_ask_dollars": f"{1.02 - yes_ask:.4f}", "no_bid_dollars": f"{1 - yes_ask:.4f}"})


def _confirm_rows(db):
    return [r for r in db.db.get(lane.PROD_FILLS, [])
            if r["gate_version"] == lane.CONFIRM_VERSION]


def test_confirm_shadow_records_while_paused_and_places_nothing(db, monkeypatch):
    _book(monkeypatch, 0.45)  # ask rose 5c above the 40c frozen quote
    seed_open(db, [decision(frozen_at=(NOW - timedelta(seconds=20)).isoformat())])
    lane.set_trading(db, False, NOW)
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["halted"] == "paused_by_kevin"
    assert portfolio.placed == []
    [row] = _confirm_rows(db)
    assert (row["status"], row["would_price"], row["contracts"]) == ("would_fill", 0.45, 1)
    lane.run_once(db, portfolio, NOW)  # one record per decision
    assert len(_confirm_rows(db)) == 1


def test_confirm_shadow_flat_or_lower_ask_is_not_confirmed(db, monkeypatch):
    _book(monkeypatch, 0.40)
    seed_open(db, [decision(frozen_at=(NOW - timedelta(seconds=20)).isoformat())])
    lane.run_once(db, FakeLivePortfolio(), NOW)
    [row] = _confirm_rows(db)
    assert row["status"] == "not_confirmed" and row["contracts"] is None


def test_confirm_shadow_skips_stale_decisions(db, monkeypatch):
    _book(monkeypatch, 0.45)
    seed_open(db, [decision(frozen_at=(NOW - timedelta(seconds=61)).isoformat())])
    lane.run_once(db, FakeLivePortfolio(), NOW)
    assert _confirm_rows(db) == []


def _confirm_fills(pnls, per_day=40):
    return [{"series": WTI, "gate_version": lane.CONFIRM_VERSION,
             "status": "would_fill", "pnl": p,
             "window_close": (NOW + timedelta(days=i // per_day, minutes=i % per_day)).isoformat()}
            for i, p in enumerate(pnls)]


def test_confirm_shadow_band_verdict_is_terminal(db):
    assert lane.confirm_shadow(_confirm_fills([0.15] * 160))["verdict"] == "recording"  # 4 days: no band yet
    won = [0.35, -0.05] * 160  # +15c a contract over 8 days
    out = lane.confirm_shadow(_confirm_fills(won))
    assert out["verdict"] == "propose" and out["band_lo_cents"] > 2
    # Later losses do not reopen it, though the current band falls.
    later = lane.confirm_shadow(_confirm_fills(won + [-0.5] * 400))
    assert (later["verdict"], later["verdict_trades"]) == ("propose", out["verdict_trades"])
    assert later["band_lo_cents"] < 2
    assert lane.confirm_shadow(_confirm_fills([-0.35, 0.05] * 160))["verdict"] == "kill"
    board = lane.build_scoreboard(db, NOW)
    assert board["confirm_shadow"]["observed"] == 0


def test_confirm_shadow_single_day_keeps_counts():
    row = {"series": WTI, "gate_version": lane.CONFIRM_VERSION, "status": "would_fill",
           "pnl": 0.05, "window_close": NOW.isoformat()}
    out = lane.confirm_shadow([row])
    assert (out["settled"], out["net_per_contract_cents"], out["band_lo_cents"]) == (1, 5.0, None)


def test_confirm_shadow_verdict_waits_for_an_unsettled_early_fill():
    rows = _confirm_fills([0.35, -0.05] * 160)
    rows[0]["pnl"] = None
    assert lane.confirm_shadow(rows)["verdict"] == "recording"
    rows[0]["pnl"] = 0.35
    assert lane.confirm_shadow(rows)["verdict"] == "propose"


def test_fell_shadow_band_proposes_when_flagged_fills_lose():
    def rows(pnl):
        return [_fill((lane.FELL_PREREG_AT + timedelta(days=i // 40, minutes=i % 40)).isoformat(),
                      0.60, 0.50, pnl) for i in range(320)]
    losing = lane.fell_shadow(rows(-0.2))
    assert losing["verdict"] == "propose" and losing["saved_lo_cents"] > 0
    assert lane.fell_shadow(rows(0.2))["verdict"] == "kill"
    assert lane.fell_shadow([])["verdict"] == "recording"


def test_confirm_shadow_skips_a_read_that_lands_past_60s(db, monkeypatch):
    _book(monkeypatch, 0.45)
    seed_open(db, [decision(frozen_at=(NOW - timedelta(seconds=55)).isoformat())])
    monkeypatch.setattr(lane, "_utcnow", lambda: NOW + timedelta(seconds=10))
    lane.run_once(db, FakeLivePortfolio(), NOW)
    assert _confirm_rows(db) == []


# -- the side50 rule (amendment 2026-12-05) -----------------------------------

def _decide(monkeypatch, p, yes_ask, yes_bid):
    """raw_open_decisions over one open WTI window frozen at (p, quote)."""
    from datetime import datetime, timezone
    from tradehub import fifteen_tracking
    now = datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)
    target = "kalshi:KXWTI15M-26DEC081115-15"
    monkeypatch.setattr(
        fifteen_tracking, "fetch_targets",
        lambda supa, name, lo, hi: ([{"target": target,
                                      "cutoff_at": (now + timedelta(minutes=10)).isoformat()}]
                                    if fifteen_tracking._BY_NAME[name]["series"] == WTI else []))
    monkeypatch.setattr(
        fifteen_tracking, "_first_forecasts",
        lambda supa, name, version, targets: {target: {
            "probability": p, "frozen_at": now.isoformat(),
            "payload": {"yes_ask": yes_ask, "yes_bid": yes_bid}}})
    return _REAL_RAW_OPEN(None, now)


def test_side50_buys_the_favoured_side_past_the_after_fee_bar(monkeypatch):
    (d,) = _decide(monkeypatch, 0.70, 0.55, 0.53)
    assert d["side"] == "yes" and d["cost"] == 0.55


def test_side50_refuses_a_long_shot_the_raw_rule_would_buy(monkeypatch):
    from tradehub import oil_fifteen_rule as rule
    assert rule.pick(0.30, yes_ask=0.15, yes_bid=0.13) is not None
    assert _decide(monkeypatch, 0.30, 0.15, 0.13) == []


def test_side50_refuses_an_edge_that_only_clears_before_the_fee(monkeypatch):
    from tradehub import oil_fifteen_rule as rule
    assert rule.pick(0.61, yes_ask=0.50, yes_bid=0.48) is not None
    assert _decide(monkeypatch, 0.61, 0.50, 0.48) == []


def test_side50_no_side_needs_the_model_at_half_or_more_for_no(monkeypatch):
    (d,) = _decide(monkeypatch, 0.30, 0.47, 0.45)   # NO at 0.55, model 70% on NO
    assert d["side"] == "no" and d["cost"] == 0.55


def test_old_lane_rows_count_toward_neither_gate_nor_scoreboard(db):
    _seed_settled(db, 150, 0.05)
    for r in db.db[lane.ORDERS]:
        r["lane"] = "live-raw-v1"
    summary = lane.run_once(db, FakeLivePortfolio(), NOW)
    assert "gate2" not in summary
    board = lane.build_scoreboard(db, NOW)
    assert board["settled"] == 0 and board["pnl_this_rule"] == 0
    assert board["pnl_since_start"] != 0          # money covers every rule
    assert board["rule"]["lane"] == lane.LANE == "live-schedule-v1"
    assert len(board["orders"]) == 150 and board["orders"][0]["lane"] == "live-raw-v1"


def test_send_time_edge_is_after_the_fee():
    """Reviewer on PR #669: frozen p .62 at ask .50 clears the after-fee bar;
    the live ask at .51 still clears it gross (.11) but not after the fee."""
    class Book:
        def get_market_data(self, ticker):
            return {"market": {"yes_ask_dollars": "0.51", "yes_bid_dollars": "0.49",
                               "no_ask_dollars": "0.51", "no_bid_dollars": "0.49"}}
    from tradehub import oil_fifteen_rule as rule
    price, edge = lane._live_cross_raw(Book(), "T", "yes", 0.62)
    assert price == 0.51 and edge < rule.MIN_EDGE
    price, edge = lane._live_cross_raw(Book(), "T", "no", 0.38)
    assert price == 0.51 and edge < rule.MIN_EDGE


def test_confirm_shadow_keeps_the_raw_rules_decisions(monkeypatch):
    _decide(monkeypatch, 0.30, 0.15, 0.13)  # installs the one-window fakes
    from datetime import datetime, timezone
    now = datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)
    assert _REAL_RAW_OPEN(None, now) == []                       # side50 refuses
    (d,) = _REAL_RAW_OPEN(None, now, side50=False)               # raw rule buys
    assert d["side"] == "yes"


def test_fast_decisions_follow_the_time_of_day_schedule(tmp_path, monkeypatch):
    monkeypatch.setattr(lane, "PAUSED_SERIES_SIDES", frozenset())   # Brent NO paused live since Dec 28
    import json
    # One minute past Mon 12:00 ET: the noon-6 PM block belongs to side50 NO.
    now = NOW + timedelta(minutes=1)
    ns = lambda s: int((now.timestamp() - s) * 1e9)
    row = lambda tk, series, age, side: {"ticker": tk, "series": series, "side": side,
                                         "p": 0.31, "cost": 0.6, "decided_ns": ns(age),
                                         "close_time": "2026-11-23T17:15:00+00:00"}
    side50, trend = tmp_path / "side50_live.json", tmp_path / "trend_live.json"
    side50.write_text(json.dumps({"decisions": [
        row("KXBRENT15M-A", BRENT, 3, "no"),      # owns the block: sent
        row("KXBRENT15M-B", BRENT, 16, "no"),     # stale
        row("KXNATGAS15M-C", GAS, 1, "no"),       # gas paused
        row("KXBRENT15M-D", BRENT, 2, "yes")]}))  # side50 YES owns 6 PM-midnight, not noon
    trend.write_text(json.dumps({"decisions": [row("KXWTI15M-E", WTI, 2, "no")]}))  # trend owns mornings
    paths = {"trend": str(trend), "side50": str(side50)}
    got = _REAL_FAST_OPEN(None, now, paths=paths)
    assert [(d["ticker"], d["side"], d["rule"]) for d in got] == [("KXBRENT15M-A", "no", "side50")]
    # A decision made at 11:59:59 ET belongs to the morning block (trend NO), even when it is
    # read after noon.
    now = NOW + timedelta(seconds=1)
    trend.write_text(json.dumps({"decisions": [row("KXBRENT15M-F", BRENT, 2, "no")]}))
    # Older than FAST_FRESHNESS (3 s, Dec 28): never sent.
    trend.write_text(json.dumps({"decisions": [row("KXBRENT15M-F", BRENT, 2, "no"),
                                               row("KXBRENT15M-G", BRENT, 4, "no")]}))
    side50.write_text("{not json")
    assert [d["ticker"] for d in _REAL_FAST_OPEN(None, now, paths=paths)] == ["KXBRENT15M-F"]
    assert _REAL_FAST_OPEN(None, now, paths={"trend": str(tmp_path / "missing")}) == []


def test_schedule_covers_every_hour_once():
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    got = {h: lane.scheduled(datetime(2026, 12, 14, h, 30, tzinfo=et)) for h in range(24)}
    assert got[3] == ("trend", "yes") and got[9] == ("trend", "no")
    assert got[14] == ("side50", "no") and got[21] == ("side50", "yes")
    hours = [h for lo, hi, _, _ in lane.SCHEDULE for h in range(lo, hi)]
    assert sorted(hours) == list(range(24))


def test_fast_decisions_take_gold_and_silver_no_only(tmp_path):
    import json
    # 11:59:58 ET: the morning block, trend NO (oil); metals take NO from either rule.
    row = lambda tk, series, side="no", lag=2: {
        "ticker": tk, "series": series, "side": side, "p": 0.31, "cost": 0.6,
        "decided_ns": int((NOW.timestamp() - lag) * 1e9), "close_time": "2026-11-23T17:15:00+00:00"}
    trend, side50 = tmp_path / "trend_live.json", tmp_path / "side50_live.json"
    trend.write_text(json.dumps({"decisions": [
        row("KXGOLD15M-26NOV231200-00", "KXGOLD15M", lag=1),
        row("KXCOPPER15M-26NOV231200-00", "KXCOPPER15M"),
        row("KXWTI15M-26NOV231200-00", WTI, side="yes")]}))
    side50.write_text(json.dumps({"decisions": [
        row("KXGOLD15M-26NOV231200-00", "KXGOLD15M", lag=3),       # earlier: this one bets
        row("KXSILVER15M-26NOV231200-00", "KXSILVER15M", side="yes"),
        row("KXBRENT15M-26NOV231200-00", "KXBRENT15M")]}))
    got = _REAL_FAST_OPEN(None, NOW, paths={"trend": str(trend), "side50": str(side50)})
    assert [(d["series"], d["rule"]) for d in got] == [("KXGOLD15M", "side50"), (WTI, "trend")]
    # copper, silver YES and the off-schedule Brent (side50) never reach the lane


def test_fast_decisions_take_wti_yes_only_from_either_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(lane, "PAUSED_SERIES_SIDES", frozenset())   # Brent NO paused live since Dec 28
    import json
    # 12:01 ET: the side50 NO block. WTI takes YES from either rule, never NO; Brent keeps the schedule.
    now = NOW + timedelta(minutes=1)
    row = lambda tk, series, side, lag: {
        "ticker": tk, "series": series, "side": side, "p": 0.69, "cost": 0.6,
        "decided_ns": int((now.timestamp() - lag) * 1e9), "close_time": "2026-11-23T17:15:00+00:00"}
    trend, side50 = tmp_path / "trend_live.json", tmp_path / "side50_live.json"
    trend.write_text(json.dumps({"decisions": [row("KXWTI15M-A", WTI, "yes", 2)]}))
    side50.write_text(json.dumps({"decisions": [row("KXWTI15M-B", WTI, "no", 2),
                                                row("KXBRENT15M-C", BRENT, "no", 2)]}))
    got = _REAL_FAST_OPEN(None, now, paths={"trend": str(trend), "side50": str(side50)})
    assert sorted((d["ticker"], d["side"]) for d in got) == [("KXBRENT15M-C", "no"), ("KXWTI15M-A", "yes")]


def test_metals_and_oil_have_separate_window_caps():
    assert lane.window_key(WTI, "t") != lane.window_key("KXGOLD15M", "t")
    assert lane.window_key(WTI, "t") == lane.window_key("KXBRENT15M", "t")
    assert lane.window_key("KXSILVER15M", "t") == lane.window_key("KXGOLD15M", "t")


def test_fast_decisions_ignore_crypto_that_is_only_paper(tmp_path, monkeypatch):
    monkeypatch.setattr(lane, "PAUSED_SERIES_SIDES", frozenset())   # Brent NO paused live since Dec 28
    import json
    path = tmp_path / "trend_live.json"
    ns = int((NOW.timestamp() - 3) * 1e9)
    # 11:59:57 ET: the morning block, trend NO.
    row = lambda tk, series: {"ticker": tk, "series": series, "side": "no", "p": 0.31,
                              "cost": 0.6, "decided_ns": ns,
                              "close_time": "2026-11-23T17:15:00+00:00"}
    path.write_text(json.dumps({"decisions": [row("KXBTC15M-26NOV231200-00", "KXBTC15M"),
                                              row("KXBRENT15M-26NOV231200-00", BRENT)]}))
    assert not ({"KXBTC15M", "KXETH15M"} & lane.LIVE_SERIES)
    got = _REAL_FAST_OPEN(None, NOW, paths={"trend": str(path)})
    assert [d["series"] for d in got] == [BRENT]        # the fresh BTC row never reaches the lane


def test_recorder_publishes_open_decisions_atomically(tmp_path):
    import json
    import time as _time
    from types import SimpleNamespace

    from tradehub.scripts import tick_recorder
    sh = object.__new__(tick_recorder.Shadow)
    sh._published, sh.live_path = set(), str(tmp_path / "side50_live.json")
    future = datetime.fromtimestamp(_time.time() + 600, timezone.utc).strftime("%y%b%d%H%M").upper()
    tk = f"KXWTI15M-{future}-00"
    sh.live = SimpleNamespace(study=SimpleNamespace(decided={
        tk: {"series": WTI, "side": "yes", "p": 0.7, "cost": 0.55, "decided_ns": 1},
        "KXWTI15M-20JAN010000-00": {"series": WTI, "side": "yes", "p": 0.7, "cost": 0.5, "decided_ns": 1}}))
    sh.publish()
    rows = json.loads((tmp_path / "side50_live.json").read_text())["decisions"]
    assert [r["ticker"] for r in rows] == [tk]                     # closed window left out


def test_fast_decision_takes_its_own_ask_not_the_rest_quote(db):
    portfolio = FakeLivePortfolio()
    portfolio.live_ask_cents = 87.0          # a stale REST quote far from the book
    portfolio.fill_count = "0.00"            # the IOC misses
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True)])
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["placed"] == 1
    assert portfolio.placed[0]["limit_price_cents"] == 41   # the decision's ask + 1c, inside the edge cap
    assert portfolio.placed[0]["time_in_force"] == "immediate_or_cancel"
    assert len(portfolio.placed) == 1        # unfilled or not, no re-cross


@pytest.mark.parametrize("move", [None, 0.0, 1.9, -6.0])
def test_move_gate_skips_decisions_without_a_10s_move_our_way(db, monkeypatch, move):
    monkeypatch.setattr(lane, "MOVE_GATE_BP", 2.0)
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True, hl_10s_bp=move)])
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    row = db.db[lane.ORDERS][0]
    assert (row["status"], row["skip_reason"], row["live_ask"]) == ("skipped_no_depth", "no_hl_move_10s", 0.40)


@pytest.mark.parametrize("reason", ["feed_lag", "feed_lag_unknown"])
def test_lagged_feed_skips_fast_decisions(db, monkeypatch, reason):
    monkeypatch.setattr(lane, "feed_lag_reason", lambda now, path=None: reason)
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True)])
    lane.run_once(db, portfolio, NOW)
    assert portfolio.placed == []
    row = db.db[lane.ORDERS][0]
    assert (row["status"], row["skip_reason"]) == ("skipped_no_depth", reason)


def test_feed_lag_reason_reads_the_recorder_file(tmp_path, monkeypatch):
    import json
    monkeypatch.undo()   # the real function, not the autouse stub
    path = str(tmp_path / "kalshi_lag.json")
    ns = int(NOW.timestamp() * 1e9)

    def put(**kw):
        (tmp_path / "kalshi_lag.json").write_text(json.dumps({"written_ns": ns, "lag_ms": 40.0, **kw}))
    assert lane.feed_lag_reason(NOW, path) == "feed_lag_unknown"             # no file
    put()
    assert lane.feed_lag_reason(NOW, path) is None
    put(lag_ms=1000.1)
    assert lane.feed_lag_reason(NOW, path) == "feed_lag"
    put(lag_ms=None)                                                         # socket dropped
    assert lane.feed_lag_reason(NOW, path) == "feed_lag_unknown"
    put(written_ns=ns - 6 * 10**9)                                           # recorder stalled
    assert lane.feed_lag_reason(NOW, path) == "feed_lag_unknown"


def test_move_gate_sends_at_exactly_two_bp(db, monkeypatch):
    monkeypatch.setattr(lane, "MOVE_GATE_BP", 2.0)
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True, hl_10s_bp=2.0)])
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1


def test_resting_order_is_cancelled_after_its_rest_then_resolved_from_the_exchange(db, monkeypatch):
    monkeypatch.setattr(lane, "TAKE_ASK", False)   # the resting path, kept for rows sent before Dec 22
    portfolio = FakeLivePortfolio()
    portfolio.fill_count = "0.00"
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True)])
    lane.run_once(db, portfolio, NOW)
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "placed" and row.get("skip_reason") is None
    lane.run_once(db, portfolio, NOW + timedelta(seconds=10))
    assert portfolio.canceled == []                         # still inside its rest
    lane.run_once(db, portfolio, NOW + timedelta(seconds=60))
    assert portfolio.canceled == [row["kalshi_order_id"]]   # the exchange kept it past expiry
    portfolio.order_status = "canceled"
    lane.run_once(db, portfolio, NOW + timedelta(seconds=70))
    row = db.db[lane.ORDERS][0]
    assert (row["status"], row["skip_reason"]) == ("unfilled", "rest_unfilled")


def test_resting_order_that_fills_later_becomes_filled(db, monkeypatch):
    monkeypatch.setattr(lane, "TAKE_ASK", False)
    portfolio = FakeLivePortfolio()
    portfolio.fill_count = "0.00"
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True)])
    lane.run_once(db, portfolio, NOW)
    portfolio.order_status, portfolio.order_fill = "executed", "1.00"
    lane.run_once(db, portfolio, NOW + timedelta(seconds=20))
    row = db.db[lane.ORDERS][0]
    assert row["status"] == "filled" and row["contracts_filled"] == 1


def test_value_history_records_moves_and_an_hourly_heartbeat():
    st = {}
    h = lane._value_history(st, 13.82, NOW)
    assert h == [{"at": lane._iso(NOW), "usd": 13.82}]
    st["value_history"] = {"points": h}
    assert lane._value_history(st, 13.82, NOW + timedelta(minutes=5)) is None      # flat: nothing new
    assert len(lane._value_history(st, 13.50, NOW + timedelta(minutes=5))) == 2     # moved
    assert len(lane._value_history(st, 13.82, NOW + timedelta(hours=1))) == 2      # heartbeat


def test_value_curve_backfills_order_cash_then_recorded_points():
    rows = [order_row(created_at="2026-11-30T01:00:00+00:00", balance_at_sizing=6.62),
            order_row(created_at="2026-11-24T15:00:00+00:00", balance_at_sizing=10.04),
            order_row(created_at="2026-12-08T18:00:00+00:00", balance_at_sizing=10.02)]  # shard cash: excluded
    state = {"value_history": {"points": [{"at": "2026-12-08T19:30:00+00:00", "usd": 13.82}]}}
    assert [p["usd"] for p in lane.value_curve(rows, state)] == [10.04, 6.62, 13.82]


def test_run_once_stores_cash_plus_positions(db):
    portfolio = FakeLivePortfolio(balance_cents=1366)
    portfolio.get_balance = lambda: {"balance": 1366, "portfolio_value": 16}
    lane.run_once(db, portfolio, NOW)
    state = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}
    assert state["value_history"]["points"][-1]["usd"] == 13.82
    assert state["balance"]["positions_usd"] == 0.16


def test_orders_go_out_before_reconcile(db, monkeypatch):
    """Dec 8: a fresh decision waited ~6 s behind settling the last
    window's rows. The send now comes first; reconcile runs after it."""
    calls = []
    monkeypatch.setattr(lane, "_place", lambda *a, **k: calls.append("place") or a[5])
    monkeypatch.setattr(lane, "_reconcile", lambda *a, **k: calls.append("reconcile"))
    lane.run_once(db, FakeLivePortfolio(), NOW)
    assert calls == ["place", "reconcile"]


def test_reconcile_runs_even_when_placement_stops_early(db, monkeypatch):
    calls = []
    monkeypatch.setattr(lane, "_reconcile", lambda *a, **k: calls.append("reconcile"))
    p = FakeLivePortfolio()
    p.get_balance = lambda: None  # placement returns at the balance read
    summary = lane.run_once(db, p, NOW)
    assert summary.get("balance_unavailable") and calls == ["reconcile"]


def test_the_lane_trades_trend_agree_from_the_recorders_trend_file():
    assert lane.LANE == "live-schedule-v1"
    assert set(lane.SCHEDULE_FILES) == {"trend", "side50"}
    assert lane.SCHEDULE_FILES["trend"].endswith("trend_live.json")
    assert lane.SCHEDULE_FILES["side50"].endswith("side50_live.json")
    assert "time of day" in lane.RULE["name"].lower() and lane.RULE["since"] == "2026-12-12"


def test_scoreboard_shows_todays_spend_against_the_limit(db):
    """Kevin, 2026-12-15: the page meters the $25 daily spend, counted the
    way the lane counts it -- fills at their price, misses at nothing,
    yesterday not at all."""
    seed_rows(db, [
        order_row(status="settled", contracts_requested=2, contracts_filled=2,
                  fill_price=0.40, pnl=1.0, outcome=1, target="kalshi:a", ticker="a",
                  created_at=NOW.isoformat()),
        order_row(status="unfilled", contracts_requested=3, contracts_filled=0,
                  target="kalshi:b", ticker="b", created_at=NOW.isoformat()),
        order_row(status="settled", contracts_requested=1, contracts_filled=1,
                  fill_price=0.50, pnl=0.5, outcome=1, target="kalshi:c", ticker="c",
                  created_at="2026-11-22T15:00:00+00:00"),
    ])
    board = lane.build_scoreboard(db, NOW)
    assert board["spend_limit_usd"] == 50.0
    assert board["spend_today_usd"] == 0.80


def test_value_history_thins_old_points_to_one_per_15_minutes():
    """Kevin, 2026-12-15: a week of cent moves nearly filled the 5,000 cap.
    Points older than 2 days keep the last value per 15-minute window."""
    old = [{"at": (NOW - timedelta(days=3, minutes=m)).isoformat(), "usd": 10 + m / 100}
           for m in range(30, 0, -1)]  # 30 one-minute points, 3 days ago
    recent = [{"at": (NOW - timedelta(minutes=m)).isoformat(), "usd": 20 + m / 100}
              for m in range(30, 0, -1)]
    h = lane._value_history({"value_history": {"points": old + recent}}, 25.0, NOW)
    assert len(h) - 31 in (2, 3)          # 30 old minutes span 2-3 windows; recent kept whole
    assert h[-1]["usd"] == 25.0
    assert [p["at"] for p in h] == sorted(p["at"] for p in h)


def test_gate_off_sends_without_a_move(db):
    portfolio = FakeLivePortfolio()
    seed_open(db, [decision(cost=0.40, model_prob=0.55, fast=True, hl_10s_bp=None)])
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1


def test_gold_is_off_noon_to_six_et():
    at = lambda h: datetime(2026, 12, 23, h, 30, tzinfo=lane.ET)
    assert lane.wanted("KXGOLD15M", "trend", "no", at(11))
    assert not lane.wanted("KXGOLD15M", "trend", "no", at(12))
    assert not lane.wanted("KXGOLD15M", "side50", "no", at(17))
    assert lane.wanted("KXGOLD15M", "trend", "no", at(18))
    assert lane.wanted("KXSILVER15M", "trend", "no", at(14))   # silver unchanged


def _past(n, pnl, hours_ago):
    at = (NOW - timedelta(hours=hours_ago)).isoformat()
    return order_row(status="settled", pnl=pnl, target=f"kalshi:KXWTI15M-r{n}", ticker=f"KXWTI15M-r{n}",
                     created_at=at, settled_at=at, window_close=at)


def test_rolling_loss_halts_a_slow_bleed_under_the_block_and_day_stops(db, monkeypatch):
    # Kevin, 2026-12-28: Dec 22-27 lost ~$18 with no block or day stop firing.
    sent = []
    monkeypatch.setattr(lane.health_alerts, "send_alert", lambda m: sent.append(m) or True)
    seed_rows(db, [_past(1, -2.50, 50), _past(2, -2.00, 26), _past(3, -1.60, 3), _past(4, -5.00, 80)])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary["halted"] == "rolling_loss" and summary["rolling_loss"] == 6.1   # 80 h ago is out
    assert portfolio.placed == [] and _state(db)["halt"]["reason"] == "rolling_loss"
    assert len(sent) == 1 and "3-day loss stop" in sent[0]
    lane.run_once(db, portfolio, NOW + timedelta(minutes=1))   # stays halted, no second push
    assert len(sent) == 1 and portfolio.placed == []
    # Kevin re-enables: losses before that no longer count, so it trades again.
    lane.set_trading(db, True, NOW + timedelta(minutes=2))
    summary = lane.run_once(db, portfolio, NOW + timedelta(minutes=3))
    assert summary.get("halted") is None and summary["rolling_loss"] == 0
    assert len(portfolio.placed) == 1


def test_rolling_loss_warns_at_three_dollars_and_keeps_trading(db, monkeypatch):
    sent = []
    monkeypatch.setattr(lane.health_alerts, "send_alert", lambda m: sent.append(m) or True)
    seed_rows(db, [_past(1, -2.00, 40), _past(2, -1.20, 20)])
    seed_open(db, [decision()])
    portfolio = FakeLivePortfolio()
    summary = lane.run_once(db, portfolio, NOW)
    assert summary.get("halted") is None and len(portfolio.placed) == 1
    assert any(a["evidence"]["event"] == "rolling_warn" for a in alerts(db)) and len(sent) == 1


def test_brent_no_is_paused_live_from_both_rules():
    from datetime import datetime, timezone
    at = lambda h: datetime(2026, 12, 29, h + 5, 0, tzinfo=timezone.utc)   # h ET
    assert not lane.wanted("KXBRENT15M", "trend", "no", at(8))
    assert not lane.wanted("KXBRENT15M", "side50", "no", at(14))
    assert lane.wanted("KXBRENT15M", "trend", "yes", at(2))


def test_brent_yes_only_live_from_either_rule_any_hour(monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(lane, "PAUSED_SERIES", _LIVE_PAUSED_SERIES)
    monkeypatch.setattr(lane, "YES_ANY_RULE_SERIES", _LIVE_YES_ANY_RULE)
    at = lambda h: datetime(2026, 12, 29, 5, 0, tzinfo=timezone.utc) + timedelta(hours=h)   # h ET
    for h in (2, 8, 14, 20):
        assert lane.wanted("KXBRENT15M", "trend", "yes", at(h))
        assert lane.wanted("KXBRENT15M", "side50", "yes", at(h))
    assert not lane.wanted("KXBRENT15M", "side50", "no", at(20))
    assert {"KXGOLD15M", "KXWTI15M", "KXSILVER15M", "KXNATGAS15M"} <= lane.PAUSED_SERIES
    assert "KXBRENT15M" not in lane.PAUSED_SERIES


# The live config since Dec 28 is Brent YES only. The mechanics tests above still drive WTI, gold and
# the Brent schedule, so they run against the Dec 27 config; the test above checks the live one.
_LIVE_PAUSED_SERIES = lane.PAUSED_SERIES
_LIVE_YES_ANY_RULE = lane.YES_ANY_RULE_SERIES


@pytest.fixture(autouse=True)
def _dec27_markets(monkeypatch):
    monkeypatch.setattr(lane, "PAUSED_SERIES", frozenset({"KXNATGAS15M", "KXSILVER15M"}))
    monkeypatch.setattr(lane, "YES_ANY_RULE_SERIES", frozenset({"KXWTI15M"}))


def test_exchange_floor_is_one_dollar_not_the_account_floor(db):
    portfolio = SplitBalancePortfolio(oil_usd=4.95)   # Brent's exchange, Dec 29
    seed_open(db, [decision(series=BRENT)])
    lane.run_once(db, portfolio, NOW)
    assert len(portfolio.placed) == 1
