"""The Strategies redesign board (Kevin's spec via Claude, 2026-11-18):
the fifteen-minute family grouped by commodity, every model scored on a
commodity ranked on one wide card, with a simulated account under each
model. Since 2026-12-01 models rank by P(edge > 0) after family
shrinkage, with an approximate anytime band and verdict (edge_stats). Display only -- built from the per-contract records already kept
(the journal-recomputed live record, the shadows' decision tables, the
offset grid the candidates score from). No new trading, no writes.

The simulated account (frozen in the spec, bust rule as amended by
Claude's review of this PR): start at $20; each trade stakes 10% of
the current balance, buying max(1, floor(stake / cost)) contracts;
when the tick depth is known the contracts cap at what was on offer
at the ask, and a trade with nothing on offer is skipped, not a
bust; the account is bust only when the balance cannot buy one
contract at all (balance < cost), and the replay stops there. Models sort best to worst by fresh net
cents per contract, models under 10 trades last ("too few"); commodity
cards sort by their best proven model (best net among models with
10+ trades, else the best overall). The board's pairing is uniform:
every model pairs against the live rule on the model's own settled
windows in that series -- the ones it traded and the ones it sat out --
with the live rule's pnl on each (0 where it did not trade); live
windows outside the model's span are not paired.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from tradehub import edge_stats
from tradehub.fifteen_volregime import clustered_low95

_ET = ZoneInfo("America/New_York")
ACCOUNT_START = 20.0
STAKE_PCT = 0.10
TOO_FEW = 10

COMMODITIES = [
    ("KXNATGAS15M", "Natural gas"),
    ("KXWTI15M", "WTI"),
    ("KXBRENT15M", "Brent"),
    ("KXCOPPER15M", "Copper"),
    ("KXSILVER15M", "Silver"),
    ("KXGOLD15M", "Gold"),
]
_LABEL_TO_SERIES = {"Natural gas": "KXNATGAS15M", "WTI": "KXWTI15M", "Brent": "KXBRENT15M",
                    "Gold": "KXGOLD15M", "Silver": "KXSILVER15M", "Copper": "KXCOPPER15M"}


def replay_account(trades: list[dict]) -> dict[str, Any]:
    """Replay one model's trades (time order; each {cost, pnl,
    ask_size}) through the $20 / 10% simulated account."""
    balance = ACCOUNT_START
    peak = ACCOUNT_START
    drawdown = 0.0
    curve = [ACCOUNT_START]
    bust = False
    for trade in trades:
        cost = float(trade["cost"])
        if cost <= 0:
            continue  # unpriceable: skipped, not a bust
        size = trade.get("ask_size")
        if size is not None and int(size) < 1:
            continue  # nothing on offer at the ask: skipped, not a bust
        if balance < cost:
            bust = True
            break
        contracts = max(1, math.floor(balance * STAKE_PCT / cost))
        if size is not None:
            contracts = min(contracts, int(size))
        balance = round(balance + contracts * float(trade["pnl"]), 2)
        peak = max(peak, balance)
        drawdown = max(drawdown, round(peak - balance, 2))
        curve.append(balance)
    return {"start": ACCOUNT_START, "balance": balance, "drawdown": drawdown,
            "bust": bust, "curve": curve, "trades_taken": len(curve) - 1}


def _et_day(iso: str) -> str:
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(_ET).date().isoformat()


def _cents(value: float | None) -> float | None:
    return round(value * 100, 2) if value is not None else None


def band_family(version: str) -> int | None:
    """The number of tests a version's band is widened for, or None when the
    band never judged it (the shadows killed by the old trade-count rules)."""
    from tradehub.fifteen_candidates import CANDIDATES, RAW_SHADOWS
    if version == "live":
        return 1  # one preregistered rule, not a pick from the family
    if version in CANDIDATES:
        return CANDIDATES[version].band_family
    own_tables = ("v2-blend-shadow", "v3-volregime-shadow", "v5-binance-gold-shadow")
    return edge_stats.BOARD_FAMILY if version in (*own_tables, *(s.version for s in RAW_SHADOWS)) else None


def needed_per_market(version: str, markets: int) -> int:
    """Planning number: a true +10c edge's trades to read, split over the
    test's markets (the main rule is judged market by market, unsplit)."""
    family = band_family(version)
    return math.ceil(edge_stats.trades_to_read(family=family) / markets) if family else 100


def _daily(items: list[tuple[str, float]]) -> list[list]:
    """[[ET day, trades, cents a contract summed]] in day order, for the open view's chart."""
    days: dict[str, list] = {}
    for day, pnl in items:
        d = days.setdefault(day, [day, 0, 0.0])
        d[1] += 1
        d[2] = round(d[2] + pnl * 100, 2)
    return [days[k] for k in sorted(days)]


def _entry_minute(t: dict, close_of: dict[str, str]) -> int | None:
    """The window minute a trade entered: its own offset, else (raw shadows) its freeze time
    against the window's close, rounded so the next minute's quote sits about 60 s later."""
    if t.get("offset") is not None:
        return int(t["offset"])
    close = close_of.get(t.get("target"))
    if not close or not t.get("frozen_at"):
        return None
    try:
        opened = datetime.fromisoformat(str(close)) - timedelta(minutes=15)
        return round((datetime.fromisoformat(str(t["frozen_at"])) - opened).total_seconds() / 60)
    except (TypeError, ValueError):
        return None  # an unparseable time drops the trade from the read, never the board


def markout_read(trades: list[dict], mids: dict[tuple[str, int], tuple[float, float]],
                 close_of: dict[str, str] | None = None) -> dict | None:
    """Early read: the side's mid one minute after entry minus the price paid, cents a contract, before
    fees, with a day-clustered 95% band. A screen, never a verdict: on Dec 21 it tracked settle P&L
    (r +0.40, model rank +0.73) but each model's mean missed its settle mean by up to ~6c."""
    items = []
    for t in trades:
        minute = _entry_minute(t, close_of or {})
        quote = mids.get((t.get("target"), minute + 1)) if minute is not None else None
        if not quote or t.get("cost") is None or t.get("side") not in ("yes", "no"):
            continue
        mid = (quote[0] + quote[1]) / 2
        items.append((str(t["frozen_at"])[:10], ((mid if t["side"] == "yes" else 1 - mid) - float(t["cost"])) * 100))
    stats = edge_stats.cluster_stats(items)
    if not stats:
        return None
    n, mean, var = stats
    return {"n": n, "cents": round(mean, 1), "band": round(1.96 * math.sqrt(var) / n, 1)}


def model_row(version: str, label: str, series: str, trades: list[dict],
              live_by_target: dict[str, float], *, fill_short: int,
              needed: int, extra_windows: list[dict] | None = None) -> dict[str, Any]:
    """One model's row on one commodity card. `trades` are its settled
    fresh trades in time order; `live_by_target` is the live rule's pnl
    by target in this series; `extra_windows` are settled windows the
    model sat out (its own decision rows with no trade), so the pairing
    covers every window the model saw -- traded or sat out -- and skips
    live windows outside that span."""
    # Same-minute trades need a fixed order: the account replay compounds, and it once took whatever order
    # the database returned (a read-paging change moved one model's balance $5,220 -> $4,548, Dec 21).
    ordered = sorted(trades, key=lambda t: (str(t["frozen_at"]), str(t.get("target") or ""),
                                            str(t.get("side") or ""), int(t.get("offset") or 0)))
    pnls = [float(t["pnl"]) for t in ordered]
    n = len(pnls)
    net = sum(pnls) / n if n else None
    items = [(_et_day(t["frozen_at"]), float(t["pnl"])) for t in ordered]
    low95 = clustered_low95(items) if n else None
    mine = {t["target"]: float(t["pnl"]) for t in ordered}
    sat_out = {w["target"] for w in (extra_windows or [])}
    targets = set(mine) | set(live_by_target) | sat_out
    day_of = {t["target"]: _et_day(t["frozen_at"]) for t in ordered}
    for w in (extra_windows or []):
        day_of.setdefault(w["target"], _et_day(w["frozen_at"]))
    deltas = []
    for target in targets:
        if target in live_by_target and target not in day_of:
            continue  # a live window outside this model's own span: not its pairing
        deltas.append((day_of.get(target, ""), mine.get(target, 0.0) - live_by_target.get(target, 0.0)))
    deltas = [d for d in deltas if d[0]]
    paired_low95 = clustered_low95(deltas) if deltas else None
    legs = {"n": n >= needed,
            "low95": low95 is not None and low95 > 0,
            "paired": paired_low95 is not None and paired_low95 > 0}
    return {"version": version, "label": label, "series": series,
            "trades": n, "net_cents": _cents(net), "low95": _cents(low95),
            "paired_low95": _cents(paired_low95), "fill_short": fill_short,
            "progress": {"n": n, "needed": needed, "legs": legs},
            "band_rule": band_family(version) is not None,
            # The main rule has no scorer, so its terminal verdict is read here.
            **({"verdict": edge_stats.first_verdict(items, 1, since=edge_stats.BAND_FROM)[0]}
               if version == "live" else {}),
            "too_few": n < TOO_FEW,
            "wins": sum(p > 0 for p in pnls),
            "daily": _daily(items),
            "_stats": edge_stats.cluster_stats(items) if n else None,
            "_trades": {(t["target"], t.get("side")) for t in ordered},
            "account": replay_account(ordered)}


ACCURACY_MINUTE = 5  # the live gate's minute


def window_accuracy(rows: list[dict], minute: int = ACCURACY_MINUTE) -> dict[str, Any] | None:
    """Model vs Kalshi on EVERY settled window, not just the traded ones
    (~96 a day against ~10 trades): Brier score of the model's prob_up
    and of the market's mid at `minute`, and an approximate anytime band on
    the per-window difference (model minus market; below 0 = the model
    is more accurate), same-day windows clustered. Says whether the
    probability itself beats the market, apart from execution."""
    items = []
    for r in rows:
        if int(r.get("offset_min", -1)) != minute or r.get("outcome") is None:
            continue
        p, bid, ask = r.get("prob_up"), r.get("yes_bid"), r.get("yes_ask")
        if p is None or bid is None or ask is None or r.get("prob_source") == "tape":
            continue
        y, q = int(r["outcome"]), (float(bid) + float(ask)) / 2
        items.append((_et_day(r["close_time"]), (float(p) - y) ** 2, (q - y) ** 2))
    stats = edge_stats.cluster_stats([(day, m - k) for day, m, k in items])
    if stats is None:
        return None
    n, diff, v = stats
    lo, hi = edge_stats.band(n, diff, v)
    model = sum(m for _d, m, _k in items) / n
    market = sum(k for _d, _m, k in items) / n
    days: dict[str, list] = {}
    for day, m, k in items:
        d = days.setdefault(day, [day, 0, 0.0])
        d[1] += 1
        d[2] += k - m
    return {"minute": minute, "windows": n, "model_brier": round(model, 4),
            # [ET day, windows, Kalshi Brier minus model Brier, mean]: above 0 = the model was more accurate
            "daily": [[d[0], d[1], round(d[2] / d[1], 4)] for _k, d in sorted(days.items())],
            "market_brier": round(market, 4), "diff_lo": round(lo, 4), "diff_hi": round(hi, 4),
            "skill_pct": round((1 - model / market) * 100, 1) if market else None,
            "read": ("model better" if hi < 0 else "Kalshi better" if lo > 0 else "no clear difference")}


POOLED = ("KXWTI15M", "KXBRENT15M")


def pooled_oil(pool: dict[str, dict[str, tuple]], offsets: list[dict] | None = None) -> dict[str, Any]:
    """One card scoring each model on WTI and Brent together: the same
    rule on both oil markets, so twice the trades. Same-day trades share
    one cluster across the two markets (they move together), so the
    band stays honest. A display aid: verdicts stay per market."""
    models = []
    for version, per in pool.items():
        if not all(s in per for s in POOLED):
            continue
        (a1, k1), (a2, k2) = per[POOLED[0]], per[POOLED[1]]
        row = model_row(version, a1[1], "OIL", list(a1[3]) + list(a2[3]),
                        {**a1[4], **a2[4]},
                        fill_short=k1["fill_short"] + k2["fill_short"],
                        needed=k1["needed"] if version == "live" else k1["needed"] + k2["needed"],
                        extra_windows=(k1.get("extra_windows") or []) + (k2.get("extra_windows") or []))
        if version == "live":
            row["paired_low95"] = None
            row["progress"]["legs"]["paired"] = row["progress"]["legs"]["low95"]
        models.append(row)
    return {"series": "OIL", "commodity": "Oil (WTI + Brent)", "pooled": True, "models": models,
            **({"accuracy": window_accuracy(offsets)} if offsets is not None else {})}


def attach_edges(cards: list[dict]) -> None:
    """In place: each model's approximate anytime band and verdict, widened for
    the number of shadows on the per-market cards (the live rule is not a
    pick from the family, so it keeps the plain alpha; the pooled oil card
    adds no new models, so it doesn't grow the family), plus the family-shrunk
    edge and P(edge > 0) the board ranks by (edge_stats)."""
    per_market = [m for card in cards if not card.get("pooled") for m in card["models"]]
    family = sum(1 for m in per_market if m["version"] != "live")
    by_id: dict[int, tuple[float, float]] = {}
    for pooled in (False, True):  # the pooled card reuses the same trades: shrink it apart
        scored = [m for card in cards if bool(card.get("pooled")) == pooled
                  for m in card["models"] if m.get("_stats") and not m["too_few"]]
        shrunk = edge_stats.shrink([(st[1], st[2] ** 0.5 / st[0])
                                    for st in (m["_stats"] for m in scored)],
                                   edge_stats.vote_weights([m["_trades"] for m in scored]))
        by_id.update({id(m): s for m, s in zip(scored, shrunk)})
    for m in (m for card in cards for m in card["models"]):
        st = m.pop("_stats", None)
        m.pop("_trades", None)  # a set: must not reach the JSON response
        # Every test keeps its own frozen family, so the board and the scorer
        # read the same band; the rest (killed long ago) take the board's.
        block = edge_stats.edge_block(st, band_family(m["version"]) or family)
        if block is not None and id(m) in by_id:
            post, p_pos = by_id[id(m)]
            block.update(shrunk_cents=round(post * 100, 2), p_edge=round(p_pos, 3))
        m["edge"] = block


def sort_board(cards: list[dict]) -> list[dict]:
    """Models best to worst within a card (under-10-trades last); cards
    by their best proven model, then by their best model overall."""
    def p_edge(m: dict) -> float:
        return (m.get("edge") or {}).get("p_edge", -1.0)

    def model_key(m: dict) -> tuple:
        # The chance the edge is real, not the raw mean: a lucky small
        # sample no longer tops the card (research report, 2026-12-01).
        return (1 if m["too_few"] else 0, -p_edge(m),
                -(m["net_cents"] if m["net_cents"] is not None else -1e9))

    def card_key(card: dict) -> tuple:
        proven = [m for m in card["models"] if not m["too_few"]]
        nets = ([m["net_cents"] for m in proven if m["net_cents"] is not None]
                or [m["net_cents"] for m in card["models"] if m["net_cents"] is not None])
        return (-max((p_edge(m) for m in proven), default=-1.0),
                -(max(nets) if nets else -1e9))

    for card in cards:
        card["models"] = sorted(card["models"], key=model_key)
    return sorted(cards, key=card_key)


# ---------------------------------------------------------------- assembly

def _read(supa, table: str, build=None) -> list[dict]:
    from tradehub.fifteen_blend import _read as blend_read
    return blend_read(supa, table, build)


def _fill_minutes() -> set[int]:
    """Every minute a candidate can buy at."""
    from tradehub.fifteen_candidates import CANDIDATES
    dials = [d for c in CANDIDATES.values() for d in (c.default, *c.per_series.values()) if d]
    return {k for d in dials for k in range(d.minutes[0], d.minutes[1] + d.late_min + 1)}


def _fills(supa, rows: list[dict], minutes: set[int]) -> dict:
    """Ask sizes from the minute tape, keyed (series, close_time,
    offset_min) -> {"yes": size|None, "no": size|None} -- the
    candidates scorer's own bucketing (fifteen_candidates_score._fills),
    kept only for the `minutes` something trades at."""
    from tradehub.fifteen_tracking import _tick_buckets, fetch_ticks
    closes: dict[str, set[str]] = {}
    for row in rows:
        closes.setdefault(row["series"], set()).add(str(row["close_time"]))
    fills: dict = {}
    for series, close_times in sorted(closes.items()):
        by_close: dict[str, list[dict]] = {}
        for tick in fetch_ticks(supa, series, sorted(close_times),
                                "close_time,elapsed_min,yes_ask_size,no_ask_size"):
            by_close.setdefault(str(tick["close_time"]), []).append(tick)
        for close_time, ticks in by_close.items():
            for k, tick in _tick_buckets(ticks).items():
                if k in minutes:
                    fills[(series, close_time, k)] = {"yes": tick.get("yes_ask_size"),
                                                      "no": tick.get("no_ask_size")}
    return fills


def _too_thin(size, cost: float) -> bool:
    """A measured ask size below the demo's 1% order at `cost`. A cost of
    zero or less has no order size (demo_size would divide by it) and the
    account replay skips such a trade, so it is never counted thin."""
    from tradehub.fifteen_candidates import demo_size
    return size is not None and cost > 0 and float(size) < demo_size(cost)


def _attach_sizes(trades: list[dict], fills: dict) -> int:
    """In place: each trade's ask_size from the tape (None when
    unmeasured). Returns the fill_short count: measured sizes below
    the demo's 1% size for the trade's cost (fifteen_candidates'
    demo_size)."""
    short = 0
    for trade in trades:
        sizes = fills.get((trade["series"], str(trade["close_time"]), int(trade["offset"])))
        size = sizes.get(trade["side"]) if sizes else None
        trade["ask_size"] = size
        if _too_thin(size, float(trade["cost"])):
            short += 1
    return short


def _live_trades(supa) -> dict[str, list[dict]]:
    """The live gate's gated fresh trades per series, recomputed from
    the journal exactly as the two rule modules' record() does."""
    from tradehub import metals_fifteen_rule, oil_fifteen_rule
    from tradehub.journal import store
    out: dict[str, list[dict]] = {}
    for module in (oil_fifteen_rule, metals_fifteen_rule):
        picker = lambda p, *, yes_ask, yes_bid: (  # noqa: E731
            c[:2] if (c := module.pick_net(p, yes_ask=yes_ask, yes_bid=yes_bid)) else None)
        for forecaster, version, label in module.SERIES:
            rows = store.fetch_forecasts(supa, forecaster, version)
            first: dict[str, dict] = {}
            for r in sorted(rows, key=lambda r: r["frozen_at"]):
                first.setdefault(r["target"], r)
            trades, _pending = oil_fifteen_rule._series_trades(supa, first, label, picker)
            series = _LABEL_TO_SERIES[label]
            out[series] = [{"series": series, "target": t["target"], "frozen_at": t["frozen_at"],
                            "side": t["side"], "cost": t["cost"], "pnl": t["pnl"], "offset": 5}
                           for t in trades if t["frozen_at"] >= module.PREREG_AT]
    return out


def _decisions_trades(supa, module) -> tuple[dict[str, list[dict]], dict[str, list[dict]]]:
    """A shadow's fresh settled trades and its sat-out settled windows,
    per series, from its decisions table."""
    rows = _read(supa, module.DECISIONS_TABLE,
                 lambda q: q.gte("window_open", module.PREREG_AT))
    trades: dict[str, list[dict]] = {}
    sat_out: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("outcome") is None or not r.get("frozen_at") or not r.get("window_open"):
            continue
        opened = datetime.fromisoformat(str(r["window_open"]).replace("Z", "+00:00"))
        frozen = datetime.fromisoformat(str(r["frozen_at"]).replace("Z", "+00:00"))
        entry = {"series": r["series"], "target": r["target"], "frozen_at": r["frozen_at"],
                 "close_time": r["close_time"], "side": r.get("side"),
                 "cost": r.get("cost"), "pnl": r.get("pnl"),
                 "offset": round((frozen - opened).total_seconds() / 60)}
        if r["action"] == "buy" and r.get("pnl") is not None:
            trades.setdefault(r["series"], []).append(entry)
        else:
            sat_out.setdefault(r["series"], []).append(entry)
    return trades, sat_out


def _candidate_trades(supa, offsets: list[dict], fills: dict) -> dict[str, dict[str, tuple]]:
    """Per candidate version, per series: (trades, sat_out, fill_short),
    extracted with fifteen_candidates' own trade picker and fill rules
    (a fill-checked lane's unmeasured window leaves scoring entirely;
    a measured-short entry is refused and counted)."""
    from tradehub import fifteen_candidates as fc
    windows: dict[tuple[str, str], list[dict]] = {}
    for row in offsets:
        if fc.window_open(row) < fc.PREREG_AT:
            continue
        windows.setdefault((row["series"], row["target"]), []).append(row)
    out: dict[str, dict[str, tuple]] = {}
    for version, candidate in fc.CANDIDATES.items():
        per_series: dict[str, tuple] = {}
        for (series, _target), wrows in sorted(windows.items()):
            if candidate.dial_for(series) is None:
                continue
            if fc.window_open(wrows[0]) < getattr(candidate, "prereg_at", fc.PREREG_AT):
                continue  # the candidate scores only from its own preregistration
            if candidate.dial_for(series).price_only:
                if any(r.get("outcome") is None for r in wrows):
                    continue  # not settled yet
            elif not any(fc._settled_trade(r) for r in wrows):
                continue
            mine = fc.candidate_trade(wrows, candidate, series)
            trades, sat_out, short = per_series.get(series, ([], [], 0))
            if mine is not None and candidate.dial_for(series).fill_checked:
                key = (series, str(mine["close_time"]), int(mine["offset_min"]))
                sizes = fills.get(key)
                size = sizes.get(mine["side"]) if sizes else None
                if size is None:
                    continue  # unmeasured: the window leaves scoring
                if _too_thin(size, float(mine["side_cost"])):
                    short += 1
                    mine = None  # measured, too thin: no trade that window
            if mine is None:
                sat_out.append({"target": _target, "frozen_at": wrows[0]["close_time"]})
            else:
                trades.append({"series": series, "target": _target,
                               "frozen_at": mine["close_time"], "close_time": mine["close_time"],
                               "side": mine["side"], "cost": mine["side_cost"],
                               "pnl": mine["pnl"], "offset": int(mine["offset_min"])})
            per_series[series] = (trades, sat_out, short)
        out[version] = per_series
    return out


# Killed by hand after a tick replay (Kevin, 2026-12-31): silver late entry's
# +7.8c paper edge was ~0c at the real top of book 1-5 s later (n=307,
# model-studies/fill-selection/silver_late_replay.py).
MANUAL_KILLS = {"v8-silver-late-shadow": "killed"}


def board(supa) -> dict[str, Any]:
    """The full board: commodity cards with every model scored on each."""
    from tradehub import fifteen_binance, fifteen_blend, fifteen_volregime
    from tradehub.journal import store as journal_store

    live = _live_trades(supa)
    offsets = journal_store.select_all(
        supa, "fifteen_window_offsets",
        lambda q: q.gte("close_time", "2026-11-14T00:00:00+00:00"),
        ("close_time", "series", "target", "offset_min"),
        "series,target,close_time,offset_min,prob_up,prob_source,yes_bid,yes_ask,"
        "side,side_cost,edge_net,outcome,pnl", by_id=True)
    # close_time by (series, target) for the live trades' tape lookups.
    close_by_target = {}
    for row in offsets:
        close_by_target.setdefault((row["series"], row["target"]), str(row["close_time"]))
    for series, trades in live.items():
        for trade in trades:
            trade["close_time"] = close_by_target.get((series, trade["target"]), trade["frozen_at"])

    blend_trades, blend_out = _decisions_trades(supa, fifteen_blend)
    vol_trades, vol_out = _decisions_trades(supa, fifteen_volregime)
    bin_trades, bin_out = _decisions_trades(supa, fifteen_binance)
    traded = [t for trades in (blend_trades, vol_trades, bin_trades)
              for ts in trades.values() for t in ts]
    fills = _fills(supa, offsets + traded, _fill_minutes() | {int(t["offset"]) for t in traded})
    candidates = _candidate_trades(supa, offsets, fills)
    from tradehub import fifteen_candidates as fc
    raw_shadows = [(sh, fc.raw_read(sh, supa)) for sh in fc.RAW_SHADOWS]

    weights: dict[str, float] = {}
    for r in _read(supa, fifteen_blend.WEIGHTS_TABLE):
        cur = weights.get(r["series"])
        if cur is None or str(r["day"]) >= str(cur[0]):
            weights[r["series"]] = (r["day"], r["weight"])

    pool: dict[str, dict[str, tuple]] = {}
    mids = {(r["target"], int(r["offset_min"])): (float(r["yes_bid"]), float(r["yes_ask"]))
            for r in offsets if r.get("yes_bid") is not None and r.get("yes_ask") is not None}
    close_of = {target: close for (_series, target), close in close_by_target.items()}

    def row(*args, **kw):
        pool.setdefault(args[0], {})[args[2]] = (args, kw)
        made = model_row(*args, **kw)
        made["markout"] = markout_read(args[3], mids, close_of)
        return made

    cards = []
    for series, commodity in COMMODITIES:
        live_by_target = {t["target"]: float(t["pnl"]) for t in live.get(series, [])}
        models = []
        live_short = _attach_sizes(live.get(series, []), fills)
        models.append(row("live", "Live rule", series, live.get(series, []),
                                {}, fill_short=live_short, needed=needed_per_market("live", 1)))
        # The live row pairs against itself by construction, so it has no
        # paired interval to show; its paired leg in the go-live bar is its
        # own low95 leg.
        models[-1]["paired_low95"] = None
        models[-1]["progress"]["legs"]["paired"] = models[-1]["progress"]["legs"]["low95"]
        for version, label, trades_map, out_map in (
                ("v2-blend-shadow", "Blend", blend_trades, blend_out),
                ("v3-volregime-shadow", "Vol-regime challenger", vol_trades, vol_out)):
            trades = trades_map.get(series, [])
            short = _attach_sizes(trades, fills)
            made = row(version, label, series, trades, live_by_target,
                            fill_short=short, needed=needed_per_market(version, len(COMMODITIES)),
                            extra_windows=out_map.get(series, []))
            if version == "v2-blend-shadow" and series in weights:
                made["weight"] = weights[series][1]
            models.append(made)
        for version, per_series in candidates.items():
            if series not in per_series:
                continue
            trades, sat_out, short = per_series[series]
            _attach_sizes(trades, fills)
            needed = needed_per_market(version, sum(
                fc.CANDIDATES[version].dial_for(s) is not None for s, _c in COMMODITIES))
            models.append(row(version, version, series, trades, live_by_target,
                                    fill_short=short, needed=needed, extra_windows=sat_out))
        for shadow, per_series in raw_shadows:
            if series not in per_series:
                continue
            # Graded against the UNFILTERED raw rule, so that is its pairing.
            decided = [d for d in per_series[series] if d["pnl"] is not None]
            models.append(row(
                shadow.version, shadow.label, series,
                [d for d in decided if d["action"] == "buy"],
                {d["target"]: d["pnl"] for d in decided},
                fill_short=0, needed=needed_per_market(shadow.version, len(fc.RAW_SERIES)),
                extra_windows=[d for d in decided if d["action"] == "skip"]))
        if series == "KXGOLD15M":
            trades = bin_trades.get(series, [])
            short = _attach_sizes(trades, fills)
            models.append(row("v5-binance-gold-shadow", "Binance-tape gold", series,
                                    trades, live_by_target, fill_short=short,
                                    needed=needed_per_market("v5-binance-gold-shadow", 1),
                                    extra_windows=bin_out.get(series, [])))
        cards.append({"series": series, "commodity": commodity, "models": models,
                      "accuracy": window_accuracy([r for r in offsets if r["series"] == series])})
    # The scorer's verdicts (gate_switch alerts): the site reads promotion
    # state from here, never from one market's legs on this board.
    try:
        from tradehub.gate_alerts import verdicts
        scored = verdicts(supa, "fifteen")
    except Exception:  # noqa: BLE001 -- no verdicts reads as "recording"
        scored = {}
    scored.update(MANUAL_KILLS)
    oil = pooled_oil(pool, [r for r in offsets if r["series"] in POOLED])
    for m in oil["models"]:
        m["markout"] = markout_read([t for s in POOLED for t in pool[m["version"]][s][0][3]], mids, close_of)
    cards.append(oil)
    attach_edges(cards)
    from tradehub import fifteen_autopick
    killed = {v for v, verdict in scored.items() if verdict == "killed"}
    for card in cards:
        card["auto_pick"] = fifteen_autopick.pick(card, killed)
    fifteen_autopick.announce(supa, cards)  # fail-soft: write_gate_alert never raises
    return {"commodities": sort_board(cards), "account_start": ACCOUNT_START,
            "verdicts": scored,
            "generated_at": datetime.now(timezone.utc).isoformat()}
