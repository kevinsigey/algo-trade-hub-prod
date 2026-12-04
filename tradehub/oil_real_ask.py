"""Oil at the price we could really have paid: paper shadow test (prereg in
docs/superpowers/specs/2026-12-04-oil-real-ask-shadow-prereg.md).

The main rule's record buys at the quote saved with the forecast, which is
often 30-45 s old. This scores the same WTI and Brent decisions at the
recorded Kalshi top of book SEND_NS after the decision, when the live lane's
order goes out, and only where the lane's own checks would still buy.
Recorded only: no orders, no table. Runs in scripts/oil_stop_loss_run.py.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from tradehub import edge_stats
from tradehub import oil_fifteen_rule as rule
from tradehub import oil_stop_loss as osl

NAME = "oil_real_ask"
SEND_NS = 7_000_000_000   # decision to order, measured on the live lane since the 10 s loop
MAX_RISE = 0.03           # the live lane's slippage cap over the recorded price


def quote_at(ticks: Iterable[dict], ticker: str, at: int) -> dict | None:
    """The market's last top of book by `at`, or None when there is none, or a
    hole in the tape (every market silent, osl.GAP_NS) came after it."""
    prev = quote = None
    for rec in ticks:
        if rec["recv_ns"] > at:
            return quote if prev is not None and rec["recv_ns"] - prev <= osl.GAP_NS else None
        if prev is not None and rec["recv_ns"] - prev > osl.GAP_NS:
            quote = None  # from before a hole: it may have moved unseen
        prev = rec["recv_ns"]
        if rec.get("tk") == ticker and "bid" in rec:
            quote = rec
    return None  # the tape ends before the order would have gone out


def score(decision: dict, root: str, now: datetime) -> dict[str, Any] | None:
    """The permanent row for one gated buy, or None while it waits to settle.
    status: bought (scored), edge_gone, price_ran, no_quote (nobody selling a
    whole contract at a tradeable price), gap, unsettled. `real_pnl` is there
    whenever an ask was, bought or not; `pnl` only on the trades bought."""
    d = decision
    row = {k: d[k] for k in ("series", "target", "side", "cost", "model_prob", "frozen_at", "close_time")}
    if d.get("outcome") is None:
        return {**row, "status": "unsettled"} if now - osl._dt(d["close_time"]) > osl.UNSETTLED_AFTER else None
    side, cost, outcome = d["side"], float(d["cost"]), int(d["outcome"])
    row |= {"outcome": outcome, "recorded_pnl": rule.pnl(side, cost, outcome)}
    q = quote_at(osl.hour_ticks(root, osl._dt(d["frozen_at"])), d["target"].removeprefix("kalshi:"),
                 osl._ns(d["frozen_at"]) + SEND_NS)
    if q is None:
        return {**row, "status": "gap"}
    edges = rule.net_edges(float(d["model_prob"]), yes_ask=q["ask"], yes_bid=q["bid"])
    if edges is None or (q["ask_sz"] if side == "yes" else q["bid_sz"]) < 1:
        return {**row, "status": "no_quote"}
    ask, edge = (q["ask"], edges[0]) if side == "yes" else (round(1 - q["bid"], 4), edges[1])
    row |= {"ask": ask, "real_pnl": rule.pnl(side, ask, outcome)}
    if edge < rule.MIN_EDGE - 1e-9:
        return {**row, "status": "edge_gone"}
    if ask - cost > MAX_RISE + 1e-9:
        return {**row, "status": "price_ran"}
    return {**row, "status": "bought", "pnl": row["real_pnl"]}


def summary(rows: list[dict], waiting: list[dict], prior: dict | None = None) -> dict[str, Any]:
    """Counts, means (cents) and the terminal band verdict on the trades bought.
    recorded_cents and all_cents are the same decisions, at the saved price and
    at the real ask, whether or not the lane would still have bought."""
    bought = [r for r in rows if "pnl" in r]
    priced = [r for r in rows if "real_pnl" in r]
    return {**osl.band_state(bought, waiting, prior, "pnl", edge_stats.MIN_EDGE),
            "n": len(bought), "waiting": len(waiting), "by_status": osl.count_status(rows),
            "net_cents": osl.mean_cents(bought, "pnl"), "priced": len(priced),
            "recorded_cents": osl.mean_cents(priced, "recorded_pnl"),
            "all_cents": osl.mean_cents(priced, "real_pnl")}
