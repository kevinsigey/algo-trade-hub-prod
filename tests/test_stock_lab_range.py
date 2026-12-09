import pandas as pd
import pytest

from tradehub.stock_lab.range import cone, live_excess, range_status


def _curve(idea, bench, start="2020-01-01", every=5):
    days = pd.bdate_range(start, periods=len(idea) * every)[::every]
    return [{"t": d.strftime("%Y-%m-%d"), "idea": i, "benchmark": b} for d, i, b in zip(days, idea, bench)]


def _cone(p5, p50, p95):
    return [{"k": k, "p5": p5, "p50": p50, "p95": p95} for k in range(1, 61)]


def test_cone_flat_curve_is_zero_width():
    c = cone(_curve([0.0] * 40, [0.0] * 40))
    assert len(c) == 60 and all(p["p5"] == p["p95"] == 0 for p in c)


def test_cone_too_short_is_empty():
    assert cone(_curve([1, 2], [1, 2])) == []


def test_cone_steady_outperformance_is_positive():
    # idea compounds 1% a point faster than its benchmark: every window has positive excess
    idea = [((1.02 ** i) - 1) * 100 for i in range(50)]
    bench = [((1.01 ** i) - 1) * 100 for i in range(50)]
    c = cone(_curve(idea, bench))
    assert c[0]["p5"] > 0 and c[59]["p50"] > c[19]["p50"] > c[4]["p50"]


def test_status_on_track():
    assert range_status([0.5] * 5, _cone(-1, 0, 1))["status"] == "on_track"


def test_status_lagging_nine_days_under():
    assert range_status([-2] * 9, _cone(-1, 0, 1)) == {"status": "lagging", "under_days": 9, "k": 9, "pct": -2}


def test_status_broken_ten_days_under():
    assert range_status([0.2] + [-2] * 10, _cone(-1, 0, 1))["status"] == "broken"


def test_status_no_live_days():
    assert range_status([], _cone(-1, 0, 1))["status"] == "waiting"


def test_status_no_cone_is_pending():
    assert range_status([0.1], [])["status"] == "pending"


def test_live_excess_compounds():
    rows = [{"day": "d1", "ret": 0.01, "bench": 0.0}, {"day": "d2", "ret": 0.01, "bench": 0.01}]
    assert live_excess(rows) == pytest.approx([1.0, 1.0])


def test_status_past_sixty_uses_trailing_window():
    live = [-5.0] * 10 + [-5.0] * 60  # deep hole early, level since: trailing 60-day excess is 0
    got = range_status(live, _cone(-1, 0, 1))
    assert got["status"] == "on_track" and got["k"] == 70 and got["pct"] == pytest.approx(0.0)


def test_cone_spread_scales_with_square_root_of_time():
    # Points 9 trading days apart; excess cycles +2%, 0, -2% per point. At k=9 one point is one window
    # (spread ~ +/-2%); at k=1 the spread is sqrt(1/9) of that, not 1/9 (review, 2026-12-08).
    idea, bench, level = [], [], 1.0
    for i in range(80):
        idea.append((level - 1) * 100)
        bench.append(0.0)
        level *= (1.02, 1.0, 1 / 1.02)[i % 3]
    c = cone(_curve(idea, bench, every=9))
    assert c[8]["p95"] == pytest.approx(2.0, abs=0.05)
    assert c[0]["p95"] == pytest.approx(c[8]["p95"] / 3, abs=0.05)
    assert c[0]["p5"] == pytest.approx(c[8]["p5"] / 3, abs=0.05)
