"""One journal run: for every registered forecaster, freeze -> settle -> score, isolated per forecaster.

Failure rules (spec §4): a missed freeze is a gap that is logged and never backfilled; an unsettled
target is retried on the next run; scoring is an idempotent recompute.
"""

from __future__ import annotations

import logging
import gc
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from typing import Any

from tradehub.journal import store
from tradehub.journal.contract import Forecaster, require_aware
from tradehub.journal.scoring import score

log = logging.getLogger(__name__)


def run_forecaster(supa, fc: Forecaster, now: datetime, *, freeze: bool = True,
                   settle: bool = True) -> dict[str, Any]:
    # A wrapper that reads the store (MarketShrunk) must read THIS run's client, not the singleton its
    # constructor was wired to. Optional, so a plain forecaster is unaffected.
    bind = getattr(fc, "bind_store", None)
    if callable(bind):
        bind(supa)
    summary: dict[str, Any] = {"registered": 0, "frozen": 0, "missed": 0, "settled": 0, "gate_status": None}
    # A retired forecaster (freeze=False) takes no new targets: it only settles and scores what it froze.
    entries = [e for e in fc.targets(now) if e.cadence == fc.cadence] if freeze else []
    summary["registered"] = store.register_calendar(supa, entries, now)

    # Only the entries in hand are asked about: `frozen` is consulted through `entry.target` and
    # nothing else, so this read is a question about THIS run's targets, not about the forecaster's
    # whole frozen history. The read after the freeze loop is the scorecard's and needs every row.
    existing = store.fetch_forecasts(supa, fc.name, fc.version, [e.target for e in entries])
    frozen = {row["target"] for row in existing}
    for entry in entries:
        if entry.target in frozen or entry.cutoff_at <= now:
            continue
        forecast = fc.forecast(entry, now)
        if forecast is None:
            summary["missed"] += 1
            log.info("journal: %s/%s has no forecast for %s (gap, not backfilled)", fc.name, fc.version, entry.target)
            continue
        if forecast.forecaster != fc.name or forecast.forecaster_version != fc.version or forecast.target != entry.target:
            raise ValueError(f"{fc.name}: forecast identity does not match its forecaster/target")
        # Spec §3's `horizon`, derived here because the calendar entry is in hand and no forecaster
        # should have to compute it. Whole seconds, floored at 0: the runner has already skipped any
        # entry whose cutoff has passed, but a sub-second straddle must not write a negative horizon.
        # `Forecast` is a frozen dataclass, so this is a new value rather than a mutation.
        forecast = replace(forecast, horizon_seconds=max(0, int((entry.cutoff_at - now).total_seconds())))
        if store.freeze(supa, forecast):
            summary["frozen"] += 1
        else:
            summary["missed"] += 1
    if not settle:  # a freeze-only pass: the caller settles and scores after every forecaster has frozen
        return summary

    card = _settle_and_score(supa, fc, now, summary)
    store.upsert_score(supa, fc.name, fc.version, card, now)
    summary["gate_status"] = card["gate_status"]
    return summary


def _settle_and_score(supa, fc: Forecaster, now: datetime, summary: dict[str, Any]) -> dict[str, Any]:
    rows = store.fetch_forecasts(supa, fc.name, fc.version, columns=store.SCORE_COLUMNS)
    targets = [r["target"] for r in rows]
    calendar = store.fetch_calendar(supa, targets, columns=store.CALENDAR_SCORE_COLUMNS)
    settled = store.fetch_settlements(supa, targets)
    deadline = time.monotonic() + SETTLE_BUDGET_S
    for target in targets:
        if time.monotonic() > deadline:  # a backlog (5.6k ETH targets, Dec 18) drains over several runs
            log.warning("journal: %s/%s settle budget spent, %s settled this run", fc.name, fc.version, summary["settled"])
            break
        cutoff = calendar.get(target, {}).get("cutoff_at")
        if target in settled or cutoff is None or datetime.fromisoformat(str(cutoff)) > now:
            continue
        try:
            result = fc.settle(target, now)
        except Exception as exc:
            if getattr(getattr(exc, "response", None), "status_code", None) != 429:
                raise
            # Rate-limited by the settlement source: score what is settled, the rest waits an hour.
            log.warning("journal: %s/%s settle rate-limited, %s settled this run", fc.name, fc.version, summary["settled"])
            break
        if result is not None and store.settle(supa, result):
            settled[target] = result.outcome
            summary["settled"] += 1
    return score(rows, settled, calendar, fc.cadence, fc.name)


# Six-figure histories run alone after the parallel pass: three at once, then one beside seven
# other threads, both ran the 1000 MiB job out of memory (Dec 18 03:15 and 05:15, status 137).
BIG_HISTORY = 100_000
SETTLE_BUDGET_S = 150  # one source call per target; the hourly run has a 20-minute limit


# Dec 17: ~136 forecasters each re-read their whole history in sequence; the hourly run passed
# 40 minutes against its 20-minute systemd limit. Reads dominate, so forecasters run in parallel.
WORKERS = 6
CHUNKS = 4
RUN_BUDGET_S = 15 * 60  # of the 20-minute systemd limit; the post-run steps need the rest


def _group(fc: Forecaster) -> str:
    """Forecasters that read each other's same-run rows share a name (v7 pairs with v4 under
    oil_wti_hourly; a cautious wrapper reads its inner's row): one group, run in registry order."""
    from tradehub.journal.forecasters.shrunk import SUFFIX

    return fc.name.removesuffix(SUFFIX)


def run_journal(supa, forecasters: list[Forecaster], now: datetime, *,
                retired: list[Forecaster] | tuple[Forecaster, ...] = (),
                new_client: Any = None, run_apart: Any = None, halves: bool = False) -> dict[str, Any]:
    """`run_apart(keys) -> {key: summary}` runs the big group whose turn it is in a fresh process, so its
    memory goes back when it exits; without it (tests) that group runs here, before anything else."""
    require_aware(now, "now")
    out: dict[str, Any] = {"as_of": now.isoformat(), "forecasters": {}, "failures": []}
    jobs = [(f, True) for f in forecasters] + [(f, False) for f in retired]
    groups: dict[str, list] = {}
    for job in jobs:
        groups.setdefault(_group(job[0]), []).append(job)

    def run_group(group: list, settle: bool = True) -> dict[str, Any]:
        # Each thread gets its own client when given a factory: a shared HTTP/2 connection
        # was terminated mid-run (Dec 17), failing every forecaster on it.
        db = new_client() if new_client else supa
        done = {}
        for fc, freeze in group:
            key = f"{fc.name}@{fc.version}"
            try:
                done[key] = (run_forecaster(db, fc, now, freeze=freeze) if settle
                             else run_forecaster(db, fc, now, freeze=freeze, settle=False))
            except Exception as exc:
                log.exception("journal: %s failed", key)
                done[key] = {"error": f"{type(exc).__name__}: {exc}"}
        return done

    def big(group: list) -> bool:
        return any(store.count_forecasts(supa, fc.name, fc.version) > BIG_HISTORY for fc, _ in group)

    heavy = [g for g in groups.values() if big(g)]
    light = [g for g in groups.values() if g not in heavy]
    # Each big group settles and scores in turn, one per run (every len(heavy) hours); the others only
    # freeze. Three back to back passed the 20-minute limit (Dec 18 06:15), and ETH's 305k rows after
    # the pool ran the 1000 MiB job out of memory (07:15), so the turn goes first, in its own process.
    turn = heavy[now.hour % len(heavy)] if heavy else []
    start = time.monotonic()
    if turn and run_apart:
        results = run_apart([f"{fc.name}@{fc.version}" for fc, _ in turn])
    else:
        results = run_group(turn) if turn else {}
    gc.collect()
    # Half the light groups settle and score each hour, the rest only freeze: the full pass alone
    # reached 985 MiB of the job's 1000 (Dec 18 11:15, sampled) after ETH's 535 MiB child exited.
    settling = [i % 2 == now.hour % 2 or not halves for i in range(len(light))]
    mine = [g for g, s in zip(light, settling) if s] if run_apart else []
    # Freezes first: they are the record. Settling and scoring can wait an hour, a missed freeze can't.
    pool_jobs = [(g, False) for g, s in zip(light, settling) if not s] if run_apart else list(zip(light, settling))
    for group in heavy:
        if group is not turn:
            results.update(run_group(group, settle=False))
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results.update(r for part in pool.map(lambda gs: run_group(*gs), pool_jobs) for r in part.items())
    # Halves in one process still hit 1000 MiB (Dec 18 12:15, 13:15): Python keeps what it read, so the
    # settling groups run in CHUNKS separate processes. ETH's 9-minute turn plus all four passed the
    # 20-minute limit (14:15), so chunks share what's left of RUN_BUDGET_S; past it they only freeze.
    for i in range(CHUNKS):
        chunk = mine[i::CHUNKS]
        keys = [f"{fc.name}@{fc.version}" for g in chunk for fc, _ in g]
        left = RUN_BUDGET_S - (time.monotonic() - start)
        if not keys:
            continue
        done = run_apart(keys, timeout=left) if left >= 60 else {}
        for g in chunk:  # out of time, or the child died: freeze here (freezing skips frozen targets)
            if any("error" in done.get(f"{fc.name}@{fc.version}", {"error": 1}) for fc, _ in g):
                done.update({k: {**v, **done.get(k, {})} for k, v in run_group(g, settle=False).items()})
        results.update(done)
    # Retry failures once, alone: under 8 parallel reads the biggest histories can hit the statement timeout.
    # Not the turn group: a second big read in this process is what the separate process avoids.
    skip = {f"{fc.name}@{fc.version}" for fc, _ in turn}
    retry = [job for job in jobs if "error" in results[f"{job[0].name}@{job[0].version}"]
             and not str(results[f"{job[0].name}@{job[0].version}"]["error"]).startswith("apart:")
             and f"{job[0].name}@{job[0].version}" not in skip]
    if retry:
        results.update(run_group(retry))
    results = list(results.items())
    order = {f"{fc.name}@{fc.version}": i for i, (fc, _) in enumerate(jobs)}
    for key, summary in sorted(results, key=lambda kv: order[kv[0]]):
        out["forecasters"][key] = summary
        if "error" in summary:
            out["failures"].append(key)
    return out
