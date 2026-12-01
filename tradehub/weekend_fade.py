"""Weekend fade: paper shadow test (#640; prereg in
docs/superpowers/specs/2026-11-28-weekend-fade-prereg.md).

After a weekend or holiday, trade SPY (primary) and QQQ (secondary)
open-to-close AGAINST BTC's move while stocks were closed. Recorded
only: no orders, no table. The record is rebuilt from public data by a
daily job and served as the "weekend_fade" snapshot. Scoring is pure;
the fetchers sit at the bottom.
"""

from __future__ import annotations

import math
import statistics
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from tradehub.journal.nyse import is_session

ET = ZoneInfo("America/New_York")
PREREG_AT = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
THRESHOLD_PCT = 0.5
COST_PCT = 0.02
SYMBOLS = ("SPY", "QQQ")
PRIMARY = "SPY"
VERDICT_AT = 40
KILL_AT = 60
Z_ONE_SIDED = 1.645


def previous_session(day: date) -> date:
    d = day - timedelta(days=1)
    while not is_session(d):
        d -= timedelta(days=1)
    return d


def qualifying_sessions(start: date, end: date) -> list[tuple[date, date]]:
    """(session, previous session) for each NYSE session in [start, end]
    that follows a closure of two or more nights (previous session 3+
    calendar days earlier)."""
    out, d = [], start
    while d <= end:
        if is_session(d):
            prev = previous_session(d)
            if (d - prev).days >= 3:
                out.append((d, prev))
        d += timedelta(days=1)
    return out


def anchors(session: date, prev: date) -> tuple[int, int]:
    """Open times (epoch s) of the hourly candles ENDING at the previous
    session's 4:00 PM ET and at the session's 9:00 AM ET."""
    t0 = datetime(prev.year, prev.month, prev.day, 16, tzinfo=ET) - timedelta(hours=1)
    t1 = datetime(session.year, session.month, session.day, 9, tzinfo=ET) - timedelta(hours=1)
    return int(t0.timestamp()), int(t1.timestamp())


def btc_move_pct(session: date, prev: date, closes: dict[int, float]) -> float | None:
    """BTC's % move between the two anchor candles' closes; None when
    either anchor is missing (never a zero)."""
    a, b = anchors(session, prev)
    if not closes.get(a) or not closes.get(b):
        return None
    return (closes[b] / closes[a] - 1) * 100


def trade(session: date, prev: date, closes: dict[int, float],
          bars: dict[str, dict[date, tuple[float, float]]], source: str) -> dict[str, Any]:
    """One qualifying session: BTC's move, and per symbol the faded
    open-to-close P&L in % net of COST_PCT (absent when it does not
    trade). skip names why nothing traded."""
    move = btc_move_pct(session, prev, closes)
    row: dict[str, Any] = {"session": session.isoformat(), "prev": prev.isoformat(),
                           "source": source, "btc_move_pct": None if move is None else round(move, 4),
                           "pnl_pct": {}, "skip": None}
    if move is None:
        row["skip"] = "missing_anchor"
        return row
    if abs(move) <= THRESHOLD_PCT:
        row["skip"] = "below_threshold"
        return row
    sign = -1.0 if move > 0 else 1.0  # up -> short, down -> long
    for sym in SYMBOLS:
        bar = bars.get(sym, {}).get(session)
        if bar and bar[0] > 0:
            row["pnl_pct"][sym] = round(sign * (bar[1] / bar[0] - 1) * 100 - COST_PCT, 4)
    if not row["pnl_pct"]:
        row["skip"] = "missing_bar"
    return row


def _stats(pnls: list[float]) -> tuple[float | None, float | None, float | None]:
    n = len(pnls)
    mean = sum(pnls) / n if n else None
    se = statistics.stdev(pnls) / math.sqrt(n) if n >= 2 else None
    lower = mean - Z_ONE_SIDED * se if se is not None else None
    return mean, se, lower


def gate_state(pnls: list[float]) -> str:
    """The frozen verdict, read only at fixed checkpoints over the
    chronological record: the first 40 trades (eligible, or killed when
    the mean is <= 0), else the first 60 (eligible or killed). Those
    prefixes never change once recorded, so a verdict is terminal."""
    for at in (VERDICT_AT, KILL_AT):
        if len(pnls) < at:
            return "recording"
        mean, _se, lower = _stats(pnls[:at])
        if mean > 0 and lower > 0:
            return "eligible"
        if at == VERDICT_AT and mean <= 0:
            return "killed"
    return "killed"


def summary(pnls: list[float]) -> dict[str, Any]:
    """n, mean, SE and one-sided 95% lower bound over the whole record,
    plus the frozen gate state (gate_state)."""
    mean, se, lower = _stats(pnls)
    r = lambda v: None if v is None else round(v, 4)  # noqa: E731
    return {"n": len(pnls), "mean_pct": r(mean), "se_pct": r(se), "lower95_pct": r(lower),
            "state": gate_state(pnls)}


def record(rows: list[dict]) -> dict[str, Any]:
    by_sym = {s: [r["pnl_pct"][s] for r in rows if s in r["pnl_pct"]] for s in SYMBOLS}
    out = {s.lower(): summary(p) for s, p in by_sym.items()}
    for s, p in by_sym.items():
        out[s.lower()]["win_rate"] = round(sum(x > 0 for x in p) / len(p), 4) if p else None
    out["sessions"] = rows
    return out


def build(now: datetime, *, start: date, end: date, fetch_closes, fetch_bars) -> dict[str, Any]:
    """The record over qualifying sessions in [start, end] whose close
    has passed. fetch_closes(t0, t1) -> (closes, source);
    fetch_bars(start, end) -> {sym: {date: (open, close)}}."""
    local = now.astimezone(ET)
    last = local.date() if local.hour >= 17 else local.date() - timedelta(days=1)
    sessions = qualifying_sessions(start, min(end, last))
    bars = fetch_bars(start - timedelta(days=7), min(end, last)) if sessions else {}
    rows = []
    for session, prev in sessions:
        a, b = anchors(session, prev)
        closes, source = fetch_closes(a, b)
        rows.append(trade(session, prev, closes, bars, source))
    return record(rows)


# ------------------------------------------------------------- fetchers
COINBASE = "https://api.exchange.coinbase.com/products/BTC-USD/candles"


def coinbase_closes(t0: int, t1: int) -> dict[int, float]:
    import httpx
    out: dict[int, float] = {}
    start = t0
    while start <= t1:  # 300 candles a request
        end = min(start + 299 * 3600, t1)
        r = httpx.get(COINBASE, params={"granularity": 3600,
                                        "start": datetime.fromtimestamp(start, UTC).isoformat(),
                                        "end": datetime.fromtimestamp(end, UTC).isoformat()},
                      timeout=20, headers={"User-Agent": "tradehub"})
        r.raise_for_status()
        out.update({int(c[0]): float(c[4]) for c in r.json()})
        start = end + 3600
    return out


def hyperliquid_closes(t0: int, t1: int) -> dict[int, float]:
    from tradehub.crypto_watch import _post
    rows = _post({"type": "candleSnapshot", "req": {"coin": "BTC", "interval": "1h",
                                                    "startTime": t0 * 1000, "endTime": t1 * 1000}})
    return {int(c["t"]) // 1000: float(c["c"]) for c in rows}


def live_closes(t0: int, t1: int) -> tuple[dict[int, float], str]:
    """Coinbase first; Hyperliquid when Coinbase errors or lacks an anchor."""
    try:
        closes = coinbase_closes(t0, t1)
        if closes.get(t0) and closes.get(t1):
            return closes, "coinbase"
    except Exception:  # noqa: BLE001 -- fall through to the fallback
        pass
    try:
        return hyperliquid_closes(t0, t1), "hyperliquid"
    except Exception:  # noqa: BLE001 -- a missing anchor is no trade
        return {}, "none"


def live_bars(start: date, end: date) -> dict[str, dict[date, tuple[float, float]]]:
    """Official daily open and close (unadjusted) per symbol."""
    import yfinance as yf
    raw = yf.download(list(SYMBOLS), start=start.isoformat(),
                      end=(end + timedelta(days=1)).isoformat(),
                      auto_adjust=False, progress=False)
    out: dict[str, dict[date, tuple[float, float]]] = {}
    for sym in SYMBOLS:
        frame = raw[[("Open", sym), ("Close", sym)]].dropna()
        out[sym] = {ts.date(): (float(o), float(c)) for ts, (o, c) in frame.iterrows()}
    return out
