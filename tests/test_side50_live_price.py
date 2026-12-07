from datetime import UTC, datetime

from tradehub.research import side50_live_price as s

NS = s.NS
TK = "KXWTI15M-26DEC071000-00"            # closes 10:00 ET = 15:00 UTC
CLOSE = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
OPEN_NS = int(CLOSE.timestamp() * NS) - 15 * 60 * NS


def hl(t_ns, mid):
    return (t_ns, 0, "hl", {"coin": "xyz:CL", "mid": mid})


def k(t_ns, bid, ask, size=10.0):
    return (t_ns, 1, "k", {"tk": TK, "bid": bid, "ask": ask, "bid_sz": size, "ask_sz": size})


def warmup():
    # 100 minutes of gently wiggling mids before the window, one per 10 s: sigma is defined.
    out, t, px = [], OPEN_NS - 100 * 60 * NS, 80.0
    while t <= OPEN_NS:
        px *= 1.0004 if (t // (60 * NS)) % 2 else 0.9996
        out.append(hl(t, px))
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
    assert d["sends"]["0.2"] == {"status": "bought", "ask": 0.5}
    assert d["sends"]["0.5"] == {"status": "bought", "ask": 0.52}
    assert d["sends"]["3.0"]["status"] in ("edge_gone", "slippage_cap")
    assert s.pnl_cents("yes", 0.5, "yes") == round(100 * (0.5 - s.rule.fee(0.5)), 4)


def test_no_decision_before_minute_one_and_a_half_or_without_a_sigma():
    ev = [hl(OPEN_NS - NS, 80.0), k(OPEN_NS + NS, 0.10, 0.12), hl(OPEN_NS + 100 * NS, 85.0)]
    st = s.run(ev)
    assert TK not in st.decided and st.no_read >= 1
