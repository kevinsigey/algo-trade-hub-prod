"""Oil stop-loss at 35c: paper shadow test (#647; prereg in
docs/superpowers/specs/2026-12-03-oil-stop-loss-shadow-prereg.md).

Every WTI and Brent 15-minute trade the gated rule takes is replayed on
the recorded Kalshi top of book: once our side's bid touches 35c, sell at
the bid recorded one second later, else hold to the close. The paired
difference against holding the same trade decides. Recorded only: no
orders, no table. The job is tradehub/scripts/oil_stop_loss_run.py.
"""

from __future__ import annotations

import glob
import os
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import chain
from typing import Any

from tradehub import edge_stats
from tradehub import oil_fifteen_rule as rule
from tradehub.scripts.tick_recorder import read_lines

PREREG_AT = datetime(2026, 12, 5, tzinfo=UTC)
SERIES = ("KXWTI15M", "KXBRENT15M")
GATE_VERSION = "v1"
STOP = 0.35
DELAY_NS = 1_000_000_000
# Longer silence than this across every recorded market is a hole in the tape.
# ponytail: a reconnect shorter than this isn't seen; the raw feed's own
# connect/drop events would show it, but it is ~10x the data and kept 3 days.
GAP_NS = 15_000_000_000
UNSETTLED_AFTER = timedelta(days=4)  # the decision table stops updating outcomes after 3
TERMINAL = {"promote": "eligible", "drop": "killed"}


def _dt(value: Any) -> datetime:
    return datetime.fromisoformat(str(value))


def _ns(value: Any) -> int:
    return int(_dt(value).timestamp() * 1e9)


def hour_ticks(root: str, when: datetime) -> Iterator[dict]:
    """The kalshi_top records of one UTC hour, oldest first. One file per
    recorder run, ordered by first record: the name carries only the run's
    start time of day, so yesterday's 23:55 run sorts after a 03:31 restart."""
    hour = when.astimezone(UTC).strftime("%Y-%m-%dT%H")
    paths = glob.glob(os.path.join(root, "kalshi_top", f"{hour}.*.jsonl.gz"))
    for path in sorted(paths, key=lambda p: next(read_lines(p), {"recv_ns": 0})["recv_ns"]):
        yield from read_lines(path)


def replay(ticks: Iterable[dict], ticker: str, side: str, entry: int, close: int) -> dict[str, Any]:
    """What the stop does on one trade. status is:
      no_stop  our side's bid was already at or under the stop at entry
      gap      a hole in the tape hides the entry quote, the touch or the fill
      held     the bid never touched the stop with time left to sell
      no_bid   touched, but nobody bid for a contract a second later: held
      stopped  sold at `fill`, with `fill_size` contracts bid"""
    prev = quote = touch = None  # quote is our side's (bid, size)
    armed = False
    for rec in chain(ticks, [{"recv_ns": close}]):
        ns = min(rec["recv_ns"], close)
        if ns > entry and not armed:
            if quote is None:
                return {"status": "gap"}
            if quote[0] is not None and quote[0] <= STOP:
                return {"status": "no_stop"}
            armed = True
        if armed and ns - prev > GAP_NS:
            return {"status": "gap"}
        if touch is not None and ns > touch + DELAY_NS:
            bid, size = quote
            if bid is None or size < 1:
                return {"status": "no_bid"}
            return {"status": "stopped", "fill": bid, "fill_size": size, "touch_ns": touch}
        if ns >= close:
            break
        prev = ns
        if rec.get("tk") == ticker and "bid" in rec:
            if side == "yes":
                quote = rec["bid"], rec["bid_sz"]
            else:
                quote = None if rec["ask"] is None else round(1 - rec["ask"], 4), rec["ask_sz"]
            if (armed and touch is None and quote[0] is not None and quote[0] <= STOP
                    and ns + DELAY_NS < close):
                touch = ns
    return {"status": "held"}


def score(decision: dict, root: str, now: datetime) -> dict[str, Any] | None:
    """The permanent row for one gated buy, or None while it waits to settle."""
    d = decision
    row = {k: d[k] for k in ("series", "target", "side", "cost", "frozen_at", "close_time")}
    if d.get("outcome") is None:
        return {**row, "status": "unsettled"} if now - _dt(d["close_time"]) > UNSETTLED_AFTER else None
    side, cost, outcome = d["side"], float(d["cost"]), int(d["outcome"])
    got = ({"status": "no_stop"} if cost <= STOP else
           replay(hour_ticks(root, _dt(d["frozen_at"])), d["target"].removeprefix("kalshi:"),
                  side, _ns(d["frozen_at"]), _ns(d["close_time"])))
    hold = rule.pnl(side, cost, outcome)
    row |= {"outcome": outcome, "hold_pnl": hold, **got}
    if got["status"] in ("held", "no_bid"):
        row["stop_pnl"] = hold
    elif got["status"] == "stopped":
        row["stop_pnl"] = round(got["fill"] - rule.fee(got["fill"]) - cost - rule.fee(cost), 4)
    if "stop_pnl" in row:
        row["diff"] = round(row["stop_pnl"] - hold, 4)
    return row


def band_state(scored: list[dict], waiting: list[dict], prior: dict | None, key: str,
               min_edge: float) -> dict[str, Any]:
    """The band on row[key] and its terminal verdict. The verdict reads trades
    by window close up to the first one still waiting to settle, so a late
    settlement never reshuffles it; once reached it stands."""
    def items(part: list[dict]) -> list[tuple[str, float]]:
        return [(_dt(r["close_time"]).astimezone(rule.NY).date().isoformat(), r[key]) for r in part]

    stats = edge_stats.cluster_stats(items(scored))
    lo, hi = edge_stats.band(*stats) if stats else (None, None)
    if prior and prior.get("state") in TERMINAL.values():
        state, at = prior["state"], prior["verdict_trades"]
    else:
        first = min((_dt(d["close_time"]) for d in waiting), default=None)
        got, at = edge_stats.first_verdict(
            items([r for r in scored if first is None or _dt(r["close_time"]) < first]), min_edge=min_edge)
        state = TERMINAL.get(got, "recording")
    return {"state": state, "verdict_trades": at,
            "band_lo_cents": None if lo is None else round(lo * 100, 2),
            "band_hi_cents": None if hi is None else round(hi * 100, 2)}


def mean_cents(rows: list[dict], key: str) -> float | None:
    return round(sum(r[key] for r in rows) / len(rows) * 100, 2) if rows else None


def count_status(rows: list[dict]) -> dict[str, int]:
    return dict(Counter(r["status"] for r in rows))


def summary(rows: list[dict], waiting: list[dict], prior: dict | None = None) -> dict[str, Any]:
    """Counts, means (cents) and the terminal band verdict on `diff`."""
    scored = [r for r in rows if "diff" in r]
    return {**band_state(scored, waiting, prior, "diff", 0.0), "n": len(scored), "waiting": len(waiting),
            "by_status": count_status(rows), "diff_cents": mean_cents(scored, "diff"),
            "hold_cents": mean_cents(scored, "hold_pnl"), "stop_cents": mean_cents(scored, "stop_pnl")}


def update(prev: dict | None, decisions: list[dict], root: str, now: datetime,
           score=score, summary=summary) -> dict[str, Any]:
    """The next payload: every stored row kept as it is, new trades added.
    oil_real_ask passes its own score and summary."""
    rows = list((prev or {}).get("trades", []))
    done = {r["target"] for r in rows}
    waiting = []
    for d in sorted(decisions, key=lambda d: (str(d["close_time"]), d["target"])):
        if d["target"] in done or _dt(d["window_open"]) < PREREG_AT:
            continue
        row = score(d, root, now)
        if row is None:
            waiting.append(d)
        else:
            rows.append(row)
    return {"prereg_at": PREREG_AT.isoformat(),
            "summary": summary(rows, waiting, (prev or {}).get("summary")), "trades": rows}
