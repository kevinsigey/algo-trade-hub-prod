"""Research: minute markouts and late-entry P&L per 15-minute model (Dec 1, 2026).

Usage: export fifteen_window_offsets (close_time >= prereg, outcome not null) to CSV
with psql --csv on the VPS, then:
    PYTHONPATH=. python tradehub/research/fifteen_markouts.py offsets.csv

Columns: net at the entry ask to settlement; buying 1 and 2 minutes late at
the then-ask (all after the rounded taker fee); side-mid markout 1 minute
after entry. +-1.96 day-clustered SE."""
import csv, sys, math
from collections import defaultdict
from tradehub import fifteen_candidates as fc
from tradehub.edge_stats import cluster_stats


def main():
    rows = list(csv.DictReader(open(sys.argv[1])))
    num = ("offset_min","prob_up","yes_bid","yes_ask","side_cost","edge_net","outcome","pnl","price")
    for r in rows:
        for k in num:
            r[k] = None if r[k] in ("", None) else float(r[k])
        r["offset_min"] = int(r["offset_min"]); r["side"] = r["side"] or None
        if r["outcome"] is not None: r["outcome"] = int(r["outcome"])
    win = defaultdict(dict)
    for r in rows: win[(r["series"], r["target"])][r["offset_min"]] = r
    GROUP = {"KXWTI15M":"oil","KXBRENT15M":"oil","KXNATGAS15M":"gas"}
    H = (1, 2, 3, 5, "settle")

    def fee_of(price):
        return math.ceil(0.07 * price * (1 - price) * 100) / 100

    def side_mid(r, side):
        if r is None or r["yes_bid"] is None or r["yes_ask"] is None: return None
        m = (r["yes_bid"] + r["yes_ask"]) / 2
        return m if side == "yes" else 1 - m

    acc = defaultdict(lambda: defaultdict(list))  # (model, group) -> h -> [(day, x)]
    for (series, target), mins in win.items():
        g = GROUP.get(series, "metals")
        wrows = [mins[k] for k in sorted(mins)]
        trades = []
        t5 = mins.get(5)
        if t5 and t5["side"] and t5["pnl"] is not None:
            trades.append(("live", t5["side"], t5["side_cost"], 5))
        for v, cand in fc.CANDIDATES.items():
            if cand.dial_for(series) is None or fc.window_open(wrows[0]) < cand.prereg_at: continue
            t = fc.candidate_trade(wrows, cand, series)
            if t: trades.append((v, t["side"], float(t["side_cost"]), int(t["offset_min"])))
        day = wrows[0]["close_time"][:10]
        for model, side, cost, e in trades:
            m0 = side_mid(mins.get(e), side)
            for h in H:
                if h == "settle":
                    y = mins[e]["outcome"]; pay = (y if side == "yes" else 1 - y)
                    acc[(model, g)][h].append((day, (pay - cost - fee_of(cost)) * 100))
                    for lag in (1, 2):
                        r2 = mins.get(e + lag)
                        if r2 and r2["yes_bid"] is not None and r2["yes_ask"] is not None:
                            ask = r2["yes_ask"] if side == "yes" else 1 - r2["yes_bid"]
                            if 0.02 < ask < 0.98:
                                acc[(model, g)][f"late{lag}"].append((day, (pay - ask - fee_of(ask)) * 100))
                    if m0 is not None:
                        acc[(model, g)]["drift_settle"].append((day, (pay - m0) * 100))
                    continue
                m = side_mid(mins.get(e + h), side)
                if m is None: continue
                acc[(model, g)][h].append((day, (m - cost) * 100))
                if m0 is not None:
                    acc[(model, g)][f"drift{h}"].append((day, (m - m0) * 100))

    def fmt(items):
        st = cluster_stats(items)
        if not st: return "      —           "
        n, mean, v = st
        return f"{mean:+6.1f}±{1.96*math.sqrt(v)/n:4.1f} n{n:<4}"

    print(f"{'model':28} {'grp':6} {'n_set':>5} | at entry ask, fee:   settle  | buy 1 min late (ask, fee)  2 min late | markout +1m")
    for (model, g), d in sorted(acc.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        n = len(d["settle"])
        if n < 20: continue
        print(f"{model[:28]:28} {g:6} {n:5} | {fmt(d['settle'])} | {fmt(d['late1'])} {fmt(d['late2'])} | {fmt(d[1])}")


if __name__ == "__main__":
    main()
