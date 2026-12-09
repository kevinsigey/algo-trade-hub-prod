"""Is a held idea behaving like its backtest promised? (Strategy Lab design, 2026-12-08)

The backtest's stored curve (cumulative %, a point about every 9 trading days)
gives, for each horizon k = 1..60 trading days, the 5th/50th/95th percentile
of excess return over the idea's own benchmark. The live record since go-live
is read against that cone:
  on_track  -- at or above the middle
  lagging   -- below the middle
  broken    -- under the 5th percentile for BROKEN_DAYS trading days in a row
Past day 60 the trailing 60-day excess is read against the 60-day cone.
Excess = (1 + idea) / (1 + benchmark) - 1 throughout. The cone is in-sample:
for a hindsight-picked idea its middle is optimistic.
"""

from __future__ import annotations

import math
from typing import TypedDict

import numpy as np

HORIZON = 60
BROKEN_DAYS = 10


class ConePoint(TypedDict):
    k: int
    p5: float
    p50: float
    p95: float


def cone(curve: list[dict]) -> list[ConePoint]:
    if not curve or len(curve) < 3:
        return []
    idea = 1 + np.array([float(r["idea"]) for r in curve]) / 100
    bench = 1 + np.array([float(r["benchmark"]) for r in curve]) / 100
    span = float(np.busday_count(curve[0]["t"][:10], curve[-1]["t"][:10]))
    step = max(span / (len(curve) - 1), 1e-9)
    out: list[ConePoint] = []
    for k in range(1, HORIZON + 1):
        m = min(max(1, round(k / step)), len(curve) - 1)
        excess = (idea[m:] / idea[:-m]) / (bench[m:] / bench[:-m]) - 1
        # Put the window on k days when the points don't land on it: drift scales with time, spread
        # with its square root (a linear scale pinched the first two weeks' band to near zero).
        scale = k / (m * step)
        lo, mid, hi = (float(v) * 100 for v in np.percentile(excess, [5, 50, 95]))
        root = math.sqrt(scale)
        out.append({"k": k, "p5": mid * scale + (lo - mid) * root, "p50": mid * scale,
                    "p95": mid * scale + (hi - mid) * root})
    return out


def live_excess(rows: list[dict]) -> list[float]:
    idea = np.cumprod([1 + float(r["ret"]) for r in rows])
    bench = np.cumprod([1 + float(r["bench"]) for r in rows])
    return [float(v) for v in (idea / bench - 1) * 100]


def _reading(live: list[float], day: int) -> float:
    """Excess at 1-based day `day`: since go-live up to 60, trailing 60 days after."""
    if day <= HORIZON:
        return live[day - 1]
    return ((1 + live[day - 1] / 100) / (1 + live[day - 1 - HORIZON] / 100) - 1) * 100


def range_status(live: list[float], cone: list[ConePoint]) -> dict:
    n = len(live)
    if n == 0:
        return {"status": "waiting", "under_days": 0, "k": 0, "pct": None}
    pct = _reading(live, n)
    if not cone:
        return {"status": "pending", "under_days": 0, "k": n, "pct": pct}
    under = 0
    for day in range(n, 0, -1):
        if _reading(live, day) >= cone[min(day, HORIZON) - 1]["p5"]:
            break
        under += 1
    here = cone[min(n, HORIZON) - 1]
    status = "broken" if under >= BROKEN_DAYS else "on_track" if pct >= here["p50"] else "lagging"
    return {"status": status, "under_days": under, "k": n, "pct": pct}
