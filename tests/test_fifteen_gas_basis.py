"""#633: the two gas-basis candidates (v6-gas-basis-shadow, v6-gas-move-gate-shadow)."""
import math
from statistics import NormalDist

from tradehub import fifteen_candidates as fc

N = NormalDist()


def _row(prob_up, offset=5, bid=0.40, ask=0.45, outcome=1, **kw):
    return {"series": fc.NATGAS, "target": "kalshi:G", "close_time": "2026-12-02T15:15:00+00:00",
            "offset_min": offset, "prob_up": prob_up, "yes_bid": bid, "yes_ask": ask,
            "outcome": outcome, "side": "yes", "side_cost": ask, "edge_net": 0.2, "pnl": 0.5, **kw}


def test_z_round_trips_through_prob_up():
    z, t = fc._z_and_t(_row(N.cdf(1.3)))
    assert math.isclose(z, 1.3, abs_tol=1e-9) and t == 10
    assert fc._z_and_t(_row(1.0))[0] < 5  # clipped, never infinite
    assert fc._z_and_t(_row(0.5, offset=15))[1] == 1.0  # floored at MIN_REMAINING


def test_basis_prob_is_never_more_confident():
    for p in (0.01, 0.2, 0.45, 0.5, 0.55, 0.8, 0.99):
        q = fc.basis_prob(_row(p))
        assert abs(q - 0.5) <= abs(p - 0.5) + 1e-12
        assert (q - 0.5) * (p - 0.5) >= 0  # same direction


def test_basis_row_repicks_and_rescores_from_its_own_quote():
    # prob 0.57 at 45c clears 10c at the raw model, but not once the basis is priced in
    raw = _row(0.57)
    assert fc.basis_prob(raw) < 0.57
    from tradehub import oil_fifteen_rule as rule
    assert rule.pick_net(0.57, yes_ask=0.45, yes_bid=0.40) is not None
    assert fc.gas_basis_row(raw) is None
    strong = fc.gas_basis_row(_row(0.95, outcome=0))
    assert strong["side"] == "yes" and strong["side_cost"] == 0.45
    assert strong["pnl"] < 0 and strong["edge_net"] >= 0.10


def test_move_gate_threshold():
    t = 10
    edge = 0.5 / math.sqrt(t / 15)  # |z| exactly at the half-SD gate
    assert fc.gas_move_gate_row(_row(N.cdf(edge + 1e-6))) is not None
    assert fc.gas_move_gate_row(_row(N.cdf(-(edge + 1e-6)))) is not None
    assert fc.gas_move_gate_row(_row(N.cdf(edge - 1e-3))) is None


def test_missing_fields_do_not_trade():
    assert fc.gas_basis_row(_row(None)) is None
    assert fc.gas_basis_row(_row(0.95, bid=None)) is None
    assert fc.gas_basis_row(_row(0.95, outcome=None)) is None
    assert fc.gas_move_gate_row(_row(None)) is None


def test_candidates_trade_gas_at_minute_5_only():
    for v in ("v6-gas-basis-shadow", "v6-gas-move-gate-shadow"):
        c = fc.CANDIDATES[v]
        assert c.dial_for(fc.WTI) is None and c.dial_for(fc.NATGAS).minutes == (5, 5)
        rows = [_row(0.99, offset=3), _row(0.99, offset=5)]
        assert fc.candidate_trade(rows, c, fc.NATGAS)["offset_min"] == 5


def _band_rows(pnl, n, version_offset_days=0):
    from datetime import timedelta
    from tradehub import fifteen_candidates as fc
    out = []
    for i in range(n):
        close = fc.GAS_PREREG_AT + timedelta(days=version_offset_days + i // 40, minutes=30 + 15 * (i % 40))
        out.append({"series": fc.NATGAS, "target": f"t{i}", "close_time": close.isoformat(), "offset_min": 5,
                    "prob_up": 0.95, "yes_bid": 0.5, "yes_ask": 0.52, "side": "yes", "side_cost": 0.52,
                    "edge_net": 0.3, "outcome": 1, "pnl": pnl})
    return out


def test_gas_candidates_are_judged_on_the_band_not_the_old_stop():
    from datetime import timedelta
    from tradehub import fifteen_candidates as fc
    late = fc.GAS_PREREG_AT + timedelta(days=90)  # past the old 60-day kill
    v = "v6-gas-move-gate-shadow"
    thin = fc.evaluate(_band_rows(0.05, 160), v, now=late)
    assert not thin["eligible"] and not thin["killed"] and thin["band"]["verdict"] == "inconclusive"
    assert fc.evaluate(_band_rows(0.2, 400), v, now=late)["eligible"]
    assert fc.evaluate(_band_rows(-0.2, 400), v, now=late)["killed"]
    # The verdict sticks when later trades turn.
    assert fc.evaluate(_band_rows(0.2, 400) + [dict(r, target="x" + r["target"])
                       for r in _band_rows(-0.5, 400, 10)], v, now=late)["eligible"]
    # The ones their old rule already killed stay on it.
    assert fc.CANDIDATES["v4-no-gold-shadow"].band_family is None
    assert fc.CANDIDATES["v7-side50-late-shadow"].band_family == 47


def test_board_uses_the_gas_tests_own_family():
    from datetime import timedelta
    from tradehub import fifteen_board as fb, fifteen_candidates as fc
    trades = [{"target": f"t{i}", "side": "yes", "cost": 0.5, "pnl": 0.1 if i % 2 else -0.05,
               "frozen_at": (fc.GAS_PREREG_AT + timedelta(days=i % 8, minutes=i)).isoformat()} for i in range(80)]
    ms = [fb.model_row(v, v, fc.NATGAS, trades, {}, fill_short=0, needed=100)
          for v in ("v6-gas-move-gate-shadow", "v4-no-gold-shadow", "a", "b")]
    assert [m["band_rule"] for m in ms] == [True, False, False, False]
    fb.attach_edges([{"series": fc.NATGAS, "commodity": "Gas", "models": ms}])
    assert [m["edge"]["family"] for m in ms] == [2, 4, 4, 4]
