"""Tests for the Strategies redesign board (tradehub/fifteen_board.py).

The spec's required test is the account replay: a known win/loss
sequence gives a known balance, the depth cap applies, and bust is
detected. The rest pins the row assembly: per-series stats from a
model's trades, the paired deltas against the live rule, the progress
legs, and the board's sorting (best first, under-10-trades models last).
"""

import pytest

from tradehub.fifteen_board import model_row, replay_account, sort_board


def _t(cost, pnl, ask_size=None, at="2026-11-18T15:05:00+00:00", target="kalshi:X-1"):
    return {"cost": cost, "pnl": pnl, "ask_size": ask_size, "frozen_at": at,
            "target": target, "side": "yes"}


def test_account_replay_known_sequence():
    # Start $20. Trade 1: stake $2 at cost 0.50 -> 4 contracts, pnl +0.40
    # each -> +$1.60, balance 21.60. Trade 2: stake $2.16 at cost 0.40 ->
    # 5 contracts, pnl -0.45 each -> -$2.25, balance 19.35.
    account = replay_account([_t(0.50, 0.40), _t(0.40, -0.45)])
    assert account["balance"] == 19.35
    assert account["bust"] is False
    assert account["curve"] == [20.0, 21.6, 19.35]
    assert account["drawdown"] == 2.25


def test_account_replay_depth_cap_applies():
    # Stake $2 at cost 0.25 would buy 8, but only 3 were on offer.
    account = replay_account([_t(0.25, 0.60, ask_size=3)])
    assert account["balance"] == 21.80   # 20 + 3 * 0.60


def test_account_replay_bust_when_one_contract_is_unaffordable():
    # Bust is balance < cost (Claude's review): the account always buys
    # at least one contract while it can afford one, so a run of
    # near-full losses at 0.90 walks it under 0.90 itself before it stops.
    account = replay_account([_t(0.90, -0.93) for _ in range(30)])
    assert account["bust"] is True
    assert account["balance"] < 0.90
    assert len(account["curve"]) < 31    # bust ends the replay early


def test_account_replay_zero_depth_skips_not_busts():
    # $20 with zero depth on trade one: the trade is skipped and the
    # replay carries on (Claude's review; the old code read this as bust).
    account = replay_account([_t(0.50, 0.40, ask_size=0), _t(0.50, 0.40)])
    assert account["bust"] is False
    assert account["trades_taken"] == 1
    assert account["balance"] == 21.60   # only the second trade ran: 4 contracts


def test_account_replay_buys_one_when_the_stake_alone_cannot(monkeypatch):
    # $8.90 at 90c: the 10% stake (0.89) cannot buy a contract, but the
    # balance can -- max(1, floor(stake / cost)) buys one (Claude's review).
    import tradehub.fifteen_board as board

    monkeypatch.setattr(board, "ACCOUNT_START", 8.90)
    account = replay_account([_t(0.90, 0.10)])
    assert account["bust"] is False
    assert account["balance"] == 9.00


def test_account_replay_busts_only_below_one_contracts_cost(monkeypatch):
    import tradehub.fifteen_board as board

    monkeypatch.setattr(board, "ACCOUNT_START", 0.50)
    account = replay_account([_t(0.90, 0.10)])
    assert account["bust"] is True
    assert account["trades_taken"] == 0


def test_model_row_stats_and_progress():
    trades = [_t(0.40, 0.50, at=f"2026-11-1{d}T15:05:00+00:00", target=f"kalshi:X-{d}")
              for d in range(5)]
    live = {t["target"]: 0.10 for t in trades}
    row = model_row("v-test", "Test", "KXWTI15M", trades, live, fill_short=2, needed=100)
    assert row["trades"] == 5 and row["net_cents"] == 50.0
    assert row["fill_short"] == 2
    assert row["progress"] == {"n": 5, "needed": 100,
                               "legs": {"n": False, "low95": True, "paired": True}}
    assert row["too_few"] is True
    assert row["account"]["balance"] > 20.0
    assert row["wins"] == 5
    assert [d[:2] for d in row["daily"]] == [[f"2026-11-1{d}", 1] for d in range(5)]
    assert row["daily"][0][2] == 50.0


def test_sort_board_best_first_too_few_last_cards_by_best_model():
    def row(v, net, n):
        return {"version": v, "net_cents": net, "trades": n, "too_few": n < 10}
    board = [
        {"series": "KXWTI15M", "commodity": "WTI",
         "models": [row("a", 5.0, 50), row("b", 40.0, 3), row("c", 9.0, 20)]},
        {"series": "KXBRENT15M", "commodity": "Brent",
         "models": [row("d", 12.0, 30)]},
    ]
    out = sort_board(board)
    wti = next(c for c in out if c["series"] == "KXWTI15M")
    assert [m["version"] for m in wti["models"]] == ["c", "a", "b"]  # 40c model last: too few
    assert out[0]["series"] == "KXBRENT15M"   # Brent's best (12) beats WTI's best proven (9)


def test_zero_cost_trade_is_never_counted_thin_and_does_not_crash():
    # demo_size divides by cost; the account replay skips cost <= 0, so the
    # size check must skip it too rather than raise (Claude's #568 review).
    from tradehub.fifteen_board import _attach_sizes, _too_thin
    fills = {("S", "c", 5): {"yes": 1}}
    trades = [{"series": "S", "close_time": "c", "offset": 5, "side": "yes", "cost": 0.0}]
    assert _attach_sizes(trades, fills) == 0
    assert trades[0]["ask_size"] == 1
    assert _too_thin(1, 0.0) is False and _too_thin(1, -0.1) is False
    assert _too_thin(1, 0.38) is True        # 1% of $500 at 38c is 13 contracts
    assert _too_thin(None, 0.38) is False    # unmeasured is not thin


def test_edges_rank_by_chance_of_real_edge_and_widen_for_the_family():
    from datetime import datetime, timedelta, timezone
    from tradehub import edge_stats
    from tradehub.fifteen_board import attach_edges, model_row

    def trades(pnls, days):
        t0 = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
        return [{"target": f"t{i}", "frozen_at": (t0 + timedelta(days=i % days, minutes=i)).isoformat(),
                 "cost": 0.5, "pnl": p} for i, p in enumerate(pnls)]

    steady = model_row("steady", "Steady", "KXWTI15M", trades([0.06, -0.02] * 150, 30), {},
                       fill_short=0, needed=100)
    lucky = model_row("lucky", "Lucky", "KXWTI15M", trades([0.5, -0.4] * 6, 6), {},
                      fill_short=0, needed=100)
    live = model_row("live", "Live rule", "KXWTI15M", trades([0.06, -0.02] * 150, 30), {},
                     fill_short=0, needed=300)
    cards = [{"series": "KXWTI15M", "commodity": "WTI", "models": [lucky, steady, live]}]
    attach_edges(cards)
    assert all("_stats" not in m for m in cards[0]["models"])
    assert steady["edge"]["family"] == 2 and live["edge"]["family"] == 1
    # Same data, wider band for the shadow picked from a family of two.
    assert steady["edge"]["band_lo"] < live["edge"]["band_lo"]
    assert lucky["net_cents"] > steady["net_cents"]          # +5c raw beats +2c raw...
    assert steady["edge"]["p_edge"] > lucky["edge"]["p_edge"]  # ...but not on the paper-edge chance
    out = sort_board(cards)[0]["models"]
    assert [m["version"] for m in out][:2] in (["steady", "live"], ["live", "steady"])
    assert edge_stats.verdict(0.03, 0.10) == "promote"
    assert edge_stats.verdict(-0.10, 0.01) == "drop"
    assert edge_stats.verdict(-0.05, 0.08) == "inconclusive"


def test_pooled_oil_card_doubles_trades_and_adds_no_family():
    from datetime import datetime, timedelta, timezone
    from tradehub.fifteen_board import attach_edges, model_row, pooled_oil

    def trades(series, pnls):
        t0 = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
        return [{"target": f"{series}-{i}", "frozen_at": (t0 + timedelta(days=i % 10, minutes=i)).isoformat(),
                 "cost": 0.5, "pnl": p} for i, p in enumerate(pnls)]

    pool, cards = {}, []
    for series in ("KXWTI15M", "KXBRENT15M"):
        args = ("v4-no-gold-shadow", "no gold", series, trades(series, [0.1, -0.05] * 20), {})
        kw = {"fill_short": 1, "needed": 100, "extra_windows": None}
        pool.setdefault(args[0], {})[series] = (args, kw)
        cards.append({"series": series, "commodity": series, "models": [model_row(*args, **kw)]})
    pool["gas-only"] = {"KXNATGAS15M": (("gas-only", "g", "KXNATGAS15M", [], {}),
                                        {"fill_short": 0, "needed": 100})}
    oil = pooled_oil(pool)
    assert [m["version"] for m in oil["models"]] == ["v4-no-gold-shadow"]
    [m] = oil["models"]
    assert (m["trades"], m["fill_short"], m["progress"]["needed"]) == (80, 2, 200)
    cards.append(oil)
    attach_edges(cards)
    assert m["edge"]["family"] == 2  # the two per-market rows; the pooled one adds none


def test_window_accuracy_scores_every_window_against_the_market_mid():
    from tradehub.fifteen_board import window_accuracy
    rows = []
    for i in range(200):
        y = i % 2
        rows.append({"offset_min": 5, "outcome": y, "prob_source": "tick",
                     "prob_up": 0.8 if y else 0.2,          # sharp and right
                     "yes_bid": 0.48, "yes_ask": 0.52,      # market says 50/50
                     "close_time": f"2026-11-{14 + i % 10:02d}T15:00:00+00:00"})
    rows.append({"offset_min": 4, "outcome": 1, "prob_up": 0.0, "yes_bid": 0.5, "yes_ask": 0.5,
                 "close_time": "2026-11-14T15:00:00+00:00"})  # other minute: ignored
    acc = window_accuracy(rows)
    assert acc["windows"] == 200
    assert (acc["model_brier"], acc["market_brier"]) == (0.04, 0.25)
    assert acc["read"] == "model better" and acc["skill_pct"] == 84.0
    assert len(acc["daily"]) == 10 and acc["daily"][0][:2] == ["2026-11-14", 20]
    assert acc["daily"][0][2] == 0.21  # Kalshi .25 minus model .04: above 0, the model better


def test_shrink_survives_zero_variance():
    from tradehub import edge_stats
    out = edge_stats.shrink([(-0.25, 0.0), (0.05, 0.0), (0.0, 0.0)])
    assert [p for _m, p in out] == [0.0, 1.0, 0.5]


def test_no_band_before_min_days():
    from tradehub import edge_stats
    few = [(d, 0.1) for d in range(edge_stats.MIN_DAYS - 1) for _ in range(40)]
    assert edge_stats.cluster_stats(few) is None
    enough = few + [(99, 0.1)]
    assert edge_stats.cluster_stats(enough) is not None


def test_copies_of_a_shadow_change_nothing():
    from tradehub.edge_stats import shrink, vote_weights
    good, bad, other = (0.06, 0.03), (-0.06, 0.03), (0.01, 0.05)
    a, b, c = {1, 2, 3}, {4, 5}, {6, 7}
    plain = shrink([good, bad, other], vote_weights([a, b, c]))
    copied = shrink([good] * 9 + [bad, other], vote_weights([a] * 9 + [b, c]))
    for before, after in ((plain[0], copied[0]), (plain[1], copied[9]), (plain[2], copied[10])):
        assert after == pytest.approx(before)
    alone = shrink([good])[0]
    assert alone[1] == pytest.approx(0.977, abs=0.001)  # the plain z=2 read
    # Nor does copying a shadow that only partly overlaps another.
    p, q = {1, 2}, {2, 3}
    one = shrink([good, bad], vote_weights([p, q]))
    nine = shrink([good] * 9 + [bad], vote_weights([p] * 9 + [q]))
    assert nine[0] == pytest.approx(one[0]) and nine[9] == pytest.approx(one[1])
    # Half-overlapping shadows share part of a vote.
    assert vote_weights([{1, 2}, {2, 3}]) == pytest.approx([0.75, 0.75])


def test_a_copied_model_does_not_move_the_board():
    from datetime import datetime, timedelta, timezone
    from tradehub.fifteen_board import attach_edges

    def row(version, pnls, tag):
        t0 = datetime(2026, 11, 2, 15, tzinfo=timezone.utc)
        return model_row(version, version, "KXWTI15M",
                         [{"target": f"{tag}{i}", "side": "yes", "cost": 0.5, "pnl": p,
                           "frozen_at": (t0 + timedelta(days=i % 10, minutes=i)).isoformat()}
                          for i, p in enumerate(pnls)], {}, fill_short=0, needed=100)

    def weak_chance(copies):
        models = [row("weak", [0.4, -0.45] * 40, "w")]
        models += [row(f"strong{i}", [0.5, -0.3] * 40, "s") for i in range(copies)]
        attach_edges([{"series": "KXWTI15M", "commodity": "WTI", "models": models}])
        assert all("_trades" not in m for m in models)
        return models[0]["edge"]["p_edge"]

    assert weak_chance(8) == pytest.approx(weak_chance(1), abs=0.001)


def test_every_running_test_is_on_the_band_and_the_killed_ones_are_not():
    from tradehub.fifteen_board import band_family, needed_per_market
    for v in ("v4-edge20-shadow", "v4-side50-shadow", "v4-spread3-shadow", "oil-trend-agree-v1", "oil-big-gap-v1",
              "v2-blend-shadow", "v3-volregime-shadow", "v5-binance-gold-shadow", "v7-side50-late-shadow"):
        assert band_family(v) == 47, v
    assert band_family("live") == 1 and band_family("v6-gas-basis-shadow") == 2
    for v in ("v4-no-gold-shadow", "v4-late-window-shadow", "v4-per-commodity-shadow"):
        assert band_family(v) is None
    assert 300 <= needed_per_market("live", 1) <= 360
    assert 580 <= 2 * needed_per_market("oil-big-gap-v1", 2) <= 640


def test_the_main_rule_carries_its_own_lasting_verdict_per_market():
    from datetime import datetime, timedelta, timezone
    from tradehub.fifteen_board import model_row

    def trades(pnls, start):
        return [{"target": f"t{start.day}-{i}", "cost": 0.5, "pnl": p,
                 "frozen_at": (start + timedelta(days=i // 50, minutes=15 * (i % 50))).isoformat()}
                for i, p in enumerate(pnls)]

    def row(ts, version="live"):
        return model_row(version, version, "KXCOPPER15M", ts, {}, fill_short=0, needed=100)

    dec = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    bad, good = trades([-0.2] * 400, dec), trades([0.3] * 400, dec + timedelta(days=10))
    assert row(bad)["verdict"] == "drop"
    assert row(bad + good)["verdict"] == "drop"   # later winners never reopen it
    # A day it would have cleared before the rule existed decides nothing.
    nov = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    assert row(trades([-0.2] * 400, nov))["verdict"] == "inconclusive"
    assert "verdict" not in row(bad, "v4-edge20-shadow")


def test_fills_reads_four_columns_and_keeps_only_the_minutes_something_trades_at(monkeypatch):
    # Whole rows of every minute ran the site's container out of memory (2026-12-03).
    from tradehub import fifteen_tracking
    from tradehub.fifteen_board import _fill_minutes, _fills
    asked = []

    def ticks(_supa, _series, closes, columns="*"):
        asked.append(columns)
        return [{"close_time": closes[0], "elapsed_min": k, "yes_ask_size": k * 10, "no_ask_size": k} for k in range(16)]

    monkeypatch.setattr(fifteen_tracking, "fetch_ticks", ticks)
    got = _fills(None, [{"series": "KXWTI15M", "close_time": "c1"}], {5, 12})
    assert got == {("KXWTI15M", "c1", 5): {"yes": 50, "no": 5}, ("KXWTI15M", "c1", 12): {"yes": 120, "no": 12}}
    assert asked == ["close_time,elapsed_min,yes_ask_size,no_ask_size"]
    assert {2, 3, 4, 5, 6, 11, 12, 13} == _fill_minutes()  # 2-4: silver cheap-YES (Dec 31)


def test_the_account_replay_does_not_depend_on_read_order():
    """Same-minute trades used to keep the database's row order, so a paging change moved a balance."""
    import random

    rows = [_t(0.4 + k / 20, (0.6 if (m + k) % 3 else -0.4) - k / 20, 9,
               at=f"2026-12-21T14:{m:02d}:00+00:00", target=f"kalshi:X-{k}") for m in range(10) for k in range(3)]
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)
    a = model_row("v", "V", "KXWTI15M", rows, {}, fill_short=0, needed=100)["account"]
    b = model_row("v", "V", "KXWTI15M", shuffled, {}, fill_short=0, needed=100)["account"]
    assert a == b


def test_markout_read_is_the_side_mid_a_minute_after_entry_minus_the_price():
    from tradehub import edge_stats
    from tradehub.fifteen_board import markout_read

    days = edge_stats.MIN_DAYS
    mids = {(f"Y{d}", 6): (0.50, 0.54) for d in range(days)} | {(f"N{d}", 6): (0.30, 0.34) for d in range(days)}
    trades = [{"target": f"Y{d}", "offset": 5, "side": "yes", "cost": 0.48, "frozen_at": f"2026-12-{d + 1:02d}T14:05"}
              for d in range(days)]  # yes mid 0.52: +4c
    trades += [{"target": f"N{d}", "offset": 5, "side": "no", "cost": 0.70, "frozen_at": f"2026-12-{d + 1:02d}T15:05"}
               for d in range(days)]  # no mid 0.68: -2c
    trades.append({"target": "X", "offset": 5, "side": "yes", "cost": 0.40, "frozen_at": "2026-12-01T16:05"})  # no quote
    got = markout_read(trades, mids)
    assert got["n"] == 2 * days and got["cents"] == 1.0
    assert markout_read([], mids) is None


def test_markout_read_finds_a_raw_shadows_entry_minute_from_its_freeze_time():
    from tradehub import edge_stats
    from tradehub.fifteen_board import markout_read

    days = edge_stats.MIN_DAYS
    close_of = {f"R{d}": f"2026-12-{d + 1:02d}T14:15:00+00:00" for d in range(days)}
    mids = {(f"R{d}", 6): (0.60, 0.62) for d in range(days)}  # entry 14:05:10 -> minute 5, quote at minute 6
    trades = [{"target": f"R{d}", "side": "yes", "cost": 0.55, "frozen_at": f"2026-12-{d + 1:02d}T14:05:10+00:00"}
              for d in range(days)]
    got = markout_read(trades, mids, close_of)
    assert got["n"] == days and got["cents"] == 6.0


def test_price_only_candidate_scores_windows_the_model_sat_out():
    """Silver cheap-YES ignores the model, so a window with no model trade still counts (2026-12-31)."""
    from tradehub.fifteen_board import _candidate_trades

    def rows(close, out, bid):
        return [{"series": "KXSILVER15M", "target": f"kalshi:{close}", "close_time": close, "offset_min": k,
                 "side": None, "side_cost": None, "edge_net": None, "pnl": None, "prob_up": 0.05,
                 "yes_bid": bid, "yes_ask": bid + 0.01, "outcome": out} for k in range(16)]
    offsets = rows("2027-01-02T15:00:00+00:00", 0, 0.05) + rows("2027-01-02T15:15:00+00:00", None, 0.05) \
        + rows("2027-01-02T15:30:00+00:00", 1, 0.40)
    got = _candidate_trades(None, offsets, {})["v10-silver-cheap-yes-shadow"]["KXSILVER15M"]
    trades, sat_out, short = got
    assert [(t["side"], t["cost"], t["offset"]) for t in trades] == [("no", 0.95, 2)]
    assert len(sat_out) == 1 and short == 0      # the 40c window sat out; the unsettled one is not scored
