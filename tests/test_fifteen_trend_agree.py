"""oil-trend-agree-v1 (docs/superpowers/specs/2026-11-24-oil-trend-agree-v1-prereg.md):
the filter keeps only raw-rule decisions that agree with m15, it never
registers for gas or metals, and the grade pairs against the unfiltered rule."""

from datetime import UTC, datetime, timedelta

from tradehub import fifteen_candidates as fc

PREREG = datetime(2026, 11, 25, tzinfo=UTC)
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_filter_keeps_agreeing_and_drops_the_rest():
    assert fc.trend_skip_reason("yes", 101.0, 100.0) is None
    assert fc.trend_skip_reason("no", 99.0, 100.0) is None
    assert fc.trend_skip_reason("yes", 99.0, 100.0) == "disagrees"
    assert fc.trend_skip_reason("no", 101.0, 100.0) == "disagrees"
    assert fc.trend_skip_reason("yes", 100.0, 100.0) == "flat_m15"
    assert fc.trend_skip_reason("no", None, 100.0) == "no_m15"
    assert fc.trend_skip_reason("yes", 100.0, None) == "no_m15"


def test_fee_rounds_up_per_order():
    assert fc.fee_ceil(0.50) == 0.02   # 1.75c -> 2c
    assert fc.fee_ceil(0.10) == 0.01   # 0.63c -> 1c


def _fc(target, frozen_at, price, p=0.70, ask=0.50, bid=0.48):
    return {"target": target, "frozen_at": frozen_at, "probability": p,
            "payload": {"yes_ask": ask, "yes_bid": bid, "price": price}}


# 15:05Z = 10:05 ET, outside the halt; windows open 14:45 / 15:00 / 15:15 / 15:30.
ROWS = [
    _fc("prev", "2026-11-25T14:50:00+00:00", 70.0, p=0.5),          # no raw pick; supplies P_prev
    _fc("up", "2026-11-25T15:05:00+00:00", 70.5),                     # YES, m15 > 0: kept
    _fc("up", "2026-11-25T15:06:00+00:00", 60.0),                     # a later freeze is ignored
    _fc("down", "2026-11-25T15:20:00+00:00", 70.0),                   # YES, m15 < 0: dropped
    _fc("gap", "2026-11-25T15:50:00+00:00", 70.0),                    # no previous window: dropped
]
SETTLED = {"up": 1, "down": 0, "gap": 1}


def test_decisions_from_first_freezes():
    ds = {d["target"]: d for d in fc.trend_decisions(ROWS, SETTLED, fc.WTI, PREREG)}
    assert set(ds) == {"up", "down", "gap"}
    assert ds["up"]["action"] == "buy" and ds["up"]["p_now"] == 70.5
    assert ds["up"]["pnl"] == round(1 - 0.50 - 0.02, 4)
    assert ds["down"]["reason"] == "disagrees"
    assert ds["gap"]["reason"] == "no_m15"


def test_never_registers_for_gas_or_metals():
    assert set(fc.TREND_SERIES) == {fc.WTI, fc.BRENT}
    for series in (fc.NATGAS, fc.GOLD, fc.SILVER, fc.COPPER):
        assert fc.trend_decisions(ROWS, SETTLED, series, PREREG) == []
    assert fc.TREND_VERSION not in fc.CANDIDATES  # the demo lane reads CANDIDATES


def test_nothing_before_prereg():
    later = datetime(2026, 11, 26, tzinfo=UTC)
    assert fc.trend_decisions(ROWS, SETTLED, fc.WTI, later) == []


def test_grade_pairs_against_the_unfiltered_rule():
    def d(day, action, pnl):
        return {"close_time": f"2026-11-{day}T15:15:00+00:00", "action": action,
                "reason": None if action == "buy" else "disagrees", "pnl": pnl}
    # Kept trades earn; dropped ones lose -> filtered beats unfiltered.
    decisions = []
    for day in range(25, 30):
        decisions += [d(day, "buy", 0.30), d(day, "buy", 0.20), d(day, "skip", -0.50)]
    r = fc.trend_evaluate(decisions, now=NOW)
    assert r["trades"] == 10 and r["paired_windows"] == 15
    assert r["paired_low95"] > 0 and r["baseline"] == "the unfiltered raw oil rule"
    assert not r["eligible"]  # under 150 trades
    assert r["skips"] == {"disagrees": 5}
    # A dropped winner makes the paired gain negative.
    worse = [d(day, a, p) for day in range(25, 30)
             for a, p in (("buy", 0.10), ("skip", 0.50), ("skip", 0.40))]
    assert fc.trend_evaluate(worse, now=NOW)["paired_low95"] < 0


def _days(pnls, first, per_day=40):
    """Kept trades, `per_day` a day from `first`."""
    return [{"close_time": (first + timedelta(days=i // per_day, minutes=15 * (i % per_day))).isoformat(),
             "action": "buy", "reason": None, "pnl": p} for i, p in enumerate(pnls)]


def test_the_band_decides_from_dec_3_and_the_first_verdict_stands():
    dec = datetime(2026, 12, 3, 13, tzinfo=UTC)
    won, lost = fc.trend_evaluate(_days([0.2] * 400, dec), now=NOW), fc.trend_evaluate(_days([-0.2] * 400, dec), now=NOW)
    assert won["eligible"] and not won["killed"] and won["band"]["family"] == 47
    assert lost["killed"] and not lost["eligible"]
    turned = _days([0.2] * 400, dec) + _days([-0.5] * 400, dec + timedelta(days=10))
    assert fc.trend_evaluate(turned, now=NOW)["eligible"]
    # 400 winners before the rule existed decide nothing on their own days...
    early = _days([0.2] * 400, datetime(2026, 11, 20, 13, tzinfo=UTC))
    assert fc.trend_evaluate(early, now=NOW)["band"]["verdict"] == "inconclusive"
    # ...but they count towards the first day that is read.
    assert fc.trend_evaluate(early + _days([0.2] * 41, dec), now=NOW)["band"] == {
        "verdict": "promote", "trades_at": 440, "family": 47}
