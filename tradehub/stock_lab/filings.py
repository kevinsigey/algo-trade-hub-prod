"""Filing reads on the Strategy Lab board (plan task 9): is there an edge in reading company documents?

Each forward-file classification (improved / deteriorated; intact is not a call) is graded by the name's
excess return vs SPY (and QQQ) from the first close after the print to +20 and +60 trading days. The
spread is improved minus deteriorated. The band is the anytime band (edge_stats) on per-name signed excess
-- improved long, deteriorated short -- with same-day prints clustered, tuned to the in-sample spread, and
read against FILING_MIN_EDGE. Paper research only.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from tradehub import edge_stats

FILING_MIN_EDGE = 0.50   # % excess per name at +20 days worth acting on (plan task 9)
FILING_NEEDED = 40       # graded names: the thesis claim A window (40 prints)
DEFAULT_SD = 8.0         # % per-name +20d excess SD before there is data to measure it
_SIGN = {"improved": 1, "deteriorated": -1}


def _excess(px: pd.Series, bench: pd.Series, i0: int, k: int) -> float | None:
    if i0 + k >= len(px):
        return None
    a, b = px.iloc[i0], px.iloc[i0 + k]
    c, d = bench.iloc[i0], bench.iloc[i0 + k]
    if not all(np.isfinite([a, b, c, d])) or a <= 0 or c <= 0:
        return None
    return ((b / a) / (d / c) - 1) * 100


def _spread(calls: list[tuple[int, float]]) -> float | None:
    up = [x for s, x in calls if s > 0]
    dn = [x for s, x in calls if s < 0]
    if not up and not dn:
        return None
    return (float(np.mean(up)) if up else 0.0) - (float(np.mean(dn)) if dn else 0.0)


def latest_calls(rows: list[dict]) -> list[dict]:
    """The store is append-only: a retried POST or a same-day correction adds a row. One call per
    (ticker, day), the latest recorded -- the same rule band_crossing.t1_classification reads by."""
    best: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = (str(r.get("ticker") or "").upper(), str(r.get("as_of"))[:10])
        if key not in best or str(r.get("recorded_at") or "") >= str(best[key].get("recorded_at") or ""):
            best[key] = r
    return list(best.values())


def grade_classifications(rows: list[dict], closes: pd.DataFrame, today: date) -> dict:
    closes = closes[closes.index <= pd.Timestamp(today)]
    rows = latest_calls(rows)
    g20, g60, q20, signed = [], [], [], []
    for r in rows:
        sign = _SIGN.get(str(r.get("classification")))
        t = str(r.get("ticker") or "").upper()
        if sign is None or t not in closes:
            continue
        after = np.flatnonzero(closes.index > pd.Timestamp(str(r["as_of"])[:10]))
        if not len(after):
            continue
        i0 = int(after[0])
        e20 = _excess(closes[t], closes["SPY"], i0, 20)
        if e20 is None:
            continue
        g20.append((sign, e20))
        signed.append((str(r["as_of"])[:10], sign * e20))
        if (e60 := _excess(closes[t], closes["SPY"], i0, 60)) is not None:
            g60.append((sign, e60))
        if "QQQ" in closes and (eq := _excess(closes[t], closes["QQQ"], i0, 20)) is not None:
            q20.append((sign, eq))

    band, verdict = None, "too early"
    stats = edge_stats.cluster_stats(signed)
    if stats is not None:
        xs = [x for _d, x in signed]
        sd = float(np.std(xs, ddof=1)) if len(xs) > 1 and np.std(xs) > 0 else DEFAULT_SD
        lo, hi = edge_stats.band(*stats, plan_sd=sd)
        band, verdict = [lo, hi], edge_stats.verdict(lo, hi, FILING_MIN_EDGE)
    return {"n_graded": len(g20), "needed": FILING_NEEDED, "spread_20": _spread(g20), "spread_60": _spread(g60),
            "vs_qqq_20": _spread(q20), "band": band, "verdict": verdict, "pass_bar": FILING_MIN_EDGE,
            "unit": "% excess per name at +20d"}
