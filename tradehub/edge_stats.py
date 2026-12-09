"""Edge verdict math for many noisy shadows (research report
"Measuring Kalshi shadow strategies", 2026-12-01).

Per-contract P&L has SD ~47c, so a fixed 150-trade check can't tell
+3c from zero, the board is looked at daily (peeking), and the best of
many shadows looks good by luck. Three fixes, display only:

1. An (approximately) anytime-valid confidence band (normal-mixture boundary, Howard et
   al. 2021) on the per-contract mean, with the same day-clustered
   variance as clustered_low95, so same-day trades don't count as
   independent and looking every day doesn't inflate false passes.
   APPROXIMATE: the variance is plugged in from the data (an asymptotic
   confidence sequence, Waudby-Smith et al. 2024), so with few days it
   can be too narrow (e.g. two days of one correlated outcome each).
   ponytail: a betting CS over day totals is exact for bounded payoffs
   if this ever gates money.
2. The band is widened for the family (Bonferroni: alpha / number of
   shadows on the board), so a lucky winner of many can't promote.
3. Empirical-Bayes shrinkage across the family (Efron-Morris): each
   shadow's mean pulled toward the group by its noise, giving a
   shrunk edge and P(edge > 0) to rank by. Overlapping shadows count as
   one piece of evidence, not many. It is at paper prices and not
   corrected for picking the best row: the band is the verdict.

Verdict: promote when the band's low end clears MIN_EDGE, drop when its
high end is under MIN_EDGE (it can't be worth trading), else
inconclusive. Units are dollars per contract.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any, Hashable

ALPHA = 0.05
MIN_EDGE = 0.02          # the smallest edge worth trading, $/contract
PLAN_SD = 0.47           # per-contract SD the band is tuned for
PLAN_N = 500             # trades at which the band is tightest
MIN_DAYS = 5             # no band before this many days: a plug-in variance from 2-4 days is too unreliable
BOARD_FAMILY = 47        # tests on the per-market board on 2026-12-02, frozen: tests judged as picks from it
BAND_FROM = "2026-12-03" # the day the older 15-minute tests and the main rule moved to the band
TAU_FLOOR = 0.015        # prior spread floor (report: test 0.5/1.5/3c), so look-alike shadows don't all collapse to one mean


def cluster_stats(items: list[tuple[Hashable, float]]) -> tuple[int, float, float] | None:
    """(n, mean, V) with V the cluster-robust variance of the SUM over
    k clusters (clustered_low95's estimator before it divides by n).
    None under MIN_DAYS clusters."""
    totals: dict[Hashable, list[float]] = defaultdict(lambda: [0.0, 0])
    for key, x in items:
        totals[key][0] += x
        totals[key][1] += 1
    k, n = len(totals), len(items)
    if k < MIN_DAYS:
        return None
    mean = sum(x for _k, x in items) / n
    v = k / (k - 1) * sum((t - mean * c) ** 2 for t, c in totals.values())
    return n, mean, v


def _rho(alpha: float, plan_sd: float = PLAN_SD) -> float:
    """Mixture scale making the band tightest at PLAN_N trades: minimise
    (1+r)*log((1+r)/(r*alpha^2)) over r = rho / V_plan (a fixed shape,
    so a coarse log grid is plenty)."""
    best = min((10 ** (i / 50 - 4) for i in range(301)),
               key=lambda r: (1 + r) * math.log((1 + r) / (r * alpha ** 2)))
    return best * plan_sd ** 2 * PLAN_N


def band(n: int, mean: float, v: float, alpha: float = ALPHA, *, plan_sd: float = PLAN_SD) -> tuple[float, float]:
    """Two-sided, approximately anytime-valid band on the per-contract mean:
    |S_n - n*mu| <= sqrt((V+rho) * log((V+rho) / (rho*alpha^2))).
    `plan_sd` tunes the band to another kind's per-trade spread (stock trials, Strategy Lab plan task 8);
    the default is the 15-minute board's."""
    rho = _rho(alpha, plan_sd)
    half = math.sqrt((v + rho) * math.log((v + rho) / (rho * alpha ** 2))) / n
    return mean - half, mean + half


def verdict(lo: float, hi: float, min_edge: float = MIN_EDGE) -> str:
    if lo > min_edge:
        return "promote"
    if hi < min_edge:
        return "drop"
    return "inconclusive"


def first_verdict(items: list[tuple[str, float]], family: int = 1,
                  min_edge: float = MIN_EDGE, since: str = "", *, plan_sd: float = PLAN_SD) -> tuple[str, int | None]:
    """The terminal band verdict over (ISO day, $/contract) trades: the band
    is read once at the end of each day, and the first day it clears decides,
    so later trades never reopen it. The newest day is still open and is not
    read. `since` is the first day whose close is read, for a test moved to
    the band part-way: its earlier trades all count, but a day it would have
    cleared before the rule existed decides nothing.
    Returns (verdict, trades at that point), or ("inconclusive", None)."""
    for day in sorted({d for d, _x in items})[:-1]:
        if day < since:
            continue
        stats = cluster_stats([(d, x) for d, x in items if d <= day])
        if stats is None:
            continue
        got = verdict(*band(*stats, ALPHA / max(family, 1), plan_sd=plan_sd), min_edge)
        if got != "inconclusive":
            return got, stats[0]
    return "inconclusive", None


def band_read(items: list[tuple[str, float]], family: int, since: str = "") -> dict[str, Any]:
    """first_verdict as the block a test's record carries."""
    got, at = first_verdict(items, family, since=since)
    return {"verdict": got, "trades_at": at, "family": family}


def trades_to_read(edge: float = 0.10, family: int = 1) -> int:
    """Planning number, not a bar: trades at which a true `edge` clears
    MIN_EDGE, at PLAN_SD per contract."""
    n = 10
    while band(n, edge, n * PLAN_SD ** 2, ALPHA / max(family, 1))[0] <= MIN_EDGE:
        n += 10
    return n


def vote_weights(trade_sets: list[set]) -> list[float]:
    """Each distinct set of trades gets 1 / (sum of its Jaccard overlaps with
    the distinct sets, itself included), split evenly among the shadows that
    share it exactly, so a copy changes nothing for any shadow.
    ponytail: near-copies (a trade or two apart) still count as distinct, so
    they dilute a partly overlapping shadow a little; cluster them if it matters."""
    copies = Counter(frozenset(s) for s in trade_sets)
    vote = {a: 1 / (sum(len(a & b) / len(a | b) for b in copies if a | b) or 1) / c
            for a, c in copies.items()}
    return [vote[frozenset(s)] for s in trade_sets]


def shrink(estimates: list[tuple[float, float]],
           weights: list[float] | None = None) -> list[tuple[float, float]]:
    """Normal-normal empirical Bayes over (mean, se) pairs: returns
    (shrunk mean, P(edge > 0)) for each, in order. `weights` (vote_weights)
    set each shadow's say in the group mean and spread."""
    if not estimates:
        return []
    w = weights or [1.0] * len(estimates)
    total = sum(w)
    raw_mu = sum(wi * m for wi, (m, _se) in zip(w, estimates)) / total
    spread = (sum(wi * (m - raw_mu) ** 2 for wi, (m, _se) in zip(w, estimates)) / max(total - 1, 1)
              - sum(wi * se ** 2 for wi, (_m, se) in zip(w, estimates)) / total)
    tau2 = max(TAU_FLOOR ** 2, spread)
    u = [wi / (tau2 + se ** 2) for wi, (_m, se) in zip(w, estimates)]
    mu = sum(ui * m for ui, (m, _se) in zip(u, estimates)) / sum(u)
    # The group mean is itself uncertain, and shadows that share only some
    # trades are still correlated: take its variance as if their errors were
    # fully correlated, so averaging them adds no certainty.
    # ponytail: an upper bound; use the trade-level covariance if it's too timid.
    var_mu = (sum(ui * math.sqrt(tau2 + se ** 2)
                  for ui, (_m, se) in zip(u, estimates)) / sum(u)) ** 2
    out = []
    for m, se in estimates:
        k = tau2 / (tau2 + se ** 2)
        post = mu + k * (m - mu)
        sd = math.sqrt(k * se ** 2 + (1 - k) ** 2 * var_mu)
        p = (0.5 * (1 + math.erf(post / (sd * math.sqrt(2)))) if sd > 0
             else 1.0 if post > 0 else 0.0 if post < 0 else 0.5)
        out.append((post, p))
    return out


def edge_block(stats: tuple[int, float, float] | None, family: int) -> dict[str, Any] | None:
    """The row's band and verdict at alpha / family (cents)."""
    if stats is None:
        return None
    n, mean, v = stats
    lo, hi = band(n, mean, v, ALPHA / max(family, 1))
    return {"band_lo": round(lo * 100, 2), "band_hi": round(hi * 100, 2),
            "verdict": verdict(lo, hi), "family": family}


if __name__ == "__main__":
    # The report's worked example: SD 47c, n=150 -> about +-11.7c.
    n = 150
    lo, hi = band(n, 0.0, n * 0.47 ** 2)
    print(f"n=150 half-width {hi * 100:.1f}c; n=1000 {band(1000, 0, 1000 * .47 ** 2)[1] * 100:.1f}c")
    print(shrink([(0.06, 0.038), (0.0, 0.038), (-0.02, 0.038), (0.01, 0.02)]))
