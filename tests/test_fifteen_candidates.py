"""The v4 shadow family (prereg 2026-11-14, revised 2026-11-13): each
candidate trades only inside its stated entry minutes at its stated
bar, the paired baseline is the live gate's minute-5 row, fresh means
window_open >= PREREG_AT, late dials are fill-checked against the
minute tape, and the house promotion criterion / stopping rule decide
eligibility and the kill."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tradehub import fifteen_candidates as fc

AFTER = "2026-11-15T15:00:00Z"  # window opens after PREREG_AT (2026-11-14)
BEFORE = "2026-11-13T15:00:00Z"


def row(target="KXNATGAS15M-1", *, series="KXNATGAS15M", close=AFTER,
        offset=5, edge=0.15, pnl=0.10, outcome=1, side="yes", cost=0.50):
    return {"series": series, "target": target, "close_time": close,
            "offset_min": offset, "edge_net": edge, "side": side,
            "side_cost": cost, "pnl": pnl, "outcome": outcome}


def fills_for(r, *, yes=100.0, no=100.0):
    return {(r["series"], r["close_time"], r["offset_min"]):
            {"yes": yes, "no": no}}


def test_edge20_trades_minute_5_only():
    rows = [row(offset=3, edge=0.30, pnl=0.99),   # a bigger earlier edge: not its minute
            row(offset=5, edge=0.21, pnl=0.10)]
    result = fc.evaluate(rows, "v4-edge20-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["trades"] == 1
    assert result["net_per_contract"] == 0.10


def test_baseline_is_the_minute_5_row_not_the_earliest_trade():
    # A minute-1 trade exists and the candidate (late window, filled via
    # a generous tape) takes a minute-12 trade; the live gate never
    # traded (no minute-5 row), so the pair is against 0, not minute 1.
    late = row(offset=12, edge=0.15, pnl=0.20)
    rows = [row(offset=1, edge=0.30, pnl=-0.90), late]
    result = fc.evaluate(rows, "v4-late-window-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC),
                         fills=fills_for(late))
    assert result["trades"] == 1 and result["paired_windows"] == 1
    assert result["net_per_contract"] == 0.20


def test_late_window_takes_the_earliest_of_11_to_13_only():
    rows = [row(offset=10, edge=0.15, pnl=0.99),
            row(offset=13, edge=0.15, pnl=0.30),
            row(offset=11, edge=0.15, pnl=0.20),
            row(offset=14, edge=0.15, pnl=0.99)]
    picked = fc.candidate_trade(rows, fc.CANDIDATES["v4-late-window-shadow"],
                                "KXNATGAS15M")
    assert picked["offset_min"] == 11


def test_per_commodity_dials():
    c = fc.CANDIDATES["v4-per-commodity-shadow"]
    gas = fc.candidate_trade(
        [row(offset=12, edge=0.30, pnl=0.99),
         row(offset=5, edge=0.15, pnl=0.10)], c, "KXNATGAS15M")
    assert gas["offset_min"] == 5  # late timing hurts gas: minute 5 only
    copper_thin = [row(series="KXCOPPER15M", offset=12, edge=0.15, pnl=0.10)]
    assert fc.candidate_trade(copper_thin, c, "KXCOPPER15M") is None
    copper_big = [row(series="KXCOPPER15M", offset=12, edge=0.22, pnl=0.10)]
    assert fc.candidate_trade(copper_big, c, "KXCOPPER15M") is not None
    gold = [row(series="KXGOLD15M", offset=5, edge=0.30, pnl=0.10)]
    assert fc.candidate_trade(gold, c, "KXGOLD15M") is None


def test_no_gold_is_the_live_minute_without_gold():
    c = fc.CANDIDATES["v4-no-gold-shadow"]
    assert fc.candidate_trade([row(offset=5, edge=0.15)], c, "KXNATGAS15M")
    assert fc.candidate_trade(
        [row(series="KXGOLD15M", offset=5, edge=0.15)], c, "KXGOLD15M") is None
    assert fc.candidate_trade([row(offset=6, edge=0.15)], c, "KXNATGAS15M") is None


def test_fresh_means_window_open_at_prereg():
    # Closes 10 minutes after PREREG_AT but opens 5 minutes before it:
    # not fresh under the blend's convention.
    edge = "2026-11-14T00:10:00Z"
    rows = [row("W-edge", close=edge, offset=5, edge=0.25, pnl=0.50)]
    result = fc.evaluate(rows, "v4-edge20-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["windows"] == 0 and result["trades"] == 0
    exact = "2026-11-14T00:15:00Z"  # opens exactly at PREREG_AT: fresh
    rows = [row("W-exact", close=exact, offset=5, edge=0.25, pnl=0.50)]
    result = fc.evaluate(rows, "v4-edge20-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["trades"] == 1


def test_evaluate_counts_only_settled_fresh_windows():
    rows = [
        row("W-old", close=BEFORE, pnl=9.9),              # pre-prereg: out
        row("W-open", outcome=None, pnl=None),            # unsettled: out
        row("W-1", offset=5, edge=0.25, pnl=0.20),        # edge20 trades
        row("W-2", offset=5, edge=0.15, pnl=-0.40),       # under its bar
    ]
    result = fc.evaluate(rows, "v4-edge20-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["windows"] == 2
    assert result["trades"] == 1
    assert result["net_per_contract"] == 0.20
    assert result["paired_windows"] == 2  # W-2 pairs its sit-out vs the gate
    assert not result["eligible"] and not result["killed"]


def test_fill_rule_counts_only_measured_deep_enough_trades():
    late = row(offset=12, edge=0.15, pnl=0.20, cost=0.50)
    now = datetime(2026, 11, 20, tzinfo=UTC)
    # demo needs max(1, floor(500*0.01/0.50)) = 10 contracts at 0.50
    deep = fc.evaluate([late], "v4-late-window-shadow", now=now,
                       fills=fills_for(late, yes=10.0))
    assert deep["trades"] == 1 and deep["fill_short"] == 0
    thin = fc.evaluate([late], "v4-late-window-shadow", now=now,
                       fills=fills_for(late, yes=9.0))
    assert thin["trades"] == 0 and thin["fill_short"] == 1
    unknown = fc.evaluate([late], "v4-late-window-shadow", now=now, fills={})
    assert unknown["trades"] == 0 and unknown["fill_unknown"] == 1
    assert unknown["paired_windows"] == 0  # unmeasured: window leaves scoring


def _many_good_trades(days=3, per_day=40):
    rows = []
    for d in range(days):
        close = (fc.PREREG_AT + timedelta(days=d + 1)).strftime(
            "%Y-%m-%dT15:00:00Z")
        for i in range(per_day):
            rows.append(row(f"W-{d}-{i}", close=close, offset=5,
                            edge=0.25, pnl=0.12))
    return rows


def test_a_candidate_identical_to_the_gate_never_clears_the_paired_leg():
    # no-gold on a gold-free record takes exactly the gate's minute-5
    # trades: every paired delta is 0, so low95 is 0 -- never eligible.
    result = fc.evaluate(_many_good_trades(), "v4-no-gold-shadow",
                         now=fc.PREREG_AT + timedelta(days=10))
    assert result["trades"] == 120 and result["paired_low95"] == 0.0
    assert not result["eligible"]


def test_eligible_when_the_frozen_bar_clears():
    # The gate takes minute 5 and loses; the late window sits it out
    # and takes the moderate late trade instead (fills measured deep).
    rows = []
    fills = {}
    for d in range(3):
        close = (fc.PREREG_AT + timedelta(days=d + 1)).strftime(
            "%Y-%m-%dT15:00:00Z")
        for i in range(40):
            target = f"W-{d}-{i}"
            rows.append(row(target, close=close, offset=5, edge=0.30,
                            pnl=-0.50))
            late = row(target, close=close, offset=12, edge=0.15, pnl=0.12)
            rows.append(late)
            fills.update(fills_for(late))
    result = fc.evaluate(rows, "v4-late-window-shadow",
                         now=fc.PREREG_AT + timedelta(days=10), fills=fills)
    assert result["trades"] == 120
    assert result["eligible"] and not result["killed"]


def test_the_old_stop_still_holds_for_the_killed_ones_and_the_band_for_the_rest():
    late = fc.PREREG_AT + timedelta(days=61)
    few = [row("W-1", pnl=-0.05, edge=0.25)]
    by_days = fc.evaluate(few, "v4-no-gold-shadow", now=late)
    assert by_days["killed"] and not by_days["eligible"]
    rows = [row(f"W-{i}", offset=5, edge=0.25, pnl=-0.05) for i in range(300)]
    assert fc.evaluate(rows, "v4-no-gold-shadow", now=fc.PREREG_AT + timedelta(days=10))["killed"]
    # On the band, neither 60 days nor 300 trades ends a test.
    for version in ("v4-edge20-shadow", "v4-side50-shadow", "v4-spread3-shadow"):
        assert fc.CANDIDATES[version].band_family == 47
        assert not fc.evaluate(few, version, now=late)["killed"]
    assert not fc.evaluate(rows, "v4-edge20-shadow", now=late)["killed"]
    # Ten steady losing days from Dec 3 do.
    losing = []
    for d in range(10):
        close = (datetime(2026, 12, 3, 15, tzinfo=UTC) + timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ")
        losing += [row(f"L-{d}-{i}", close=close, offset=5, edge=0.25, pnl=-0.2) for i in range(40)]
    dropped = fc.evaluate(losing, "v4-edge20-shadow", now=late)
    assert dropped["killed"] and dropped["band"]["verdict"] == "drop"


def test_per_series_breakdown_is_reported():
    rows = [row("W-gas", offset=5, edge=0.15, pnl=0.10),
            row("W-wti", series="KXWTI15M", offset=5, edge=0.15, pnl=-0.05)]
    result = fc.evaluate(rows, "v4-no-gold-shadow",
                         now=datetime(2026, 11, 20, tzinfo=UTC))
    assert result["by_series"]["KXNATGAS15M"]["trades"] == 1
    assert result["by_series"]["KXWTI15M"]["net_per_contract"] == -0.05


# -- the scorer: stable pagination and the terminal kill --------------------

class _FakeStore:
    """Captures select_all calls; serves canned rows per table."""

    def __init__(self, canned):
        self.canned = canned
        self.calls = []

    def __call__(self, client, table, build, order, **_kw):
        self.calls.append((table, order))
        return list(self.canned.get(table, []))


@pytest.fixture()
def scorer(monkeypatch):
    from tradehub.scripts import fifteen_candidates_score as score
    monkeypatch.setattr(score, "get_client", lambda: object())
    monkeypatch.setattr(score, "fetch_ticks", lambda *a, **k: [])
    alerts = []
    monkeypatch.setattr(score, "write_gate_alert",
                        lambda client, **kw: alerts.append(kw) or True)
    return score, alerts


def test_scorer_pages_the_offset_read_in_a_stable_order(scorer, monkeypatch):
    score, _alerts = scorer
    fake = _FakeStore({})
    monkeypatch.setattr(score.store, "select_all", fake)
    score.main([])
    offset_orders = [order for table, order in fake.calls
                     if table == score.OFFSETS_TABLE]
    assert offset_orders == [("close_time", "series", "target", "offset_min")]


def test_a_killed_candidate_is_not_scored_again(scorer, monkeypatch, capsys):
    score, alerts = scorer
    canned = {score.ALERTS_TABLE: [
        {"evidence": {"version": "v4-edge20-shadow", "event": "killed"}}]}
    fake = _FakeStore(canned)
    monkeypatch.setattr(score.store, "select_all", fake)
    score.main([])
    report = json.loads(capsys.readouterr().out)
    edge = next(c for c in report["candidates"]
                if c["version"] == "v4-edge20-shadow")
    assert edge["killed"] is True and edge["scored"] is False
    assert alerts == []  # terminal: no later alert of any kind


@pytest.mark.parametrize("already,expected", [(True, []), (False, ["killed"])])
def test_an_announced_band_verdict_is_never_reversed(scorer, monkeypatch, already, expected):
    score, alerts = scorer
    version = next(v for v, c in fc.CANDIDATES.items() if c.band_family is not None)
    canned = {score.ALERTS_TABLE: [
        {"evidence": {"version": version, "event": "eligible"}}] if already else []}
    monkeypatch.setattr(score.store, "select_all", _FakeStore(canned))
    monkeypatch.setattr(score.fc, "RAW_SHADOWS", ())
    monkeypatch.setattr(score.fc, "evaluate", lambda rows, v, **k: {
        "version": v, "band": {"verdict": "drop"} if v == version else None,
        "eligible": False, "killed": v == version, "trades": 400,
        "net_per_contract": -0.05, "low95": -0.1, "paired_low95": -0.1,
        "days_run": 30})
    score.main([])
    assert [a["event"] for a in alerts] == expected


def test_table_shadows_are_announced_from_their_band_once(scorer, monkeypatch, capsys):
    score, alerts = scorer
    canned = {score.ALERTS_TABLE: [
        {"evidence": {"version": "v3-volregime-shadow", "event": "eligible"}},
        {"evidence": {"version": "v5-binance-gold-shadow", "event": "killed"}},
        {"evidence": {"version": "oil-big-gap-v1", "event": "killed"}}]}
    monkeypatch.setattr(score.store, "select_all", _FakeStore(canned))
    ev = {"band": {"verdict": "promote", "trades_at": 400, "family": 47}, "trades": 400,
          "net_per_contract": 0.2, "low95": 0.1, "paired_low95": 0.1}
    monkeypatch.setattr(score.fifteen_blend, "_evaluate", lambda _c: ev)
    monkeypatch.setattr(score.fifteen_volregime, "_evaluate",
                        lambda _c: {**ev, "band": {"verdict": "drop", "trades_at": 400, "family": 47}})
    monkeypatch.setattr(score.fifteen_binance, "_evaluate", lambda _c: 1 / 0)  # dropped: never read again
    score.main([])
    assert [(a["version"], a["event"]) for a in alerts] == [("v2-blend-shadow", "eligible")]
    report = {c["version"]: c for c in json.loads(capsys.readouterr().out)["candidates"]}
    assert report["oil-big-gap-v1"] == {"version": "oil-big-gap-v1", "killed": True, "scored": False}


def test_silver_late_trades_silver_only_from_its_prereg():
    from datetime import UTC, datetime

    from tradehub import fifteen_candidates as fc
    c = fc.CANDIDATES["v8-silver-late-shadow"]
    assert c.dial_for(fc.SILVER) == fc._LATE
    assert all(c.dial_for(s) is None for s in (fc.WTI, fc.BRENT, fc.GOLD, fc.NATGAS, fc.COPPER))
    assert c.prereg_at == datetime(2026, 12, 9, 1, tzinfo=UTC)
    assert c.band_family == fc.BOARD_FAMILY


def test_favourites_trade_oil_sides_costing_50c_or_more():
    from datetime import UTC, datetime

    from tradehub import fifteen_candidates as fc
    c = fc.CANDIDATES["v9-favourites-shadow"]
    assert all(c.dial_for(s) is None for s in (fc.SILVER, fc.GOLD, fc.NATGAS, fc.COPPER))
    assert c.prereg_at == datetime(2026, 12, 10, tzinfo=UTC)
    assert c.band_family == fc.BOARD_FAMILY
    row = lambda cost: {"offset_min": fc.LIVE_MINUTE, "side": "no", "side_cost": cost, "prob_up": 0.2,
                        "edge_net": 0.15, "outcome": 0, "pnl": 1 - cost}
    for s in (fc.WTI, fc.BRENT):
        assert fc.candidate_trade([row(0.55)], c, s)["side_cost"] == 0.55
        assert fc.candidate_trade([row(0.50)], c, s) is not None
        assert fc.candidate_trade([row(0.45)], c, s) is None       # long shot refused
        assert fc.candidate_trade([{**row(0.6), "side_cost": None}], c, s) is None


def test_silver_cheap_yes_buys_no_when_yes_is_a_long_shot():
    from datetime import UTC, datetime

    from tradehub import fifteen_candidates as fc
    c = fc.CANDIDATES["v10-silver-cheap-yes-shadow"]
    assert all(c.dial_for(s) is None for s in (fc.WTI, fc.BRENT, fc.GOLD, fc.NATGAS, fc.COPPER))
    assert c.prereg_at == datetime(2027, 1, 1, 3, tzinfo=UTC) and c.band_family == fc.BOARD_FAMILY
    # No model trade needed: side is None on the raw row, the price alone decides.
    row = lambda k, bid, ask, out=0: {"offset_min": k, "side": None, "yes_bid": bid, "yes_ask": ask,
                                      "outcome": out, "pnl": None, "edge_net": None}
    t = fc.candidate_trade([row(1, 0.05, 0.06), row(3, 0.06, 0.07), row(4, 0.02, 0.03)], c, fc.SILVER)
    assert t["offset_min"] == 3 and t["side"] == "no" and t["side_cost"] == 0.94   # minute 1 is outside 2-5
    assert 0.05 < t["pnl"] < 0.06                                                  # 6c minus ~0.4c fee
    assert fc.candidate_trade([row(3, 0.06, 0.07, out=1)], c, fc.SILVER)["pnl"] < -0.9
    assert fc.candidate_trade([row(3, 0.10, 0.12)], c, fc.SILVER) is None          # mid 11c
    assert fc.candidate_trade([row(6, 0.05, 0.06)], c, fc.SILVER) is None          # too late
    assert fc.candidate_trade([row(3, 0.0, 0.02)], c, fc.SILVER) is None           # no bid to sell into
