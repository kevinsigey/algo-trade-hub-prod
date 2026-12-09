"""Per-holding weights on an idea (Kevin, 2026-12-08): thesis buckets like the T13 core hold unequal sizes,
and a test must grade the portfolio actually held, not an equal-weight stand-in."""
import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from tradehub.workshop import engine
from tradehub.workshop.spec import IdeaSpec


def _spec(**over):
    base = dict(title="Weighted core", hold=["AAA", "BBB"], claim="beats_benchmark", benchmark="SPY",
                start="2020-01-02")
    return IdeaSpec(**{**base, **over})


def _closes():
    idx = pd.bdate_range("2020-01-02", periods=30)
    return pd.DataFrame({"AAA": np.linspace(100, 130, 30), "BBB": np.full(30, 50.0),
                         "SPY": np.linspace(300, 310, 30)}, index=idx)


def test_weights_normalise_and_default_to_equal():
    assert _spec().hold_weights() == {"AAA": 0.5, "BBB": 0.5}
    assert _spec(weights={"AAA": 3, "BBB": 1}).hold_weights() == {"AAA": 0.75, "BBB": 0.25}


@pytest.mark.parametrize("bad", [{"AAA": 1}, {"AAA": 1, "BBB": 1, "CCC": 1}, {"AAA": 1, "BBB": 0}])
def test_weights_must_cover_every_holding_with_a_positive_size(bad):
    with pytest.raises(ValidationError):
        _spec(weights=bad)


def test_weights_are_for_long_only_ideas():
    with pytest.raises(ValidationError):
        _spec(short=["CCC"], weights={"AAA": 1, "BBB": 1})


def test_backtest_return_uses_the_weights():
    closes = _closes()
    _, _, held, *_ = engine._legs(_spec(weights={"AAA": 3, "BBB": 1}), closes, {})
    rets = closes.pct_change().iloc[1:]
    assert held == pytest.approx((0.75 * rets["AAA"]).to_numpy())


def test_target_today_holds_the_weights():
    assert engine.target_today(_spec(weights={"AAA": 3, "BBB": 1}), _closes(), {}) == pytest.approx(
        {"AAA": 0.75, "BBB": 0.25})


def test_gate_sizes_the_largest_position():
    frame = pd.DataFrame({"ret": [0.0], "bench": [0.0], "spy": [0.0], "on": [True]},
                         index=[pd.Timestamp("2030-01-02")])
    # 40% of the book: equal halves are 20% each, a 90/10 split puts 36% in one name.
    eq = engine.gate_check(_spec(), frame, pd.Timestamp("2029-12-31").date(), 40)
    w = engine.gate_check(_spec(weights={"AAA": 9, "BBB": 1}), frame, pd.Timestamp("2029-12-31").date(), 40)
    assert engine.MAX_POSITION_PCT == 25
    assert eq["size_ok"] is True and w["size_ok"] is False
    assert "36%" in w["reasons"][-1] or any("36%" in r for r in w["reasons"])


def test_gate_sizes_a_shorts_only_idea_by_equal_shares():
    frame = pd.DataFrame({"ret": [0.0], "bench": [0.0], "spy": [0.0], "on": [True]},
                         index=[pd.Timestamp("2030-01-02")])
    g = engine.gate_check(_spec(hold=[], short=["AAA", "BBB"]), frame, pd.Timestamp("2029-12-31").date(), 60)
    assert g["size_ok"] is False  # 30% each
