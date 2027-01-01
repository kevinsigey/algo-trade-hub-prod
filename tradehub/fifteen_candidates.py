"""The fifteen-minute v4 shadow family (preregistered 2026-11-12,
revised 2026-11-13 before PREREG_AT on Claude's forward-data analysis
and Kevin's per-commodity call; PREREG_AT 2026-11-14T00:00:00Z -- see
docs/superpowers/specs/2026-11-14-fifteen-v4-shadow-family-prereg.md).

Four candidates, each a fixed set of per-series dials (entry minutes x
edge bar) over the live gate's own offset track
(fifteen_window_offsets). Scored read-only as the track accrues. No
new tables, no writes except the gate_switch alerts the scorer emits
on state transitions (tradehub/gate_alerts.py). The live rule is never
touched.

Semantics (frozen in the prereg): one trade per window -- the earliest
row inside the candidate's entry minutes for that series whose row the
dial accepts. The paired baseline is the live gate's own decision: the
offset_min == 5 row when it is a settled trade, else no trade. Fresh
windows are window_open >= PREREG_AT, the blend's convention. Late
dials (entry minutes 11-13) carry the fillability rule: a trade counts
only when the minute tape's ask size for its side at that minute is at
least the demo's 1%-of-$500 size for that price; an unmeasured minute
is fill-unknown and the window is excluded from scoring, never assumed
filled.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from tradehub.edge_stats import BAND_FROM, BOARD_FAMILY, band_read
from tradehub.engines.fifteen_min import WINDOW_MINUTES
from tradehub.fifteen_volregime import clustered_low95

PREREG_AT = datetime(2026, 11, 14, tzinfo=UTC)
PROMOTION_MIN_TRADES = 100
STOP_DAYS = 60
STOP_TRADES = 300
LIVE_MINUTE = 5
# The fillability bar, frozen at the demo's terms when the family was
# preregistered: kalshi_demo.size_contracts(STARTING_BALANCE_USD,
# price, 0.01) -- 1% of the $500 starting balance, minimum 1 contract.
DEMO_START_BALANCE_USD = 500.0
DEMO_BUDGET_PCT = 0.01

NATGAS = "KXNATGAS15M"
WTI = "KXWTI15M"
BRENT = "KXBRENT15M"
GOLD = "KXGOLD15M"
SILVER = "KXSILVER15M"
COPPER = "KXCOPPER15M"
_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Dial:
    """One series' fixed dial for a candidate: entry minutes
    (inclusive), the fee-netted edge bar on top of the live 10c floor
    the rows already carry, and whether the late-minute fillability
    rule binds this dial. The step-18 filters (preregistered
    2026-11-19) ride as optional dial terms: min_side_prob refuses a
    trade whose taken side the model itself rates below it, and
    min_spread refuses a trade quoted tighter than it; a row that
    cannot prove a bound term does not pass it."""
    minutes: tuple[int, int]
    min_edge: float
    fill_checked: bool = False
    min_side_prob: float | None = None
    min_spread: float | None = None
    # Favourites only (2026-12-09): refuse a trade whose side costs less
    # than this at the decision (the long-shot end lost on oil).
    min_cost: float | None = None
    # A row rewrite run before every check (#633): returns the row the
    # candidate would have seen -- its own side, edge and pnl -- or None
    # when it cannot trade that row.
    transform: Callable[[dict], dict | None] | None = None
    # Buy this many minutes after the decision (Dec 1 price-moves read):
    # the trade is decided on its own minute, then priced at the ask
    # `late_min` minutes on, after the taker fee. No later quote, no trade.
    late_min: int = 0
    # A price-only rule (no model needed) scores every window, not just the
    # windows where the live model traded (2026-12-31, silver cheap-YES).
    price_only: bool = False


@dataclass(frozen=True)
class Candidate:
    default: Dial | None
    per_series: dict[str, Dial | None]
    # A candidate joining the family later scores only windows from
    # its own preregistration -- the rows it was selected on never
    # score it. The founding four keep the family's PREREG_AT.
    prereg_at: datetime = PREREG_AT
    # Set: the anytime band (edge_stats.first_verdict), widened for this many
    # tests, is the whole verdict, in place of criterion_met and the 60-day /
    # 300-trade stop (docs/superpowers/specs/2026-12-02-band-verdicts-amendment.md).
    band_family: int | None = None
    # The first day whose close the band is read on ("": every day).
    band_from: str = ""

    def dial_for(self, series: str) -> Dial | None:
        return self.per_series.get(series, self.default)


_LIVE = Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10)
_LATE = Dial((11, 13), 0.10, fill_checked=True)

CANDIDATES: dict[str, Candidate] = {
    # The live gate's minute at a 20c bar, every series.
    "v4-edge20-shadow": Candidate(
        default=Dial((LIVE_MINUTE, LIVE_MINUTE), 0.20), per_series={},
        band_family=BOARD_FAMILY, band_from=BAND_FROM),
    # The live gate's minute and bar with gold excluded (gold lost at
    # every timing on the forward record).
    "v4-no-gold-shadow": Candidate(
        default=_LIVE, per_series={GOLD: None}),
    # Minutes 11-13 at the live bar, every series, fill-checked.
    "v4-late-window-shadow": Candidate(default=_LATE, per_series={}),
    # Each series at its own best forward cell (Kevin's call,
    # 2026-11-13): gas keeps the live minute (late timing hurts it),
    # copper late needs the 20c bar, gold does not trade.
    "v4-per-commodity-shadow": Candidate(
        default=None,
        per_series={
            NATGAS: _LIVE,
            WTI: _LATE,
            BRENT: _LATE,
            SILVER: _LATE,
            COPPER: Dial((11, 13), 0.20, fill_checked=True),
            GOLD: None,
        }),
    # Step 18 (preregistered 2026-11-19, docs/superpowers/specs/
    # 2026-11-19-fifteen-oil-filters-prereg.md): the deep dive's two
    # oil filters as separate candidates on the live dial, oil series
    # only -- gas does not show the long-shot pattern. Each scores
    # from its own PREREG_AT below.
    "v4-side50-shadow": Candidate(
        default=None,
        per_series={WTI: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_side_prob=0.50),
                    BRENT: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_side_prob=0.50)},
        prereg_at=datetime(2026, 11, 19, 6, tzinfo=UTC),
        band_family=BOARD_FAMILY, band_from=BAND_FROM),
    "v4-spread3-shadow": Candidate(
        default=None,
        per_series={WTI: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_spread=0.03),
                    BRENT: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_spread=0.03)},
        prereg_at=datetime(2026, 11, 19, 6, tzinfo=UTC),
        band_family=BOARD_FAMILY, band_from=BAND_FROM),
}


# ------------------------------------------------- gas basis (#633)
# docs/superpowers/specs/2026-11-28-fifteen-gas-basis-prereg.md. The
# model reads Hyperliquid's gas perp; Kalshi settles on Pyth. The
# open-to-close basis change has an SD of 0.40x a typical 15-minute Pyth
# move (Nov 4-27, 1,788 windows), frozen here as GAS_BASIS_K.
GAS_BASIS_K = 0.40
GAS_MOVE_GATE = 0.5
GAS_PREREG_AT = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
GAS_BAND_FAMILY = 2             # the prereg's own family: these two candidates
SIDE50_LATE_PREREG_AT = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
SILVER_LATE_PREREG_AT = datetime(2026, 12, 9, 1, 0, tzinfo=UTC)
FAVOURITES_PREREG_AT = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
CHEAP_YES_PREREG_AT = datetime(2027, 1, 1, 3, 0, tzinfo=UTC)
CHEAP_YES_MAX_MID = 0.10
_N = __import__("statistics").NormalDist()


def _z_and_t(row: dict) -> tuple[float, float] | None:
    """The engine's z = log move / (sigma_1m * sqrt(T)) recovered from
    the stored prob_up, with T the minutes left (floored like the
    engine). None when the row has no prob_up."""
    from tradehub.engines.fifteen_min import MIN_REMAINING
    if row.get("prob_up") is None:
        return None
    p = min(max(float(row["prob_up"]), 1e-6), 1 - 1e-6)
    t = max(WINDOW_MINUTES - int(row["offset_min"]), MIN_REMAINING)
    return _N.inv_cdf(p), t


def basis_prob(row: dict, k: float = GAS_BASIS_K) -> float | None:
    """p' = Phi(z * sqrt(T / (T + 15 k^2))): the same move with the
    basis noise's variance added to the travel left."""
    zt = _z_and_t(row)
    if zt is None:
        return None
    z, t = zt
    return _N.cdf(z * math.sqrt(t / (t + WINDOW_MINUTES * k * k)))


def gas_basis_row(row: dict) -> dict | None:
    """The row re-picked at p' with its own quote: side, cost, net edge
    and pnl recomputed exactly as the offset track does."""
    from tradehub import oil_fifteen_rule as rule
    p = basis_prob(row)
    if p is None or row.get("outcome") is None:
        return None
    choice = rule.pick_net(p, yes_ask=row.get("yes_ask"), yes_bid=row.get("yes_bid"))
    if choice is None:
        return None
    side, cost, edge = choice
    return {**row, "prob_up": round(p, 5), "side": side, "side_cost": cost,
            "edge_net": edge, "pnl": rule.pnl(side, cost, int(row["outcome"]))}


def gas_move_gate_row(row: dict) -> dict | None:
    """The live row kept only when the move so far is at least half a
    full-window SD: |z| * sqrt(T / 15) >= 0.5."""
    zt = _z_and_t(row)
    if zt is None:
        return None
    z, t = zt
    return row if abs(z) * math.sqrt(t / WINDOW_MINUTES) >= GAS_MOVE_GATE else None



def cheap_yes_no_row(row: dict) -> dict | None:
    """Buy NO when YES is a long shot (mid <= 10c), whatever the model says
    (price-map lead, 2026-12-31): NO at 1 - yes_bid, fee-netted. edge_net is
    set to 1.0 so the dial's bar never filters; the price is the whole rule."""
    from tradehub import oil_fifteen_rule as rule
    bid, ask, outcome = row.get("yes_bid"), row.get("yes_ask"), row.get("outcome")
    if bid is None or ask is None or outcome is None or float(bid) <= 0:
        return None
    if (float(bid) + float(ask)) / 2 > CHEAP_YES_MAX_MID:
        return None
    cost = round(1 - float(bid), 4)
    return {**row, "side": "no", "side_cost": cost, "edge_net": 1.0,
            "pnl": rule.pnl("no", cost, int(outcome))}

CANDIDATES.update({
    "v6-gas-basis-shadow": Candidate(
        default=None,
        per_series={NATGAS: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, transform=gas_basis_row)},
        prereg_at=GAS_PREREG_AT, band_family=GAS_BAND_FAMILY),
    "v6-gas-move-gate-shadow": Candidate(
        default=None,
        per_series={NATGAS: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, transform=gas_move_gate_row)},
        prereg_at=GAS_PREREG_AT, band_family=GAS_BAND_FAMILY),
    # side50 decided at minute 5, bought at the minute-6 ask (prereg
    # docs/superpowers/specs/2026-12-01-side50-late-prereg.md): the one
    # model whose edge survived a late entry in the Dec 1 read.
    "v7-side50-late-shadow": Candidate(
        default=None,
        per_series={s: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_side_prob=0.50, late_min=1)
                    for s in (WTI, BRENT)},
        prereg_at=SIDE50_LATE_PREREG_AT, band_family=BOARD_FAMILY),
    # Silver alone at minutes 11-13 (Kevin, 2026-12-08; prereg
    # docs/superpowers/specs/2026-12-08-silver-late-prereg.md): the
    # dropped late-entry rule's best market, scored fresh. Picked as the
    # best of the board, so its band is widened for the whole board.
    "v8-silver-late-shadow": Candidate(
        default=None, per_series={SILVER: _LATE},
        prereg_at=SILVER_LATE_PREREG_AT, band_family=BOARD_FAMILY),
    # Oil favourites only (Kevin, 2026-12-09; prereg
    # docs/superpowers/specs/2026-12-09-oil-favourites-prereg.md): the
    # live dial, buying only a side that costs 50c or more. Picked from a
    # price-level read of the board's oil rows, so the band is board-wide.
    "v9-favourites-shadow": Candidate(
        default=None,
        per_series={s: Dial((LIVE_MINUTE, LIVE_MINUTE), 0.10, min_cost=0.50) for s in (WTI, BRENT)},
        prereg_at=FAVOURITES_PREREG_AT, band_family=BOARD_FAMILY),
    # Silver long-shot fade (Kevin, 2026-12-31; prereg
    # docs/superpowers/specs/2026-12-31-silver-cheap-yes-prereg.md): buy NO
    # when YES is priced 10c or less at minutes 2-5 (10-13 min before close).
    # Found on the price map (best of ~250 cells), so the band is board-wide.
    "v10-silver-cheap-yes-shadow": Candidate(
        default=None,
        per_series={SILVER: Dial((2, 5), 0.10, transform=cheap_yes_no_row, price_only=True)},
        prereg_at=CHEAP_YES_PREREG_AT, band_family=BOARD_FAMILY),
})


def criterion_met(n: int, low95: float | None, paired_low95: float | None) -> bool:
    """The frozen promotion criterion, the house shape (the oil shadow's
    fifteen_shadow.criterion_met is the same test at its own n=150):
    every leg must hold, and an unmeasurable leg never passes."""
    return (n >= PROMOTION_MIN_TRADES and low95 is not None and low95 > 0
            and paired_low95 is not None and paired_low95 > 0)


def _settled_trade(row: dict) -> bool:
    return (row.get("side") is not None and row.get("outcome") is not None
            and row.get("pnl") is not None)


def _close_dt(row: dict) -> datetime:
    return datetime.fromisoformat(str(row["close_time"]).replace("Z", "+00:00"))


def window_open(row: dict) -> datetime:
    return _close_dt(row) - timedelta(minutes=WINDOW_MINUTES)


def _filters_ok(row: dict, dial: Dial) -> bool:
    """The dial's step-18 filter terms against one row. A term the row
    cannot prove (a missing prob_up or quote) does not pass."""
    if dial.min_side_prob is not None:
        prob_up = row.get("prob_up")
        if prob_up is None:
            return False
        side_prob = float(prob_up) if row.get("side") == "yes" else 1.0 - float(prob_up)
        if side_prob < dial.min_side_prob:
            return False
    if dial.min_cost is not None:
        cost = row.get("side_cost")
        if cost is None or float(cost) < dial.min_cost:
            return False
    if dial.min_spread is not None:
        bid, ask = row.get("yes_bid"), row.get("yes_ask")
        if bid is None or ask is None or float(ask) - float(bid) < dial.min_spread:
            return False
    return True


def candidate_trade(rows: list[dict], candidate: Candidate,
                    series: str) -> dict | None:
    """The window's one trade under a candidate: the earliest settled
    trade row inside the series' entry minutes clearing its edge bar,
    or None when the dial never trades this series/window."""
    dial = candidate.dial_for(series)
    if dial is None:
        return None
    lo, hi = dial.minutes
    for row in sorted(rows, key=lambda r: int(r["offset_min"])):
        k = int(row["offset_min"])
        if dial.transform is not None and lo <= k <= hi:
            row = dial.transform(row)
            if row is None:
                continue
        if lo <= k <= hi and _settled_trade(row) \
                and float(row["edge_net"]) >= dial.min_edge \
                and _filters_ok(row, dial):
            return _late_row(rows, row, dial.late_min) if dial.late_min else row
    return None


def _late_row(rows: list[dict], row: dict, late: int) -> dict | None:
    """The decided row bought `late` minutes on: that minute's ask for
    the same side (1 - yes_bid for a NO), fee-netted pnl at that cost."""
    from tradehub import oil_fifteen_rule as rule
    k = int(row["offset_min"]) + late
    later = next((r for r in rows if int(r["offset_min"]) == k), None)
    if later is None or later.get("yes_bid") is None or later.get("yes_ask") is None:
        return None
    bid, ask = float(later["yes_bid"]), float(later["yes_ask"])
    cost = ask if row["side"] == "yes" else round(1 - bid, 4)
    if not 0.02 < cost < 0.98:
        return None
    return {**row, "offset_min": k, "yes_bid": bid, "yes_ask": ask,
            "side_cost": cost, "pnl": rule.pnl(row["side"], cost, int(row["outcome"]))}


def live_trade(rows: list[dict]) -> dict | None:
    """The paired baseline: the live gate's own decision on this grid --
    the offset_min == LIVE_MINUTE row when it is a settled trade, else
    no trade. (Not the earliest trade anywhere: the gate freezes at
    minute 5, so an earlier row is a trade it never took.)"""
    for row in rows:
        if int(row["offset_min"]) == LIVE_MINUTE and _settled_trade(row):
            return row
    return None


def demo_size(cost: float) -> int:
    """Contracts in the demo's 1% order at `cost`, at the family's
    frozen starting terms (see DEMO_START_BALANCE_USD)."""
    return max(1, math.floor(DEMO_START_BALANCE_USD * DEMO_BUDGET_PCT / cost))


def _et_day(row: dict) -> str:
    return _close_dt(row).astimezone(_ET).date().isoformat()


def evaluate(rows: list[dict], version: str, *, now: datetime,
             fills: dict | None = None) -> dict[str, Any]:
    """Score one candidate over the forward offset rows. `rows` is the
    raw fifteen_window_offsets read; only settled windows with
    window_open >= PREREG_AT count. `fills` maps
    (series, close_time_iso, offset_min) -> {"yes": size|None,
    "no": size|None} from the minute tape; a fill-checked trade with
    no measurement is fill-unknown and its window leaves scoring
    entirely, while a measured size below the demo's need means the
    candidate simply does not trade that window. Pure: no I/O."""
    candidate = CANDIDATES[version]
    windows: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        if window_open(row) < candidate.prereg_at:
            continue
        windows.setdefault((row["series"], row["target"]), []).append(row)

    trades: list[tuple[tuple[str, str], float]] = []
    deltas: list[tuple[tuple[str, str], float]] = []
    by_series: dict[str, list[tuple[tuple[str, str], float]]] = {}
    considered = 0
    fill_unknown = 0
    fill_short = 0
    for (series, _target), wrows in sorted(windows.items()):
        if not any(_settled_trade(r) for r in wrows):
            continue  # nothing settled here yet: not a scored window
        considered += 1
        mine = candidate_trade(wrows, candidate, series)
        live = live_trade(wrows)
        if mine is not None and candidate.dial_for(series).fill_checked:
            key = (series, str(mine["close_time"]), int(mine["offset_min"]))
            sizes = (fills or {}).get(key)
            size = sizes.get(mine["side"]) if sizes else None
            if size is None:
                fill_unknown += 1
                continue  # unmeasured: the window leaves scoring
            if float(size) < demo_size(float(mine["side_cost"])):
                fill_short += 1
                mine = None  # measured, too thin: no trade that window
        if mine is None and live is None:
            continue
        day = _et_day((mine or live))
        cluster = (series, day)
        my_pnl = float(mine["pnl"]) if mine is not None else 0.0
        live_pnl = float(live["pnl"]) if live is not None else 0.0
        if mine is not None:
            trades.append((cluster, my_pnl))
            by_series.setdefault(series, []).append((cluster, my_pnl))
        deltas.append((cluster, my_pnl - live_pnl))

    n = len(trades)
    mean = sum(x for _c, x in trades) / n if n else None
    low95 = clustered_low95(trades) if n else None
    paired_low95 = clustered_low95(deltas) if deltas else None
    eligible = criterion_met(n, low95, paired_low95)
    days_run = (now - candidate.prereg_at).days
    killed = not eligible and (days_run >= STOP_DAYS or n >= STOP_TRADES)
    band = None
    if candidate.band_family is not None:
        band = band_read([(day, x) for (_s, day), x in trades],
                         candidate.band_family, candidate.band_from)
        eligible, killed = band["verdict"] == "promote", band["verdict"] == "drop"
    return {
        "version": version,
        "windows": considered,
        "trades": n,
        "net_per_contract": round(mean, 4) if mean is not None else None,
        "low95": round(low95, 4) if low95 is not None else None,
        "paired_windows": len(deltas),
        "paired_low95": round(paired_low95, 4) if paired_low95 is not None else None,
        "by_series": {
            s: {"trades": len(ts),
                "net_per_contract": round(sum(x for _c, x in ts) / len(ts), 4),
                "low95": (round(v, 4) if (v := clustered_low95(ts)) is not None else None)}
            for s, ts in sorted(by_series.items())},
        "fill_unknown": fill_unknown,
        "fill_short": fill_short,
        "band": band,
        "eligible": eligible,
        "killed": killed,
        "days_run": max(days_run, 0),
    }


# ------------------------------------------------- raw-rule oil shadows
# Preregistered filters over the RAW oil rule's own decisions
# (oil_fifteen_rule.pick at the first frozen read, the halt excluded --
# what kalshi_live_lane.raw_open_decisions trades), each graded against
# that unfiltered rule. Not Dials: they read the journal's first-frozen
# forecasts, not the offset grid, so they live beside CANDIDATES rather
# than in it (the demo lane reads CANDIDATES; none reaches any order
# path). Recomputed read-only from frozen journal rows, like the live
# record. One RawShadow per prereg; RAW_SHADOWS registers them.

RAW_SERIES = {WTI: ("oil_wti_15m", "wti-15m-v2"),
              BRENT: ("oil_brent_15m", "brent-15m-v2")}


@dataclass(frozen=True)
class RawShadow:
    """version, board label, PREREG_AT, and skip(decision) -> None to
    keep the raw buy or a reason to drop it. The decision carries side,
    cost, p, p_now, p_prev."""
    version: str
    label: str
    prereg_at: datetime | None
    skip: Callable[[dict], str | None]


def trend_skip_reason(side: str, p_now: Any, p_prev: Any) -> str | None:
    """None keeps the raw decision; otherwise why the filter drops it.
    m15 = ln(p_now / p_prev): YES needs m15 > 0, NO needs m15 < 0."""
    if p_now is None or p_prev is None or float(p_now) <= 0 or float(p_prev) <= 0:
        return "no_m15"
    m15 = math.log(float(p_now) / float(p_prev))
    if m15 == 0:
        return "flat_m15"
    return None if (side == "yes") == (m15 > 0) else "disagrees"


def gap_skip_reason(side: str, p: float, cost: float) -> str | None:
    """oil-big-gap-v1: keep only when the chosen side's model probability
    beats its frozen ask by 15+ points (rounded, so 0.15 is never lost to
    float noise)."""
    side_p = p if side == "yes" else 1 - p
    return None if round(side_p - cost, 6) >= 0.15 else "gap_below_15"


# oil-trend-agree-v1 (docs/superpowers/specs/2026-11-24-oil-trend-agree-v1-prereg.md).
# Fixed before merge (Claude's review, 2026-11-24): the first window opening
# at 18:00 UTC on Nov 24, after this PR deploys. Nothing before it counts.
TREND = RawShadow("oil-trend-agree-v1", "Trend-agree v1 (vs raw rule)",
                  datetime(2026, 11, 24, 18, 0, tzinfo=UTC),
                  lambda d: trend_skip_reason(d["side"], d["p_now"], d["p_prev"]))
# oil-big-gap-v1 (docs/superpowers/specs/2026-11-24-oil-big-gap-v1-prereg.md).
BIG_GAP = RawShadow("oil-big-gap-v1", "Big-gap v1 (vs raw rule)",
                    datetime(2026, 11, 24, 21, 0, tzinfo=UTC),
                    lambda d: gap_skip_reason(d["side"], d["p"], d["cost"]))


# -- side50 sub-shadows (docs/superpowers/specs/2026-12-08-side50-news-offhours-prereg.md) --
# Both start from the live lane's side50 pick (pick_net, side prob >= 0.50) at the frozen
# quotes and keep a subset. Fixed before merge, from the windows opening at PREREG on.
SIDE50_PREREG_AT = datetime(2026, 12, 9, 0, 0, tzinfo=UTC)
WEATHER_MIN_HEADLINES = 5   # the study's top quarter (75th pct = 5, Nov 19-Dec 6 windows)
ON_HOURS = (8, 17)          # ET weekday hours [8:00, 17:00) count as on-hours


def side50_skip_reason(d: dict) -> str | None:
    """None when the live lane's side50 rule buys this window on the same side."""
    from tradehub import oil_fifteen_rule as rule
    choice = rule.pick_net(d["p"], yes_ask=d.get("yes_ask"), yes_bid=d.get("yes_bid"))
    if choice is None or choice[0] != d["side"]:
        return "not_side50"
    return None if (d["p"] if d["side"] == "yes" else 1 - d["p"]) >= 0.50 else "not_side50"


def offhours_skip_reason(d: dict) -> str | None:
    """Keep side50 buys whose window opens outside weekday 08:00-17:00 ET."""
    if (why := side50_skip_reason(d)):
        return why
    et = datetime.fromisoformat(d["window_open"]).astimezone(_ET)
    on = et.weekday() < 5 and ON_HOURS[0] <= et.hour < ON_HOURS[1]
    return "on_hours" if on else None


def weather_skip_reason(d: dict) -> str | None:
    """Keep side50 buys after a prior hour with 5+ weather/natgas energy headlines
    (GKG buckets open-75m..open-15m, only rows stored by the freeze)."""
    if (why := side50_skip_reason(d)):
        return why
    n = d.get("weather_prior_hour")
    if n is None:
        return "no_news"
    return None if n >= WEATHER_MIN_HEADLINES else "weather_light"


# news spec N4 (docs/superpowers/specs/2026-12-08-side50-news-loud-calm-prereg.md): the study's
# top quarter of prior hours over Nov 19-Dec 6 windows, either count makes the hour loud.
LOUD_MIN_HEADLINES = 45
LOUD_MIN_CONFLICT = 15


def prior_hour_counts(news: list[dict] | None, opened: datetime, frozen_at: str) -> tuple[int, int] | None:
    """(strict energy headlines, conflict ones) in buckets open-75m..open-15m stored by the freeze."""
    if news is None:
        return None
    lo, hi = opened - timedelta(minutes=75), opened - timedelta(minutes=15)
    froze = datetime.fromisoformat(str(frozen_at).replace("Z", "+00:00"))
    n = c = 0
    for a in news:
        t = datetime.fromisoformat(str(a["t"]).replace("Z", "+00:00"))
        seen = datetime.fromisoformat(str(a["seen_at"]).replace("Z", "+00:00"))
        if lo <= t <= hi and seen <= froze:
            n += 1
            c += "conflict" in (a.get("topics") or [])
    return n, c


def _loud(d: dict) -> bool | None:
    counts = d.get("prior_hour")
    if counts is None:
        return None
    return counts[0] >= LOUD_MIN_HEADLINES or counts[1] >= LOUD_MIN_CONFLICT


def calm_skip_reason(d: dict) -> str | None:
    """Keep side50 buys after a calm prior hour (not loud)."""
    if (why := side50_skip_reason(d)):
        return why
    loud = _loud(d)
    return "no_news" if loud is None else ("loud" if loud else None)


def loud_skip_reason(d: dict) -> str | None:
    """Keep side50 buys after a loud prior hour: the mirror of calm-only."""
    if (why := side50_skip_reason(d)):
        return why
    loud = _loud(d)
    return "no_news" if loud is None else (None if loud else "calm")


OFF_HOURS = RawShadow("side50-offhours-v1", "Side50 off-hours v1 (vs raw rule)",
                      SIDE50_PREREG_AT, offhours_skip_reason)
NEWS_WEATHER = RawShadow("side50-news-weather-v1", "Side50 after weather news v1 (vs raw rule)",
                         SIDE50_PREREG_AT, weather_skip_reason)
NEWS_CALM = RawShadow("side50-calm-only-v1", "Side50 after a calm news hour v1 (vs raw rule)",
                      SIDE50_PREREG_AT, calm_skip_reason)
NEWS_LOUD = RawShadow("side50-loud-only-v1", "Side50 after a loud news hour v1 (vs raw rule)",
                      SIDE50_PREREG_AT, loud_skip_reason)
RAW_SHADOWS = (TREND, BIG_GAP, OFF_HOURS, NEWS_WEATHER, NEWS_CALM, NEWS_LOUD)
TREND_VERSION, TREND_PREREG_AT = TREND.version, TREND.prereg_at
TREND_SERIES = RAW_SERIES


def fee_ceil(cost: float) -> float:
    """Kalshi's taker fee for one contract, rounded up to the cent."""
    return math.ceil(round(0.07 * cost * (1 - cost) * 100, 6)) / 100


def _floor15(iso: str) -> datetime:
    t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    return t.replace(minute=t.minute - t.minute % int(WINDOW_MINUTES), second=0, microsecond=0)


def weather_prior_hour(news: list[dict] | None, opened: datetime, frozen_at: str) -> int | None:
    """Strict weather/natgas headlines in buckets open-75m..open-15m that were stored by the
    freeze. None without a news read (the shadow then skips: no_news)."""
    if news is None:
        return None
    lo, hi = opened - timedelta(minutes=75), opened - timedelta(minutes=15)
    froze = datetime.fromisoformat(str(frozen_at).replace("Z", "+00:00"))
    n = 0
    for a in news:
        t = datetime.fromisoformat(str(a["t"]).replace("Z", "+00:00"))
        seen = datetime.fromisoformat(str(a["seen_at"]).replace("Z", "+00:00"))
        n += lo <= t <= hi and seen <= froze
    return n


def raw_decisions(shadow: RawShadow, rows: list[dict], settled: dict[str, int], series: str,
                  prereg_at: datetime | None = None, news: list[dict] | None = None) -> list[dict]:
    """Every raw-rule buy on one oil series from prereg_at on, each
    marked kept (action buy) or dropped (action skip, with its reason).
    `rows` are the series' journal forecasts (any order, any number of
    freezes per target); `settled` maps target -> outcome. Pure."""
    from tradehub import oil_fifteen_rule as rule
    prereg_at = prereg_at or shadow.prereg_at
    if prereg_at is None or series not in RAW_SERIES:
        return []
    first: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: str(r["frozen_at"])):
        first.setdefault(r["target"], r)
    by_open = {}
    for r in first.values():
        by_open.setdefault(_floor15(r["frozen_at"]), r)
    out = []
    for opened, r in sorted(by_open.items()):
        if opened < prereg_at or rule.in_halt(str(r["frozen_at"])):
            continue
        pay = r.get("payload") or {}
        p = float(r["probability"])
        choice = rule.pick(p, yes_ask=pay.get("yes_ask"), yes_bid=pay.get("yes_bid"))
        if choice is None:
            continue
        side, cost = choice
        prev = by_open.get(opened - timedelta(minutes=WINDOW_MINUTES))
        p_now, p_prev = pay.get("price"), (prev.get("payload") or {}).get("price") if prev else None
        outcome = settled.get(r["target"])
        won = outcome == (1 if side == "yes" else 0)
        d = {"series": series, "target": r["target"], "frozen_at": r["frozen_at"],
             "window_open": opened.isoformat(),
             "close_time": (opened + timedelta(minutes=WINDOW_MINUTES)).isoformat(),
             "side": side, "cost": cost, "p": p,
             "yes_ask": pay.get("yes_ask"), "yes_bid": pay.get("yes_bid"),
             "weather_prior_hour": weather_prior_hour(news, opened, r["frozen_at"]),
             "prior_hour": prior_hour_counts(news, opened, r["frozen_at"]),
             "p_now": p_now, "p_prev": p_prev,
             "outcome": outcome,
             "pnl": None if outcome is None
             else round(float(won) - cost - fee_ceil(cost), 4)}
        reason = shadow.skip(d)
        d.update(action="skip" if reason else "buy", reason=reason)
        out.append(d)
    return out


def raw_evaluate(shadow: RawShadow, decisions: list[dict], *, now: datetime) -> dict[str, Any]:
    """The grade over settled decisions: the anytime band on the kept trades
    decides (2026-12-03 amendment). Reported beside it, not required: their
    day-clustered low95, and the paired gain per window against the
    UNFILTERED raw rule (kept: 0; dropped: minus the raw trade's pnl)."""
    settled = [d for d in decisions if d["pnl"] is not None]
    kept = [(_et_day(d), d["pnl"]) for d in settled if d["action"] == "buy"]
    deltas = [(_et_day(d), 0.0 if d["action"] == "buy" else -d["pnl"]) for d in settled]
    n = len(kept)
    low95 = clustered_low95(kept) if n else None
    paired = clustered_low95(deltas) if deltas else None
    band = band_read(kept, BOARD_FAMILY, BAND_FROM)
    skips: dict[str, int] = {}
    for d in decisions:
        if d["reason"]:
            skips[d["reason"]] = skips.get(d["reason"], 0) + 1
    return {"version": shadow.version,
            "prereg_at": shadow.prereg_at.isoformat() if shadow.prereg_at else None,
            "baseline": "the unfiltered raw oil rule",
            "windows": len(settled), "trades": n,
            "net_per_contract": round(sum(x for _d, x in kept) / n, 4) if n else None,
            "low95": round(low95, 4) if low95 is not None else None,
            "paired_windows": len(deltas),
            "paired_low95": round(paired, 4) if paired is not None else None,
            "skips": skips,
            "band": band,
            "eligible": band["verdict"] == "promote",
            "killed": band["verdict"] == "drop",
            "days_run": max((now - shadow.prereg_at).days, 0) if shadow.prereg_at else 0}


def raw_read(shadow: RawShadow, supa) -> dict[str, list[dict]]:
    """Per series, raw_decisions over the journal since one window
    before the shadow's PREREG_AT. Read-only; empty until it is set."""
    from tradehub.journal import store
    if shadow.prereg_at is None:
        return {s: [] for s in RAW_SERIES}
    since = (shadow.prereg_at - timedelta(minutes=WINDOW_MINUTES)).isoformat()
    news = (_weather_news(supa, shadow.prereg_at - timedelta(hours=2)) if shadow is NEWS_WEATHER
            else _strict_news(supa, shadow.prereg_at - timedelta(hours=2))
            if shadow in (NEWS_CALM, NEWS_LOUD) else None)
    out = {}
    for series, (name, version) in RAW_SERIES.items():
        rows = store.select_all(
            supa, store.FORECASTS,
            lambda q, n=name, v=version: q.eq("forecaster", n).eq("forecaster_version", v)
            .gte("frozen_at", since), ("id",))
        settled = store.fetch_settlements(supa, [r["target"] for r in rows]) if rows else {}
        out[series] = raw_decisions(shadow, rows, settled, series, news=news)
    return out


def _weather_news(supa, since: datetime) -> list[dict] | None:
    """Strict weather/natgas headlines since `since` (t, seen_at only); None on a failed read,
    so those windows skip as no_news instead of reading as a light hour."""
    from tradehub.journal import store
    try:
        return store.select_all(
            supa, "news_energy_articles",
            lambda q: q.eq("strict", True).contains("topics", ["weather"]).gte("t", since.isoformat()),
            ("id",), columns="t,seen_at")
    except Exception:  # noqa: BLE001
        return None


def _strict_news(supa, since: datetime) -> list[dict] | None:
    """Strict energy headlines since `since` (t, seen_at, topics); None on a failed read."""
    from tradehub.journal import store
    try:
        return store.select_all(
            supa, "news_energy_articles",
            lambda q: q.eq("strict", True).gte("t", since.isoformat()),
            ("id",), columns="t,seen_at,topics")
    except Exception:  # noqa: BLE001
        return None


trend_decisions = partial(raw_decisions, TREND)
trend_evaluate = partial(raw_evaluate, TREND)
trend_read = partial(raw_read, TREND)
