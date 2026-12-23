"""Time-of-day schedule scoreboard (paper, nightly). Kevin, 2026-12-12: test whether picking
a rule per time block helps, on the backdated data and going forward, and whether re-picking
the blocks from recent results ("adaptive") would beat the frozen live schedule.

Trades: the Nov 30-Dec 11 tick-archive replay (schedule_board_seed.json) plus, from Dec 12 ET,
the recorder's forward paper shadows (/cache/ticks/trend, /cache/ticks/side50). Every trade is
priced at the live ask 1 s after its decision, oil only, one bet per 15-minute window (as live).

Each policy is walked forward: a day is traded with picks made from EARLIER days only. The
frozen schedule is the live lane's SCHEDULE; before Dec 12 it is scored with hindsight (it was
picked on those days), so its fair numbers are the forward ones. Writes one JSON, never orders.

Run: python -m tradehub.research.schedule_board   (cron, nightly)
"""
from __future__ import annotations

import json
import math
import os
import statistics as st
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tradehub import oil_fifteen_rule as rule
from tradehub import edge_stats
from tradehub.kalshi_live_lane import LIVE_SERIES, METALS_NO_SERIES, OIL_SERIES, PAUSED_SERIES, SCHEDULE, wanted
from tradehub.research import side50_live_price as s

ET = ZoneInfo("America/New_York")
SEED = Path(__file__).with_name("schedule_board_seed.json")
FORWARD_FROM = "2026-12-12"   # first ET day of the live schedule; earlier days come from the seed
TICK_DIR = Path(os.environ.get("TICK_DIR", "/cache/ticks"))
OUT = TICK_DIR / "schedule_board.json"
RESULTS_CACHE = TICK_DIR / "schedule_board_results.json"
WARMUP_DAYS = 3


def trade(kind: str, ticker: str, side: str, ns: int, ask: float, result: str,
          p: float | None = None, cost: float | None = None, elapsed_s: float | None = None,
          chase: float | None = None) -> dict:
    e = datetime.fromtimestamp(ns / s.NS, UTC).astimezone(ET)
    out = {"combo": f"{kind}-{side}", "ns": ns, "day": e.date().isoformat(), "block": e.hour // 6,
           "close": s.close_of(ticker).isoformat(), "c": s.pnl_cents(side, ask, result), "chase": chase}
    if p is not None and cost is not None and elapsed_s is not None:
        pside = p if side == "yes" else 1 - p
        out["y"] = int((result == "yes") == (side == "yes"))
        out["ask"] = ask
        # The boosting policy's inputs: all known by the 1 s send.
        out["x"] = [pside, ask, pside - ask, elapsed_s / 60, int(side == "yes"), int(kind == "trend"),
                    int(s.series_of(ticker) == "KXBRENT15M"), math.sin(2 * math.pi * e.hour / 24),
                    math.cos(2 * math.pi * e.hour / 24), int(kind == "trend" and side == "yes"), ask - cost]
    return out


def seed_trades(path: Path = SEED) -> list[dict]:
    return [trade(*r) for r in json.loads(path.read_text())["rows"]]


def forward_trades(root: Path, cache: Path) -> list[dict]:
    decided = {k: s.shadow_decisions(root, k, clean_only=True) for k in ("trend", "side50")}
    tickers = sorted({t for d in decided.values() for t in d if s.series_of(t) in OIL_SERIES})
    results = s.fetch_results(tickers, cache)
    out = []
    for kind, ds in decided.items():
        for t, d in ds.items():
            snd = d.get("sends", {}).get(str(s.PRIMARY_DELAY), {})
            if s.series_of(t) not in OIL_SERIES or snd.get("status") != "bought" \
                    or results.get(t) not in ("yes", "no"):
                continue
            x = trade(kind, t, d["side"], d["decided_ns"], snd["ask"], results[t],
                      d.get("p"), d.get("cost"), d.get("elapsed_s"), d.get("hl_1s_bp"))
            if x["day"] >= FORWARD_FROM:
                out.append(x)
    return out


def frozen(_past, _days) -> dict[int, set]:
    return {lo // 6: {f"{rule}-{side}"} for lo, _hi, rule, side in SCHEDULE}


def chase_cuts(past: list[dict]) -> dict[str, float]:
    """Live shadows decide on perp ticks, so 77% of forward chases are positive (replay: 33%,
    median 0). One fixed `> 0` cut would skip every forward trade. Forward days split at the
    median chase of EARLIER forward trades of the same rule and side (trend chases run larger)."""
    v = defaultdict(list)
    for t in past:
        if t["day"] >= FORWARD_FROM and t.get("chase") is not None:
            v[t["combo"]].append(t["chase"])
    return {k: st.median(x) for k, x in v.items()}


def frozen_by_chase(chasing: bool):
    """The frozen schedule's trades split by how far the perp already moved our way in the second
    before the decision. Replay Nov 30-Dec 11 (oil-ml/fq_thresh.py): chase > 0 made +3.6c a trade
    against +14.2c for the rest. Forward, the two halves test that again on live timing."""
    def pick(past, days):
        blocks, cuts = frozen(past, days), chase_cuts(past)

        def keep(ts):
            out = []
            for t in ts:
                c = 0.0 if t["day"] < FORWARD_FROM else cuts.get(t["combo"])
                if t["combo"] in blocks.get(t["block"], ()) and t.get("chase") is not None \
                        and c is not None and (t["chase"] > c) == chasing:
                    out.append(t)
            return out
        return keep
    pick.skips = ["all but chasing fills"] if chasing else ["chasing fills"]
    return pick


def everywhere(*combos):
    return lambda _past, _days: {b: set(combos) for b in range(4)}


def adaptive(window: int | None, min_n: int):
    """Each block: the combo with the best mean over the last `window` days (all if None),
    if it has min_n trades there and the mean is positive; else the block sits out."""
    def pick(past, days):
        keep = set(days[-window:] if window else days)
        g = defaultdict(list)
        for t in past:
            if t["day"] in keep:
                g[(t["block"], t["combo"])].append(t["c"])
        out = {}
        for b in range(4):
            cands = [(st.fmean(v), c) for (bb, c), v in g.items() if bb == b and len(v) >= min_n]
            if cands and max(cands)[0] > 0:
                out[b] = {max(cands)[1]}
        return out
    return pick


BOOST_MIN_TRAIN = 300
BOOST_EDGE = 0.03


def boosting(past, _days):
    """Gradient boosting on every earlier trade's inputs (oil-ml/cv.py, 2026-12-13: +7.2c a trade
    leave-one-day-out vs +11.0c for the frozen schedule in-sample). Keeps a trade when the predicted
    win chance minus the ask minus the fee is above BOOST_EDGE. Retrained each night; sits out until
    it has BOOST_MIN_TRAIN trades."""
    train = [t for t in past if "x" in t]
    if len(train) < BOOST_MIN_TRAIN:
        return lambda ts: []
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    m = HistGradientBoostingClassifier(max_depth=2, max_iter=100, learning_rate=0.05, min_samples_leaf=60,
                                       random_state=0).fit(np.array([t["x"] for t in train]),
                                                           np.array([t["y"] for t in train]))

    def keep(ts):
        ts = [t for t in ts if "x" in t]
        if not ts:
            return []
        q = m.predict_proba(np.array([t["x"] for t in ts]))[:, 1]
        return [t for t, p in zip(ts, q) if p - t["ask"] - rule.fee(t["ask"]) > BOOST_EDGE]
    return keep


def edge(t: dict) -> float | None:
    """Model win chance minus the ask minus the fee, at the 1 s send."""
    return t["x"][0] - t["ask"] - rule.fee(t["ask"]) if "x" in t else None


def bigger_edge_second(ts: list[dict]) -> list[dict]:
    """The live cap's paper alternative: a second bet in a window (the other oil ticker) only
    when its edge beats the first bet's."""
    first, out = {}, []
    for t in sorted(ts, key=lambda t: t["ns"]):
        f = first.get(t["close"])
        if f is None:
            first[t["close"]] = t
            out.append(t)
        elif f is not True and edge(t) is not None and edge(f) is not None and edge(t) > edge(f):
            first[t["close"]] = True
            out.append(t)
    return out


def frozen_window(window):
    """The frozen schedule with a different per-window rule than live's one bet."""
    def pick(past, days):
        return frozen(past, days)
    pick.window = window
    return pick


POLICIES = {
    "frozen schedule (live)": frozen,
    "frozen schedule, skip chasing fills": frozen_by_chase(False),
    "frozen schedule, chasing fills only": frozen_by_chase(True),
    "frozen schedule, 2nd bet if bigger edge": frozen_window(bigger_edge_second),
    "frozen schedule, no window cap": frozen_window(lambda ts: ts),
    "adaptive, all past days": adaptive(None, 10),
    "adaptive, last 7 days": adaptive(7, 10),
    "adaptive, last 5 days": adaptive(5, 8),
    "trend YES+NO everywhere": everywhere("trend-yes", "trend-no"),
    "trend YES only": everywhere("trend-yes"),
    "gradient boosting (retrained nightly)": boosting,
}


def one_per_window(ts: list[dict]) -> list[dict]:
    seen, out = set(), []
    for t in sorted(ts, key=lambda t: t["ns"]):
        if t["close"] not in seen:
            seen.add(t["close"])
            out.append(t)
    return out


def walk(trades: list[dict], pick) -> list[dict]:
    days = sorted({t["day"] for t in trades})
    out = []
    for i, d in enumerate(days):
        if i < WARMUP_DAYS:
            continue
        chosen = pick([t for t in trades if t["day"] < d], days[:i])
        today = [t for t in trades if t["day"] == d]
        kept = chosen(today) if callable(chosen) else [t for t in today if t["combo"] in chosen.get(t["block"], ())]
        out += getattr(pick, "window", one_per_window)(kept)
    return out


def stats(ts: list[dict]) -> dict:
    c = [t["c"] for t in ts]
    if not c:
        return {"n": 0}
    half = 1.96 * st.stdev(c) / len(c) ** 0.5 if len(c) > 1 else None
    return {"n": len(c), "cents": round(st.fmean(c), 2), "ci95_cents": half and round(half, 2),
            "usd": round(sum(c) / 100, 2), "win_rate": round(sum(x > 0 for x in c) / len(c), 3)}


def picks_today(pick, past, days) -> dict | str:
    if hasattr(pick, "skips"):
        return {**picks_today(frozen, past, days), "skips": pick.skips}
    chosen = pick(past, days)
    if callable(chosen):
        return f"model, trained on {sum('x' in t for t in past)} trades"
    return {f"{b * 6:02d}-{b * 6 + 6:02d} ET": sorted(v) for b, v in sorted(chosen.items())}


def board(trades: list[dict], today: str) -> dict:
    days = sorted({t["day"] for t in trades} | {today})
    out = {"generated_at": datetime.now(UTC).isoformat(), "forward_from": FORWARD_FROM,
           "days": [days[0], days[-1]], "policies": {}}
    for name, pick in POLICIES.items():
        ts = walk(trades, pick)
        per_day = defaultdict(list)
        for t in ts:
            per_day[t["day"]].append(t["c"])
        out["policies"][name] = {
            "backdated": stats([t for t in ts if t["day"] < FORWARD_FROM]),
            "forward": stats([t for t in ts if t["day"] >= FORWARD_FROM]),
            "by_day": {d: round(sum(v) / 100, 2) for d, v in sorted(per_day.items())},
            "picks_today": picks_today(pick, [t for t in trades if t["day"] < today], [d for d in days if d < today]),
        }
    return out


METALS_FROM = "2026-12-16"   # first ET day the recorder stores m15_bp: the shadow's preregistration


def metals_rising(root: Path, cache: Path) -> dict:
    """Paper shadow (Kevin, 2026-12-16): skip a gold/silver NO when the perp rose over the last
    15 minutes. Paper Nov 9-Dec 15 (old metals rule, n=206): after a 15-min rise NO made +1.8c a
    bet vs +15c otherwise; 5- and 60-min lookbacks showed nothing (three tried, 15 picked).
    Bets as the live lane takes them: the first decision per window from either rule, at the 1 s
    send. The read is the band on the bets the skip would drop: "drop" means they aren't worth
    trading, so the skip earns its keep; "promote" means the skip would throw away edge."""
    first: dict[str, dict] = {}
    for kind in ("trend", "side50"):
        for t, d in s.shadow_decisions(root, kind, clean_only=True).items():
            if s.series_of(t) in METALS_NO_SERIES and d.get("side") == "no" \
                    and (t not in first or d["decided_ns"] < first[t]["decided_ns"]):
                first[t] = d
    results = s.fetch_results(sorted(first), cache)
    groups: dict[str, list[dict]] = {"all": [], "kept": [], "skipped": []}
    for t, d in first.items():
        snd = d.get("sends", {}).get(str(s.PRIMARY_DELAY), {})
        m15 = d.get("m15_bp")
        if m15 is None or snd.get("status") != "bought" or results.get(t) not in ("yes", "no"):
            continue
        x = trade("metals", t, "no", d["decided_ns"], snd["ask"], results[t])
        if x["day"] < METALS_FROM:
            continue
        groups["all"].append(x)
        groups["skipped" if m15 > 0 else "kept"].append(x)
    return {"from": METALS_FROM, **{k: stats(v) for k, v in groups.items()},
            "skipped_band": edge_stats.band_read([(x["day"], x["c"] / 100) for x in groups["skipped"]], 1)}


NEW_FROM = "2026-12-16"   # the recorder started these four on Dec 16 (PR #743)
NEW_SERIES = (("KXINX15M", "S&P 500"), ("KXUSDJPY15M", "USD/JPY"), ("KXEURUSD15M", "EUR/USD"),
              ("KXPLATINUM15M", "Platinum"))


def new_markets(root: Path, cache: Path) -> dict:
    """Paper forward record (Kevin, 2026-12-16) of the side50 and trend rules on four markets the
    live lane doesn't trade. Same pricing as the oil shadows: each rule's own decision per window,
    at the live ask 1 s later. The 3-day minute-candle replay had S&P side50 at +39c on 5 trades
    (luck-sized); this is the record that decides whether any of them is real."""
    decided = {kind: s.shadow_decisions(root, kind, clean_only=True) for kind in s.KINDS}
    tickers = sorted({t for d in decided.values() for t in d if s.series_of(t) in dict(NEW_SERIES)})
    results = s.fetch_results(tickers, cache)
    out: dict = {"from": NEW_FROM, "markets": []}
    for series, label in NEW_SERIES:
        row: dict = {"series": series, "label": label}
        for kind in s.KINDS:
            ts = []
            for t, d in decided[kind].items():
                snd = d.get("sends", {}).get(str(s.PRIMARY_DELAY), {})
                if s.series_of(t) != series or snd.get("status") != "bought" or results.get(t) not in ("yes", "no"):
                    continue
                x = trade(kind, t, d["side"], d["decided_ns"], snd["ask"], results[t])
                if x["day"] >= NEW_FROM:
                    ts.append(x)
            row[kind] = {**stats(ts), "band": edge_stats.band_read([(x["day"], x["c"] / 100) for x in ts], 1)}
        out["markets"].append(row)
    return out


LOSS_TESTS_FROM = "2026-12-23"   # first full ET day the recorder stores the tags (prereg below)
MOVE_GATE_BP = 2.0
CAL_SHRINK, CAL_EDGE = 0.5, 0.10
K_CHASE_C = 3.0
MID_PRICE = (0.50, 0.70)


def calibrated_keep(d: dict) -> bool | None:
    """Calibrated edge: pull the model halfway to Kalshi's mid, still need 10c after the fee."""
    bid, ask = d.get("yes_bid"), d.get("yes_ask")
    if bid is None or ask is None or d.get("p") is None or d.get("cost") is None:
        return None
    mid = (float(bid) + float(ask)) / 2
    shrunk = mid + CAL_SHRINK * (float(d["p"]) - mid)
    side_p = shrunk if d["side"] == "yes" else 1 - shrunk
    cost = float(d["cost"])
    return side_p - cost - rule.fee(cost) >= CAL_EDGE - 1e-9


def loss_study_tests(root: Path, cache: Path) -> dict:
    """The loss study's paper tests (Kevin, 2026-12-22; spec
    docs/superpowers/specs/2026-12-22-move-gate-take-ask.md). Bets as the live lane would take them
    without the gate: the first live-eligible decision per window from either rule, at the 1 s send.
    Each test splits that set in two; the read is each half's band from LOSS_TESTS_FROM.
    1 move gate (HL >= 2 bp our way in 10 s), 2 calibrated edge, 3 Kalshi chase tag
    (our side's mid up >= 3c in 60 s), 4 mid-price tag (ask 0.50-0.69)."""
    first: dict[str, dict] = {}
    for kind in ("trend", "side50"):
        for t, d in s.shadow_decisions(root, kind, clean_only=True).items():
            series = s.series_of(t)
            if series not in LIVE_SERIES or series in PAUSED_SERIES:
                continue
            if not wanted(series, kind, d["side"], datetime.fromtimestamp(d["decided_ns"] / s.NS, UTC)):
                continue
            if t not in first or d["decided_ns"] < first[t]["decided_ns"]:
                first[t] = d
    results = s.fetch_results(sorted(first), cache)
    groups: dict[str, list[dict]] = defaultdict(list)
    for t, d in first.items():
        snd = d.get("sends", {}).get(str(s.PRIMARY_DELAY), {})
        if d.get("hl_10s_bp") is None or snd.get("status") != "bought" or results.get(t) not in ("yes", "no"):
            continue
        x = trade("loss", t, d["side"], d["decided_ns"], snd["ask"], results[t])
        if x["day"] < LOSS_TESTS_FROM:
            continue
        groups["all"].append(x)
        groups["gated" if d["hl_10s_bp"] >= MOVE_GATE_BP - 1e-9 else "not_gated"].append(x)
        if (cal := calibrated_keep(d)) is not None:
            groups["calibrated" if cal else "calibrated_dropped"].append(x)
        if d.get("k_chase60_c") is not None:
            groups["k_chase" if d["k_chase60_c"] >= K_CHASE_C else "k_no_chase"].append(x)
        groups["mid_price" if MID_PRICE[0] <= snd["ask"] < MID_PRICE[1] else "other_price"].append(x)
    return {"from": LOSS_TESTS_FROM,
            **{k: {**stats(v), "band": edge_stats.band_read([(x["day"], x["c"] / 100) for x in v], 1)}
               for k, v in sorted(groups.items())}}


def main(argv: list[str] | None = None) -> int:
    trades = seed_trades() + forward_trades(TICK_DIR, RESULTS_CACHE)
    out = board(trades, datetime.now(ET).date().isoformat())
    out["metals_rising"] = metals_rising(TICK_DIR, RESULTS_CACHE)
    out["new_markets"] = new_markets(TICK_DIR, RESULTS_CACHE)
    out["loss_tests"] = loss_study_tests(TICK_DIR, RESULTS_CACHE)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.replace(OUT)
    for name, p in out["policies"].items():
        f, b = p["forward"], p["backdated"]
        print(f"{name:38s} forward n={f['n']:3d} {f.get('cents', 0):+6.1f}c ${f.get('usd', 0):+6.2f}"
              f"   backdated n={b['n']:3d} {b.get('cents', 0):+6.1f}c   today {p['picks_today']}")
    m = out["metals_rising"]
    print(f"metals rising-skip from {m['from']}: kept {m['kept']} skipped {m['skipped']} {m['skipped_band']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
