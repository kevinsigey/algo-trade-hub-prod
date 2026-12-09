"""Plan task 8: band parameters per kind; the 15-minute defaults stay exactly as they were."""
import pytest

from tradehub import edge_stats as e


def test_band_defaults_unchanged():
    # Recorded from the code before the change (2026-12-08).
    assert e.band(200, 0.05, 200 * 0.47 ** 2) == pytest.approx((-0.053493308260517944, 0.15349330826051794), abs=1e-12)
    assert e.band(500, 0.05, 500 * 0.2 ** 2, 0.01) == pytest.approx((0.015211549972697316, 0.08478845002730269), abs=1e-12)


def test_band_plan_sd_scales():
    # A kind whose trades are half as noisy: same data, a band tuned to plan_sd=0.235 is tighter at PLAN_N.
    v = e.PLAN_N * 0.235 ** 2
    wide = e.band(e.PLAN_N, 0.05, v)
    tight = e.band(e.PLAN_N, 0.05, v, plan_sd=0.235)
    assert tight[1] - tight[0] < wide[1] - wide[0]


def test_first_verdict_reads_the_kind_bar():
    # 10 days of +1.0 per trade with small noise: clears a 0.5 bar with plan_sd 1.0, not a 2.0 bar.
    items = [(f"2026-11-{d:02d}", x) for d in range(2, 13) for x in (0.9, 1.1) * 20]
    assert e.first_verdict(items, plan_sd=1.0, min_edge=0.5)[0] == "promote"
    assert e.first_verdict(items, plan_sd=1.0, min_edge=2.0)[0] == "drop"
