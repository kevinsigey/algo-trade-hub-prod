from datetime import UTC, datetime

from tradehub.research import side50_live_price as s

NS = s.NS
TK = "KXWTI15M-26DEC071000-00"            # closes 10:00 ET = 15:00 UTC
CLOSE = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
OPEN_NS = int(CLOSE.timestamp() * NS) - 15 * 60 * NS


def hl(t_ns, mid, coin="xyz:CL"):
    return (t_ns, 0, "hl", {"coin": coin, "mid": mid})


def k(t_ns, bid, ask, size=10.0, tk=TK):
    return (t_ns, 1, "k", {"tk": tk, "bid": bid, "ask": ask, "bid_sz": size, "ask_sz": size})


def warmup(coin="xyz:CL", open_ns=OPEN_NS):
    # 100 minutes of gently wiggling mids before the window, one per 10 s: sigma is defined.
    out, t, px = [], open_ns - 100 * 60 * NS, 80.0
    while t <= open_ns:
        px *= 1.0004 if (t // (60 * NS)) % 2 else 0.9996
        out.append(hl(t, px, coin))
        t += 10 * NS
    return out, px


def test_close_time_comes_from_the_ticker_in_new_york_time():
    assert s.close_of(TK) == CLOSE
    assert s.close_of("bad") is None


def test_rule_fires_on_the_first_live_edge_and_prices_each_send_delay():
    ev, px = warmup()
    ev.append(k(OPEN_NS + 1 * NS, 0.48, 0.50))
    t = OPEN_NS + 100 * NS                 # past minute 1.5
    ev.append(hl(t, px * 1.004))           # a sharp move up: p_live jumps, ask still 0.50
    ev.append(k(t + int(0.4 * NS), 0.48, 0.52))   # Kalshi starts repricing
    ev.append(k(t + int(2 * NS), 0.70, 0.90))     # ...and is gone by 2 s
    ev.append(hl(t + 10 * NS, px * 1.004))
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])))
    d = st.decided[TK]
    assert d["side"] == "yes" and d["cost"] == 0.5 and d["p"] > 0.6
    assert d["m15_bp"] > 0                 # the perp is up on 15 minutes ago (the rising-skip shadow)
    assert d["sigma_1m"] > 0               # the sigma behind p, for the calm-vs-fast recheck
    assert d["sends"]["0.2"] == {"status": "bought", "ask": 0.5}
    assert d["sends"]["0.5"] == {"status": "bought", "ask": 0.52}
    assert d["sends"]["3.0"]["status"] in ("edge_gone", "slippage_cap")
    assert s.pnl_cents("yes", 0.5, "yes") == round(100 * (0.5 - s.rule.fee(0.5)), 4)


def test_no_decision_before_minute_one_and_a_half_or_without_a_sigma():
    ev = [hl(OPEN_NS - NS, 80.0), k(OPEN_NS + NS, 0.10, 0.12), hl(OPEN_NS + 100 * NS, 85.0)]
    st = s.run(ev)
    assert TK not in st.decided and st.no_read >= 1


def test_live_shadow_writes_one_record_per_decision_then_forgets_the_window():
    ev, px = warmup()
    t = OPEN_NS + 100 * NS
    ev += [k(OPEN_NS + NS, 0.48, 0.50), hl(t, px * 1.004), hl(t + 10 * NS, px * 1.004),
           hl(int(CLOSE.timestamp() * NS) + 6 * 60 * NS, px)]     # well after the close
    out = []
    live = s.LiveShadow(out.append)
    for recv_ns, _o, kind, data in ev:
        if kind == "hl":
            bbo = [{"px": str(data["mid"])}, {"px": str(data["mid"])}]
            live.on_hl(recv_ns, {"channel": "bbo", "data": {"coin": "xyz:CL", "bbo": bbo}})
        else:
            live.on_top(recv_ns, {k_: v for k_, v in data.items() if k_ != "recv_ns"})
    live.on_top(t, {"trade": {}})                                   # trades are ignored
    assert len(out) == 1 and out[0]["ticker"] == TK and set(out[0]["sends"]) == {str(d) for d in s.DELAYS_S}
    st = live.study
    assert TK not in st.decided and TK not in st.open_px and not live.emitted
    assert min(st.minute_mid["xyz:CL"]) >= t // (60 * NS) - s.SIGMA_MINUTES - 30


def test_shadow_decisions_keep_the_first_record_and_skip_the_smoke_test(tmp_path):
    import gzip
    import json
    day1 = int(datetime(2026, 12, 8, 15, tzinfo=UTC).timestamp() * NS)
    rows = [{"ticker": "A", "decided_ns": day1, "n": 1}, {"ticker": "A", "decided_ns": day1 + NS, "n": 2},
            {"ticker": "B", "decided_ns": day1 - 86400 * NS, "n": 3}]
    (tmp_path / "side50").mkdir()
    with gzip.open(tmp_path / "side50" / "2026-12-08T15.000000.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in rows)
    assert {t: d["n"] for t, d in s.shadow_decisions(tmp_path).items()} == {"A": 1}


def test_a_restart_mid_window_never_decides_that_window(tmp_path):
    import gzip
    import json
    ev, px = warmup()
    (tmp_path / "hl").mkdir()
    with gzip.open(tmp_path / "hl" / "2026-12-07T13.000000.jsonl.gz", "wt") as fh:
        for t, _o, _k, d in ev + [hl(OPEN_NS + 30 * NS, px)]:
            bbo = [{"px": str(d["mid"])}, {"px": str(d["mid"])}]
            fh.write(json.dumps({"recv_ns": t, "msg": {"channel": "bbo",
                                 "data": {"coin": "xyz:CL", "bbo": bbo}}}) + "\n")
    out = []
    live = s.LiveShadow(out.append)
    t = OPEN_NS + 100 * NS                          # restarted 100 s into the window
    assert live.warm(tmp_path, t) > 31 * 6
    assert live.study.sigma("xyz:CL", t // (60 * NS)) is not None   # sigma is warm...
    live.on_top(t, {"tk": TK, "bid": 0.48, "ask": 0.50, "bid_sz": 10.0, "ask_sz": 10.0})
    bbo = [{"px": str(px * 1.004)}] * 2
    live.on_hl(t + NS, {"channel": "bbo", "data": {"coin": "xyz:CL", "bbo": bbo}})
    assert TK not in live.study.decided and TK in live.study.windows_no_open   # ...but no open price


def test_lane_compare_lines_up_the_live_lane_with_the_shadow_window_by_window():
    def dec(side, status, ask=0.40):
        return {"side": side, "sends": {"1.0": {"status": status, "ask": ask}}}

    def lane(tk, side, status, skip=None, filled=0, pnl=None, day="08"):
        return {"ticker": f"KXWTI15M-26DEC{day}1000-{tk}", "lane": s.LANE, "side": side, "status": status,
                "skip_reason": skip, "contracts_filled": filled, "pnl": pnl}

    decisions_tk = lambda tk: f"KXWTI15M-26DEC081000-{tk}"

    decisions = {decisions_tk("A"): dec("yes", "bought"), decisions_tk("B"): dec("no", "bought"),
                 decisions_tk("C"): dec("yes", "edge_gone")}
    rows = [lane("A", "yes", "settled", filled=2, pnl=1.10),               # both traded, won
            lane("B", "yes", "skipped_no_depth", "edge_below_bar_at_live_ask"),
            lane("D", "no", "unfilled", "ioc_unfilled"),                    # lane only
            lane("E", "no", "settled", filled=1, pnl=0.5, day="07"),   # smoke test: ignored
            {**lane("F", "no", "settled"), "lane": "live-raw-v1"}]          # another lane: ignored
    out = s.lane_compare(decisions, rows, {decisions_tk("A"): "yes", decisions_tk("B"): "no", decisions_tk("C"): "no"})
    assert out["windows"] == {"shadow": 3, "lane": 3, "both": 2, "same_side": 1, "shadow_only": 1, "lane_only": 1}
    assert out["lane_where_shadow_bought"] == {"settled": 1, "skipped_no_depth:edge_below_bar_at_live_ask": 1}
    a_cents = s.pnl_cents("yes", 0.40, "yes")
    assert out["cents"]["lane_filled"] == {"n": 1, "mean": 55.0}
    assert out["cents"]["both_traded"] == {"n": 1, "shadow": round(a_cents, 2), "lane": 55.0}
    assert out["cents"]["shadow_bought"]["n"] == 2
    # Stage 0 paired gap: every settled window either side traded, a side that didn't trade = 0.
    b_cents = s.pnl_cents("no", 0.40, "no")
    gaps = [55.0 - a_cents, 0.0 - b_cents]
    assert out["paired_gap_cents"]["n"] == 2
    assert out["paired_gap_cents"]["mean"] == round(sum(gaps) / 2, 2)
    assert out["paired_gap_cents"]["low95"] < out["paired_gap_cents"]["mean"] < out["paired_gap_cents"]["high95"]


def test_read_lane_skips_junk_lines(tmp_path):
    p = tmp_path / "lane.jsonl"
    p.write_text('Welcome to Ubuntu\n{"ticker": "X"}\n\n[1]\n')
    assert s.read_lane(p) == [{"ticker": "X"}]


def test_trend_rule_waits_for_minute_five_and_needs_the_15_minute_move_to_agree():
    ev, px = warmup()
    ev.append(k(OPEN_NS + 1 * NS, 0.48, 0.50))
    ev.append(hl(OPEN_NS + 100 * NS, px * 1.004))          # the side50 rule would fire here
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    assert TK not in st.decided                              # the trend rule waits for minute 5
    ev += [hl(OPEN_NS + t * NS, px * 1.004) for t in range(110, 320, 10)]   # a steady feed to minute 5+
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    d = st.decided[TK]
    assert d["side"] == "yes" and d["cost"] == 0.5 and d["elapsed_s"] >= s.TREND_ELAPSED_S
    assert s.trend_skip("yes", 81.0, 80.0) is None and s.trend_skip("no", 79.0, 80.0) is None
    assert s.trend_skip("yes", 79.0, 80.0) == "disagrees" and s.trend_skip("no", 81.0, 80.0) == "disagrees"
    assert s.trend_skip("yes", 80.0, None) == "no_m15"


def test_trend_rule_refuses_a_side_against_the_move():
    ev, px = warmup()
    # The mid 15 minutes before minute 5 sat well above where it is now, though still above the open:
    # the model leans YES, the 15-minute move is down -> no trade.
    m = (OPEN_NS - 10 * 60 * NS) // (60 * NS)                     # the minute 15 before minute 5
    ev = [hl(e[0], px * 1.02) if e[0] // (60 * NS) == m else e for e in ev]
    ev.append(k(OPEN_NS + 1 * NS, 0.48, 0.50))
    ev += [hl(OPEN_NS + t * NS, px * 1.004) for t in range(10, 320, 10)]
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    assert TK not in st.decided and st.p_live(TK, OPEN_NS + 310 * NS) > 0.6   # the model alone would buy YES


def test_every_family_is_modelled_from_the_one_series_table():
    from tradehub.engines.fifteen_min import SERIES_COINS
    assert s.COINS == SERIES_COINS
    assert {"KXNATGAS15M", "KXGOLD15M", "KXSILVER15M", "KXCOPPER15M"} <= set(s.COINS)


def test_trend_rule_decides_a_gold_window_exactly_like_a_wti_one():
    tk, coin = "KXGOLD15M-26DEC071000-00", "xyz:GOLD"     # closes 10:00 ET, same window as TK
    ev, px = warmup(coin)
    ev.append(k(OPEN_NS + 1 * NS, 0.48, 0.50, tk=tk))
    ev.append(hl(OPEN_NS + 100 * NS, px * 1.004, coin))    # the side50 rule would fire here
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    assert tk not in st.decided                              # the trend rule waits for minute 5
    ev += [hl(OPEN_NS + t * NS, px * 1.004, coin) for t in range(110, 320, 10)]
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    d = st.decided[tk]
    assert d["series"] == "KXGOLD15M" and d["side"] == "yes" and d["cost"] == 0.5
    assert d["elapsed_s"] >= s.TREND_ELAPSED_S and d["sends"]["1.0"]["status"] == "bought"
    assert s.close_of(tk) == CLOSE


def test_trend_rule_decides_a_btc_window_during_the_cme_halt():
    # Closes 18:00 ET = 23:00 UTC; the minute-5 decision lands at 17:50 ET, inside the oil/gas halt.
    tk, coin = "KXBTC15M-26DEC071800-00", "BTC"
    close = datetime(2026, 12, 7, 23, 0, tzinfo=UTC)
    open_ns = int(close.timestamp() * NS) - 15 * 60 * NS
    decision_ns = open_ns + 5 * 60 * NS + 10 * NS
    assert s.close_of(tk) == close
    assert s.rule.in_halt(datetime.fromtimestamp(decision_ns / NS, UTC).isoformat())  # oil would be halted
    ev, px = warmup(coin, open_ns)
    ev.append(k(open_ns + 1 * NS, 0.48, 0.50, tk=tk))
    ev.append(hl(open_ns + 100 * NS, px * 1.004, coin))
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    assert tk not in st.decided                              # the trend rule waits for minute 5
    ev += [hl(open_ns + t * NS, px * 1.004, coin) for t in range(110, 320, 10)]
    st = s.run(sorted(ev, key=lambda e: (e[0], e[1])), s.Study(kind="trend"))
    d = st.decided[tk]                                       # crypto has no halt: it decides anyway
    assert d["series"] == "KXBTC15M" and d["side"] == "yes" and d["cost"] == 0.5
    assert d["elapsed_s"] >= s.TREND_ELAPSED_S and d["sends"]["1.0"]["status"] == "bought"


def test_chase_bp_is_the_last_second_move_toward_the_side():
    st = s.Study(kind="side50")
    coin = "xyz:CL"
    st.feed(10 * s.NS, "hl", {"coin": coin, "mid": 100.0})
    st.feed(int(11.5 * s.NS), "hl", {"coin": coin, "mid": 100.1})
    assert round(st.chase_bp(coin, "yes", int(11.5 * s.NS)), 1) == 10.0
    assert round(st.chase_bp(coin, "no", int(11.5 * s.NS)), 1) == -10.0
    assert st.chase_bp(coin, "yes", int(10.5 * s.NS)) is None


def test_ten_second_move_survives_the_recent_buffer_and_ignores_older_frames():
    st = s.Study(kind="side50")
    coin = "xyz:CL"
    st.feed(0, "hl", {"coin": coin, "mid": 99.0})                 # older than the 10 s look-back
    st.feed(5 * s.NS, "hl", {"coin": coin, "mid": 100.0})
    for k in range(6, 16):                                       # frames every second, flat
        st.feed(k * s.NS, "hl", {"coin": coin, "mid": 100.0})
    st.feed(int(15.5 * s.NS), "hl", {"coin": coin, "mid": 100.03})
    # 10 s before 15.5 s is 5.5 s: the last frame at or before it is 100.0 at 5 s, not 99.0 at 0 s
    assert round(st.chase_bp(coin, "yes", int(15.5 * s.NS), 10), 1) == 3.0
    assert round(st.chase_bp(coin, "no", int(15.5 * s.NS), 10), 1) == -3.0


def test_kalshi_chase_tag_is_our_sides_mid_move_over_60s():
    st = s.Study(kind="side50")
    tk = "KXWTI15M-26DEC221415-15"
    st.feed(0, "k", {"tk": tk, "bid": 0.40, "ask": 0.42})
    st.feed(30 * s.NS, "k", {"tk": tk, "bid": 0.44, "ask": 0.46})
    st.feed(70 * s.NS, "k", {"tk": tk, "bid": 0.45, "ask": 0.47})
    # 60 s before 70 s is 10 s: the mid then was 0.41 (the 0 s quote), now 0.46
    assert st.k_chase60_c(tk, "yes", 70 * s.NS) == 5.0
    assert st.k_chase60_c(tk, "no", 70 * s.NS) == -5.0
    assert st.k_chase60_c(tk, "yes", 50 * s.NS) is None   # no quote 60 s back yet


def test_a_feed_gap_gives_no_move_rather_than_a_stale_one():
    st = s.Study(kind="side50")
    coin = "xyz:CL"
    st.feed(0, "hl", {"coin": coin, "mid": 100.0})
    st.feed(300 * s.NS, "hl", {"coin": coin, "mid": 101.0})       # 5 minutes of silence, then a jump
    assert st.chase_bp(coin, "yes", 300 * s.NS, 10) is None
    assert st.chase_bp(coin, "yes", 300 * s.NS) is None


def test_clean_uses_the_lag_tag_then_the_seed(monkeypatch):
    monkeypatch.setattr(s, "_clean_seed", lambda: {"trend": frozenset({"OLD-CLEAN"})})
    assert s.clean("trend", "X", {"k_lag_ms": 30.0})
    assert not s.clean("trend", "X", {"k_lag_ms": 1000.1})
    assert not s.clean("trend", "X", {"k_lag_ms": None})       # feed down: unknown
    assert s.clean("trend", "OLD-CLEAN", {})                    # before the tag: the seed
    assert not s.clean("trend", "OLD-LAGGY", {})
    assert not s.clean("side50", "OLD-CLEAN", {})


def test_real_seed_loads():
    s._clean_seed.cache_clear()
    seed = s._clean_seed()
    assert len(seed["side50"]) > 1000 and len(seed["trend"]) > 1000
