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
