from tradehub import fifteen_candidates as fc
from tradehub import oil_fifteen_rule as rule


def _row(minute, **over):
    row = {"offset_min": minute, "series": fc.WTI, "target": "t", "close_time": "2026-12-02T15:15:00+00:00",
           "prob_up": 0.62, "yes_bid": 0.38, "yes_ask": 0.40, "side": "yes", "side_cost": 0.40,
           "edge_net": 0.15, "outcome": 1, "pnl": rule.pnl("yes", 0.40, 1)}
    row.update(over)
    return row


CAND = fc.CANDIDATES["v7-side50-late-shadow"]


def test_decides_at_five_and_pays_the_minute_six_ask():
    rows = [_row(5), _row(6, yes_bid=0.45, yes_ask=0.47, side=None, edge_net=None)]
    t = fc.candidate_trade(rows, CAND, fc.WTI)
    assert (t["offset_min"], t["side"], t["side_cost"]) == (6, "yes", 0.47)
    assert t["pnl"] == rule.pnl("yes", 0.47, 1)


def test_no_side_pays_one_minus_the_later_bid():
    rows = [_row(5, prob_up=0.30, side="no", side_cost=0.62, outcome=0),
            _row(6, yes_bid=0.30, yes_ask=0.33, side=None)]
    t = fc.candidate_trade(rows, CAND, fc.WTI)
    assert t["side_cost"] == 0.70 and t["pnl"] == rule.pnl("no", 0.70, 0)


def test_long_shot_or_missing_later_quote_is_no_trade():
    assert fc.candidate_trade([_row(5, prob_up=0.45), _row(6)], CAND, fc.WTI) is None  # side rated < 50%
    assert fc.candidate_trade([_row(5)], CAND, fc.WTI) is None                         # no minute-6 row
    assert fc.candidate_trade([_row(5), _row(6, yes_ask=None)], CAND, fc.WTI) is None
    assert fc.candidate_trade([_row(5), _row(6)], CAND, fc.NATGAS) is None             # oil only
