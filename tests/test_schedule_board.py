import pytest
import gzip
import pytest
import json
from datetime import UTC, datetime

from tradehub.research import schedule_board as sb

WTI = "KXWTI15M-26DEC141200-00"


def t(day, block, combo, c, close, ns=0):
    return {"day": day, "block": block, "combo": combo, "c": c, "close": close, "ns": ns}



@pytest.fixture(autouse=True)
def _all_clean(monkeypatch, request):
    """Fixture decisions carry no lag tag; count them clean unless a test says otherwise."""
    if "laggy" not in request.node.name:
        monkeypatch.setattr(sb.s, "clean", lambda kind, t, d: True)


def test_seed_loads_and_frozen_matches_the_live_schedule():
    seed = sb.seed_trades()
    assert len(seed) > 900 and max(x["day"] for x in seed) < sb.FORWARD_FROM
    assert sb.frozen(None, None) == {0: {"trend-yes"}, 1: {"trend-no"}, 2: {"side50-no"}, 3: {"side50-yes"}}


def test_walk_forward_never_uses_the_day_it_trades():
    # Days 1-3: trend-yes wins in block 0. Day 4: trend-yes loses, side50-yes would win.
    # Adaptive must still pick trend-yes on day 4 (it can't see day 4's results).
    tr = [t(f"2026-12-0{d}", 0, "trend-yes", 10, f"d{d}w{w}") for d in (1, 2, 3) for w in range(10)]
    tr += [t("2026-12-04", 0, "trend-yes", -50, "x"), t("2026-12-04", 0, "side50-yes", 90, "y")]
    got = sb.walk(tr, sb.adaptive(None, 10))
    assert [x["c"] for x in got] == [-50]


def test_one_bet_per_window_keeps_the_first_decision():
    got = sb.one_per_window([t("d", 0, "a", 1, "w1", ns=2), t("d", 0, "b", 2, "w1", ns=1)])
    assert [x["combo"] for x in got] == ["b"]


def test_forward_trades_are_oil_only_and_from_the_live_day(tmp_path, monkeypatch):
    ns = 1797264000 * 10**9   # 2026-12-14 16:00 UTC, 11:00 ET: the morning block
    rec = lambda tk, side: {"ticker": tk, "side": side, "decided_ns": ns,
                             "sends": {"1.0": {"status": "bought", "ask": 0.4}}}
    for kind, rows in (("trend", [rec(WTI, "no"), rec("KXGOLD15M-26DEC141200-00", "no")]), ("side50", [])):
        (tmp_path / kind).mkdir()
        with gzip.open(tmp_path / kind / "2026-12-14T15.1.jsonl.gz", "wt") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    monkeypatch.setattr(sb.s, "fetch_results", lambda tickers, cache: {tk: "no" for tk in tickers})
    got = sb.forward_trades(tmp_path, tmp_path / "cache.json")
    assert [(x["combo"], x["block"], x["c"]) for x in got] == [("trend-no", 1, 60 - 100 * sb.s.rule.fee(0.4))]


def test_boosting_sits_out_until_it_has_enough_history_then_picks_a_subset():
    seed = sb.seed_trades()
    assert all("x" in t for t in seed)
    assert sb.boosting(seed[:100], [])(seed[100:200]) == []
    keep = sb.boosting(seed[:600], [])
    later = seed[600:]
    kept = keep(later)
    assert 0 < len(kept) < len(later) and all(t in later for t in kept)


def test_chasing_split_uses_zero_on_the_replay_and_the_earlier_forward_median_per_combo_after():
    def t(day, chase, block=0, combo="trend-yes"):
        return {"day": day, "chase": chase, "block": block, "combo": combo}
    seed = [t("2026-12-01", 0.5), t("2026-12-01", 0.0), t("2026-12-01", None), t("2026-12-01", 1, combo="trend-no")]
    skip, only = sb.frozen_by_chase(False)([], []), sb.frozen_by_chase(True)([], [])
    assert skip(seed) == [seed[1]] and only(seed) == [seed[0]]
    fwd = [t("2026-12-13", x) for x in (1.0, 2.0, 3.0)]
    assert sb.frozen_by_chase(False)([], [])(fwd) == []          # no earlier forward chases: sits out
    past = [t("2026-12-13", x) for x in (1.0, 2.0, 4.0)] + seed + [t("2026-12-13", 9, combo="trend-no")]
    # trend-yes forward median 2.0; the seed and other combos don't move it
    today = [t("2026-12-14", x) for x in (1.5, 2.0, 2.5)]
    assert sb.frozen_by_chase(False)(past, [])(today) == today[:2]
    assert sb.frozen_by_chase(True)(past, [])(today) == today[2:]


def test_the_chase_halves_show_the_frozen_picks_plus_their_skip():
    got = sb.picks_today(sb.frozen_by_chase(False), [], [])
    assert got["skips"] == ["chasing fills"] and got["00-06 ET"] == ["trend-yes"]
    assert sb.picks_today(sb.frozen_by_chase(True), [], [])["skips"] == ["all but chasing fills"]


def test_second_bet_in_a_window_only_when_its_edge_is_bigger():
    def t(ns, close, p, ask=0.5):
        return {"ns": ns, "close": close, "x": [p], "ask": ask}
    a, b, c, d = t(1, "w1", 0.6), t(2, "w1", 0.7), t(3, "w1", 0.9), t(4, "w2", 0.6)
    assert sb.bigger_edge_second([c, b, a, d]) == [a, b, d]      # max two a window
    assert sb.bigger_edge_second([t(1, "w", 0.7), t(2, "w", 0.6)]) == [t(1, "w", 0.7)]
    assert sb.bigger_edge_second([t(1, "w", 0.7), {"ns": 2, "close": "w"}]) == [t(1, "w", 0.7)]


def test_the_route_serves_the_board_and_reads_empty_without_it(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from tradehub.api import main

    monkeypatch.setattr(sb, "OUT", tmp_path / "schedule_board.json")
    assert TestClient(main.app).get("/api/oil/schedule-board").json() == {}
    sb.OUT.write_text(json.dumps({"policies": {"x": {}}}))
    assert TestClient(main.app).get("/api/oil/schedule-board").json() == {"policies": {"x": {}}}


def test_metals_rising_splits_first_metals_no_by_the_15_minute_move(tmp_path, monkeypatch):
    ns = int(datetime(2026, 12, 16, 20, tzinfo=UTC).timestamp() * 1e9)

    def d(t, side="no", m15=5.0, at=ns, ask=0.6):
        return {"ticker": t, "side": side, "m15_bp": m15, "decided_ns": at,
                "sends": {"1.0": {"status": "bought", "ask": ask}}}

    rows = {
        "side50": {"KXGOLD15M-26DEC161515-15": d("KXGOLD15M-26DEC161515-15", m15=4.0),          # rose: skipped
                   "KXSILVER15M-26DEC161515-15": d("KXSILVER15M-26DEC161515-15", m15=-3.0),     # fell: kept
                   "KXWTI15M-26DEC161515-15": d("KXWTI15M-26DEC161515-15"),                     # oil: ignored
                   "KXGOLD15M-26DEC161530-30": d("KXGOLD15M-26DEC161530-30", side="yes")},      # YES: ignored
        "trend": {"KXGOLD15M-26DEC161515-15": d("KXGOLD15M-26DEC161515-15", m15=-9.0, at=ns + 1),  # later: loses
                  "KXSILVER15M-26DEC161545-45": d("KXSILVER15M-26DEC161545-45", m15=None)},     # pre-prereg: unscored
    }
    monkeypatch.setattr(sb.s, "shadow_decisions", lambda root, kind, clean_only=False: rows[kind])
    monkeypatch.setattr(sb.s, "fetch_results", lambda ts, cache: {t: "no" for t in ts} | {"KXGOLD15M-26DEC161515-15": "yes"})
    out = sb.metals_rising(tmp_path, tmp_path / "r.json")
    assert out["all"]["n"] == 2
    assert out["skipped"]["n"] == 1 and out["skipped"]["cents"] < 0      # the rising gold NO lost
    assert out["kept"]["n"] == 1 and out["kept"]["cents"] > 0
    assert out["skipped_band"]["verdict"] == "inconclusive"


def test_new_markets_scores_each_rule_per_new_series(tmp_path, monkeypatch):
    ns = int(datetime(2026, 12, 16, 20, tzinfo=UTC).timestamp() * 1e9)

    def d(t, side="yes", ask=0.6, at=ns, status="bought"):
        return {"ticker": t, "side": side, "decided_ns": at, "sends": {"1.0": {"status": status, "ask": ask}}}

    rows = {
        "side50": {"KXINX15M-26DEC161515-15": d("KXINX15M-26DEC161515-15"),                    # won
                   "KXINX15M-26DEC161530-30": d("KXINX15M-26DEC161530-30", side="no"),         # lost
                   "KXWTI15M-26DEC161515-15": d("KXWTI15M-26DEC161515-15"),                    # oil: not here
                   "KXUSDJPY15M-26DEC161515-15": d("KXUSDJPY15M-26DEC161515-15", status="skipped")},
        "trend": {"KXPLATINUM15M-26DEC161515-15": d("KXPLATINUM15M-26DEC161515-15", side="no")},
    }
    monkeypatch.setattr(sb.s, "shadow_decisions", lambda root, kind, clean_only=False: rows[kind])
    monkeypatch.setattr(sb.s, "fetch_results", lambda ts, cache: {t: "yes" for t in ts})
    out = sb.new_markets(tmp_path, tmp_path / "r.json")
    by = {m["series"]: m for m in out["markets"]}
    assert by["KXINX15M"]["side50"]["n"] == 2 and by["KXINX15M"]["trend"]["n"] == 0
    assert by["KXUSDJPY15M"]["side50"]["n"] == 0                      # not bought at 1 s
    assert by["KXPLATINUM15M"]["trend"]["n"] == 1 and by["KXPLATINUM15M"]["trend"]["cents"] < 0
    assert "band" in by["KXINX15M"]["side50"]


def test_loss_study_tests_split_the_lanes_first_decisions_four_ways(tmp_path, monkeypatch):
    ns = int(datetime(2026, 12, 23, 20, tzinfo=UTC).timestamp() * 1e9)   # 15:00 ET: WTI YES, metals NO
    monkeypatch.setattr(sb, "PAUSED_SERIES", frozenset({"KXNATGAS15M"}))   # silver paused live since Dec 28

    def d(t, side, hl10, ask=0.40, p=0.60, bid=0.38, yask=0.40, kc=0.0, at=ns):
        return {"ticker": t, "side": side, "p": p, "cost": ask, "hl_10s_bp": hl10, "yes_bid": bid,
                "yes_ask": yask, "k_chase60_c": kc, "decided_ns": at,
                "sends": {"1.0": {"status": "bought", "ask": ask}}}

    wti, gold, old = "KXWTI15M-26DEC231515-15", "KXSILVER15M-26DEC231515-15", "KXWTI15M-26DEC221515-15"
    rows = {
        "side50": {wti: d(wti, "yes", 3.0, kc=4.0),                          # gated, chased, wins
                   gold: d(gold, "no", 0.5, ask=0.55, p=0.30, bid=0.44, yask=0.46),   # not gated, mid-price, loses
                   "KXWTI15M-26DEC231530-30": d("KXWTI15M-26DEC231530-30", "no", 9.0),  # WTI NO: not live-eligible
                   old: d(old, "yes", 5.0, at=ns - 86_400 * 10**9)},          # before the prereg day
        "trend": {wti: d(wti, "yes", None, at=ns + 1)},                     # later decision, same window: ignored
    }
    monkeypatch.setattr(sb.s, "shadow_decisions", lambda root, kind, clean_only=False: rows[kind])
    monkeypatch.setattr(sb.s, "fetch_results", lambda ts, cache: {wti: "yes", gold: "yes", old: "yes"})
    out = sb.loss_study_tests(tmp_path, tmp_path / "r.json")
    assert out["all"]["n"] == 2
    assert out["gated"]["n"] == 1 and out["gated"]["cents"] > 0
    assert out["not_gated"]["n"] == 1 and out["not_gated"]["cents"] < 0
    assert out["k_chase"]["n"] == 1 and out["k_no_chase"]["n"] == 1
    assert out["mid_price"]["n"] == 1 and out["other_price"]["n"] == 1
    # calibrated: WTI p 0.60 vs mid 0.39 -> 0.495, minus 0.40 and the fee: under 10c, dropped
    assert out["calibrated_dropped"]["n"] == 2 and "calibrated" not in out


def test_calibrated_keep_needs_ten_cents_after_halving_the_gap_to_the_mid():
    base = {"side": "yes", "p": 0.80, "cost": 0.40, "yes_bid": 0.38, "yes_ask": 0.40}   # mid 0.39 -> 0.595
    assert sb.calibrated_keep(base) is True
    assert sb.calibrated_keep({**base, "p": 0.62}) is False
    assert sb.calibrated_keep({**base, "yes_bid": None}) is None


def test_forward_trades_drop_laggy_decisions(tmp_path, monkeypatch):
    ns = 1797264000 * 10**9
    rec = lambda lag: {"ticker": WTI, "side": "no", "decided_ns": ns, "k_lag_ms": lag,
                       "sends": {"1.0": {"status": "bought", "ask": 0.4}}}
    for kind, rows in (("trend", [rec(4000.0)]), ("side50", [rec(30.0)])):
        (tmp_path / kind).mkdir()
        with gzip.open(tmp_path / kind / "2026-12-14T15.1.jsonl.gz", "wt") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    monkeypatch.setattr(sb.s, "fetch_results", lambda tickers, cache: {tk: "no" for tk in tickers})
    assert [x["combo"] for x in sb.forward_trades(tmp_path, tmp_path / "cache.json")] == ["side50-no"]
