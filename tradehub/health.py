"""Read-only health of the hourly timers and the journal's per-family freeze rate.

This module is PURE: it turns already-fetched timestamps and counts into a report, so every rule is
testable without a database, a network, or a filesystem. `collect_health` at the bottom is the one
place that reads, and it does nothing but fetch.

What it reports, and why each fact exists:
  * When each hourly timer last succeeded (scan, settle, journal, orderbooks). A timer that ran and
    found nothing is different from a timer that did not run; only the second is a fault, and this
    reports the fact that separates them (a last-success timestamp) rather than guessing from output.
  * Forecasts frozen in the count window per family. The window is 24h for calendar-day
    families; market-week families (they never freeze on a Saturday -- the report derives
    which ones from their own freeze days) are measured over a window that reaches back
    to the last NYSE session's start across market closures (`frozen_window_start`),
    because a plain 24h window flags every one of them every weekend. A daily family that
    froze nothing in its window is a fault; a monthly family that froze nothing is
    Tuesday. `expected_daily` is the rule that tells those two apart, and it is
    deliberately narrow (daily/hourly only).
  * The age of the newest order-book file. `None` means "no file at all", which is NOT zero: zero
    would be a measurement of a search that found nothing, and nothing was searched.

**A missing figure is never 0.** Every absence is `None` and every zero is a real count. A family that
froze nothing in the window has `frozen_24h == 0` (that is what "froze nothing" means) while the
order-book file that was never written is `None` (we do not know if a search happened).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# The hourly timers this product runs. The names match the VPS `tradehub-*` jobs.
TIMERS: tuple[str, ...] = ("scan", "settle", "journal", "orderbooks")

# The timers whose last success we CANNOT read. This set is now empty: `scan` and `settle` both
# record every pass in `scanner_runs` (scan.py / settle_predictions.py, via start_run/complete_run),
# and `_latest_run` reads the newest completed one for each. It stays as a named set because the
# report still has to be able to say `not_tracked` about a timer rather than guess -- the day a
# job loses its run record, its name goes back in here instead of the page crying wolf over a
# marker that does not exist. (History: `predictions.settled_at` was once read as settle's marker;
# it only moves when a contract settles, so a healthy run with nothing to settle read as dead.)
UNTRACKED_TIMERS: frozenset[str] = frozenset()

# An hourly timer is expected to succeed at least this often. Two hours tolerates one missed tick.
STALE_AFTER_HOURS = 2
# An order-book file is written hourly; same tolerance.
ORDERBOOK_STALE_AFTER_HOURS = 3
# The window "froze in the last 24h" counts over.
FROZEN_WINDOW_HOURS = 24
# The frozen-count window reaches back to the start of the most recent NYSE session when that
# is the earlier bound (see frozen_window_start), but never further than this: the longest
# normal market closure is a four-day holiday weekend.
FROZEN_WINDOW_MAX_HOURS = 96

# The cadences that should produce a freeze on (almost) every calendar day. A monthly or meeting
# cadence legitimately has quiet days and is never flagged as silent.
DAILY_CADENCES = frozenset({"daily", "hourly"})

# The order-book recorder's root, same env var it writes under (record_orderbooks.py). Read here so
# the health page and the writer can never disagree about where the files live.
ORDERBOOK_ROOT_ENV = "TRADEHUB_ORDERBOOK_DIR"
DEFAULT_ORDERBOOK_ROOT = "/cache/orderbooks"


def is_game_driven(family: str) -> bool:
    """True for families that only freeze when a game is calendared (`sports_*`).

    Only these may be quiet on a day with no game. Every other daily family (weather, gas, ERCOT, FX)
    is expected every day, so a missing calendar entry there is the failure, not a day off.
    """
    return family.startswith("sports_")


def expected_daily(cadence: str | None) -> bool:
    """True when a family of this cadence is expected to freeze on a given day."""
    return (cadence or "").strip().lower() in DAILY_CADENCES


def timer_status(last_success: datetime | None, now: datetime, *, stale_after_hours: int = STALE_AFTER_HOURS) -> str:
    """`ok` if it succeeded recently, `stale` if it succeeded but not recently, `never` if it never has.

    `never` is its own word rather than a special case of `stale`: "has not run since we started
    watching" and "ran but has been quiet" are different facts, and an operator needs to tell them.
    """
    if last_success is None:
        return "never"
    age = (now - last_success).total_seconds()
    return "stale" if age >= stale_after_hours * 3600 else "ok"


def _age_seconds(now: datetime, when: datetime | None) -> float | None:
    return None if when is None else (now - when).total_seconds()


def frozen_window_start(now: datetime) -> datetime:
    """The session-driven frozen-count window's start: the earlier of `now - 24h` and the
    start of the most recent NYSE session day (ET) whose freeze has had its chance to
    happen, floored at `now - FROZEN_WINDOW_MAX_HOURS`.

    The journal's session-driven forecasters freeze only on NYSE sessions (journal/nyse: no
    freeze on non-session days), so a plain trailing 24h window reads 0 for every one of them
    from Saturday afternoon until Monday's freeze -- a degraded page every weekend and after
    every holiday, over families that froze on schedule the last session day (seen live
    2026-11-28: 17 families flagged, all frozen Fri Nov 27). Reaching back to the last
    session's start keeps the measurement honest: a family that froze on the last session day
    is measured, and one that froze nothing that day still counts 0 and still flags.

    "Whose freeze has had its chance": the daily freeze happens at 08:00 CT (journal/spx
    freeze_at). Before 08:00 CT on a session day, that day's freeze has not happened yet, so
    the window reaches to the PREVIOUS session -- otherwise every Monday morning (and the
    first session after a holiday) flags every session-driven family until the freeze lands.
    """
    from zoneinfo import ZoneInfo

    from tradehub.journal.nyse import is_session

    et = ZoneInfo("America/New_York")
    ct = ZoneInfo("America/Chicago")
    day = now.astimezone(et).date()
    for _ in range(10):  # the longest closure is a four-day weekend; ten is slack, not a search
        if is_session(day):
            break
        day -= timedelta(days=1)
    if day == now.astimezone(et).date() and now.astimezone(ct).hour < 8:
        # Today's session, but its 08:00 CT freeze is still ahead: measure against the
        # previous session instead.
        day -= timedelta(days=1)
        for _ in range(10):
            if is_session(day):
                break
            day -= timedelta(days=1)
    session_start = datetime(day.year, day.month, day.day, tzinfo=et).astimezone(timezone.utc)
    return max(now - timedelta(hours=FROZEN_WINDOW_MAX_HOURS),
               min(now - timedelta(hours=FROZEN_WINDOW_HOURS), session_start))


def market_week_families(frozen_days: Mapping[str, set[str]]) -> frozenset[str]:
    """Families that never freeze on a Saturday -- the market-week set, derived from
    evidence rather than a name list that rots.

    Input: family -> the CT dates it froze on recently (the frozen-counts RPC buckets by
    America/Chicago date). A family needs at least two freeze days to earn the label: one
    day proves nothing about its rhythm. Saturday is the classifier because it is the one
    day every market week here closes, while the weeks themselves differ (live evidence,
    2026-11-28): the NYSE families (news tone, spy, gold/vix direction) freeze Mon-Fri and
    skip Thanksgiving; eurusd_direction keeps the FX week (Mon-Fri, froze on Thanksgiving);
    oil_wti_hourly keeps the Globex week (Sun-Fri, froze on Thanksgiving). Calendar-day
    families (crypto, weather) freeze on Saturdays too -- one Saturday freeze day keeps a
    family on the plain 24h measurement, the safe direction, since the 24h rule flags
    sooner. Pure.
    """
    from datetime import date as _date

    out = set()
    for family, days in frozen_days.items():
        if len(days) >= 2 and all(_date.fromisoformat(d).weekday() != 5 for d in days):
            out.add(family)
    return frozenset(out)


def build_health_report(
    *,
    timers: Mapping[str, datetime | None],
    frozen_by_family: Mapping[str, int] | None,
    cadences: Mapping[str, str | None],
    orderbook_age_seconds: float | None,
    now: datetime,
    untracked: frozenset[str] | None = None,
    calendar_by_family: Mapping[str, list[dict[str, Any]]] | None = None,
    diagnostics: Mapping[str, Any] | None = None,
    history: Mapping[str, Any] | None = None,
    kalshi_demo: Mapping[str, Mapping[str, int]] | None = None,
    frozen_by_family_session: Mapping[str, int] | None = None,
    market_week: frozenset[str] | None = None,
    session_window_hours: int | None = None,
) -> dict[str, Any]:
    """Assemble the whole read-only report. Pure: `timers`/`frozen_by_family` are already fetched.

    `frozen_by_family` is `None` when the count query itself failed, which is NOT the same as an empty
    dict: empty means "the table was read and it held no rows", and `None` means "we do not know". A
    family absent from a successfully-read mapping therefore froze 0 rows (and a daily one is silent),
    while a family under a `None` mapping is reported as unknown (`frozen_24h: None`, not silent) so an
    unreadable table can never raise a false "froze nothing" alert.

    `untracked` names timers with no last-success marker (see UNTRACKED_TIMERS). They read
    `not_tracked` and raise no problem. It defaults to `None` meaning "track them all", deliberately:
    if a caller forgets to pass it, a timer with no marker is loudly `never` rather than quietly
    unmeasured. Opting out of tracking has to be explicit; opting in must not be.

    `calendar_by_family` maps family -> list of calendar entries (each with at least "target",
    "family", "cadence", "cutoff_at", "market_linked"). A daily family is only expected to freeze
    when it has at least one calendar entry whose cutoff is still ahead, inside (now, now+24h]. A game
    that already started was frozen before it started, usually more than 24h ago, so it says nothing about today.
    If the calendar read fails (None), fall back to cadence-only expected_daily. If the calendar
    returns entries but none fall in the window, the family is not expected to freeze that day
    (expected_daily=False, silent=False, reason="no_game_window").
    """
    problems: list[str] = []
    untracked = untracked or frozenset()
    # Two count windows: the plain 24h one every family is measured over, and the
    # session-extended one (collect_health reaches back to the last NYSE session's start)
    # that ONLY market-week families are measured over -- a calendar-day family (crypto,
    # weather) stalling on a Saturday must still flag on Saturday, so its count never rides
    # the longer window. The payload's frozen_window_hours reports the longest window in
    # play; each problem names the window its family was actually measured over.
    session_counts = frozen_by_family_session
    session_set = market_week or frozenset()
    effective_window = session_window_hours if session_window_hours is not None else FROZEN_WINDOW_HOURS

    timer_payload: dict[str, Any] = {}
    untracked_seen: list[str] = []
    for name in TIMERS:
        if name in untracked:
            # Unmeasured is not a measurement. `last_success` and `age_seconds` stay None exactly as
            # they do for a missing order-book file -- there is nothing to report, not a zero.
            untracked_seen.append(name)
            timer_payload[name] = {
                "last_success": None,
                "age_seconds": None,
                "status": "not_tracked",
                "tracked": False,
            }
            continue
        last = timers.get(name)
        # The order-book timer has its own window: a file every 3h is not stale at 2h.
        window = ORDERBOOK_STALE_AFTER_HOURS if name == "orderbooks" else STALE_AFTER_HOURS
        status = timer_status(last, now, stale_after_hours=window)
        timer_payload[name] = {
            "last_success": last.isoformat() if last else None,
            "age_seconds": _age_seconds(now, last),
            "status": status,
            "tracked": True,
        }
        if status != "ok":
            problems.append(f"timer {name} is {status}")

    known_counts = frozen_by_family or {}
    counts_known = frozen_by_family is not None
    session_counts_known = session_counts is not None
    family_payload: dict[str, Any] = {}
    # A daily game-driven family is expected to freeze when a game is still ahead: a cutoff in
    # (now, now + FROZEN_WINDOW_HOURS]. A game that already started was frozen before it started,
    # usually more than 24h ago, so counting it would flag a quiet day as a fault.
    calendar_window_start = now
    calendar_window_end = now + timedelta(hours=FROZEN_WINDOW_HOURS)

    # The union: every family the registry knows, plus any only the count read saw.
    for family in sorted(set(cadences) | set(known_counts)):
        cadence = cadences.get(family)
        if family in known_counts:
            count: int | None = known_counts[family]
        else:
            count = 0 if counts_known else None
        fam_window = FROZEN_WINDOW_HOURS
        if family in session_set and session_counts_known:
            # Market-week: measured over the session window instead. A family absent
            # from a successfully-read session mapping froze 0 in that window.
            count = (session_counts or {}).get(family, 0)
            fam_window = effective_window

        # Determine if this daily family is expected to freeze today.
        # A family is expected to freeze if:
        # 1. It has a daily/hourly cadence, AND
        # 2. Either calendar read failed (None) -> fall back to cadence, OR
        #    calendar has entries in the window, OR
        #    calendar has no entries in the window -> not expected (no_game_window) BUT ONLY FOR SPORTS_* FAMILIES
        base_expected = expected_daily(cadence)
        has_calendar_in_window = False
        reason: str | None = None
        if base_expected and is_game_driven(family):
            cal = calendar_by_family
            if cal is None:
                # Calendar read failed: fall back to old behavior (cadence-based)
                has_calendar_in_window = True  # treat as if it had entries
            else:
                entries = cal.get(family, [])
                for entry in entries:
                    cutoff = _as_datetime(entry.get("cutoff_at"))
                    if cutoff is None:
                        continue
                    if calendar_window_start <= cutoff <= calendar_window_end:
                        has_calendar_in_window = True
                        break
                if not has_calendar_in_window:
                    reason = "no_game_window"
        expected = base_expected and (not is_game_driven(family) or has_calendar_in_window)
        silent = expected and count == 0
        family_payload[family] = {
            "frozen_24h": count,
            "cadence": cadence,
            "expected_daily": expected,
            "silent": silent,
        }
        if reason:
            family_payload[family]["reason"] = reason
        if silent:
            problems.append(f"family {family} is daily but froze nothing in the last {fam_window}h")

    if orderbook_age_seconds is None:
        orderbook_status = "missing"
        problems.append("no order-book file has ever been written")
    elif orderbook_age_seconds >= ORDERBOOK_STALE_AFTER_HOURS * 3600:
        orderbook_status = "stale"
        problems.append("the newest order-book file is older than its staleness window")
    else:
        orderbook_status = "ok"

    demo = kalshi_demo_canary(kalshi_demo, paused=KALSHI_DEMO_PAUSED)
    if demo is not None:
        problems.extend(demo["problems"])

    return {
        "status": "degraded" if problems else "ok",
        "generated_at": now.isoformat(),
        "frozen_window_hours": effective_window,
        "stale_after_hours": STALE_AFTER_HOURS,
        "timers": timer_payload,
        # Carried so a reader can tell "2 of 4 timers fresh" apart from "2 of the 2 timers we
        # actually measure are fresh". The untracked ones stay in `timers` too -- a known gap shown
        # on the page, not one quietly left out of the denominator and the list both.
        "untracked_timers": untracked_seen,
        "tracked_timer_count": len(TIMERS) - len(untracked_seen),
        "families": family_payload,
        "orderbook": {
            "newest_file_age_seconds": orderbook_age_seconds,
            "status": orderbook_status,
        },
        # §6.1 diagnostics from the newest backtest run that measured them. Flags
        # only: this section NEVER adds to `problems` -- a diagnostic flag is a
        # reason to look at a model, not a health failure, and the section is
        # absent (not "clean") when no run has recorded diagnostics yet.
        "diagnostics": dict(diagnostics) if diagnostics else None,
        "history": dict(history) if history else None,
        # None when the decisions/orders tables could not be read -- unknown, not "placed 0".
        "kalshi_demo": demo,
        "problems": problems,
    }


# A gated gas buy with no runner row is the 2026-11-12 failure (27 passes,
# 0 orders). One unanswered buy today may still be in flight; two, or any
# from a finished ET day, is the runner not trading.
KALSHI_DEMO_SILENT_TODAY = 2
# Kevin, 2026-11-28 (issue #629): the demo runner was paused on purpose on
# 2026-11-24 (crontab line commented, backup crontab.bak-20261124-demo-pause)
# when the live pilot replaced it. The demo lane is gas-only, the series the
# live lane paused the same day over the Hyperliquid-vs-Pyth settlement
# mismatch (#590). A paused runner is a state, not a fault, so the canary
# reports it and raises no problem. Set to None when the runner restarts.
KALSHI_DEMO_PAUSED: str | None = "2026-11-24"


def kalshi_demo_canary(days: Mapping[str, Mapping[str, int]] | None,
                       paused: str | None = KALSHI_DEMO_PAUSED) -> dict[str, Any] | None:
    """The Kalshi demo runner's canary from per-ET-day counts
    ({"today"|"yesterday": {"gated_buys", "placed", "skipped"}}): how many
    of the live gate's gated gas buys the runner answered with an order or
    a named skip row. Pure."""
    if days is None:
        return None
    if paused is not None:
        return {"summary": f"Kalshi demo runner: paused since {paused} (gas settlement mismatch, #590)",
                "status": "paused", "days": {k: dict(v) for k, v in days.items()}, "problems": []}
    today = days.get("today") or {}
    y, x = int(today.get("gated_buys", 0)), int(today.get("placed", 0))
    problems = []
    for day, floor in (("today", KALSHI_DEMO_SILENT_TODAY), ("yesterday", 1)):
        c = days.get(day) or {}
        buys = int(c.get("gated_buys", 0))
        if buys >= floor and int(c.get("placed", 0)) + int(c.get("skipped", 0)) == 0:
            problems.append(f"Kalshi demo runner placed nothing for {buys} gated gas "
                            f"buy{'s' if buys != 1 else ''} {day} (ET)")
    return {"summary": f"Kalshi demo runner: placed {x} of {y} gated gas buys today (ET)",
            "status": "silent" if problems else "ok",
            "days": {k: dict(v) for k, v in days.items()}, "problems": problems}


# ─── the one place that reads ──────────────────────────────────────────────────


def _as_datetime(value: Any) -> datetime | None:
    """Coerce a column value to an aware datetime, or None when it is not one.

    Supabase returns timestamptz as either a `datetime` or an ISO string depending on the driver. A
    naive value is assumed UTC (the database's own storage zone) rather than local, because a health
    figure read as local time is a wrong number that still looks like a number.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _latest(supa, table: str, column: str) -> datetime | None:
    """The newest value of `column` in `table`, or None when the table is empty/unreadable.

    Supabase orders descending and returns the head, so this is one row, not a scan.
    """
    try:
        result = supa.table(table).select(column).order(column, desc=True).limit(1).execute()
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        return None
    rows = getattr(result, "data", None) or []
    if not rows:
        return None
    return _as_datetime(rows[0].get(column))


def _latest_run(supa, engine: str) -> datetime | None:
    """The newest COMPLETED run of `engine` in `scanner_runs`, or None.

    Two filters matter. `status`: a failed run also sets `completed_at`, and counting it as a
    success would let a job that fails every hour read as healthy forever. `engines_run`: scan
    and settle share the one run table, so each timer reads only its own rows.
    """
    try:
        # Filtered server-side, before the limit: an unfiltered page of 50 could be crowded
        # out by newer failed/running/other-engine rows and hide a completed run entirely.
        # The Python filter below stays as well -- it costs nothing and keeps the answer the
        # same against clients that ignore the query filters.
        result = (supa.table("scanner_runs").select("completed_at,status,engines_run")
                  .eq("status", "completed").contains("engines_run", json.dumps([engine]))
                  .order("completed_at", desc=True).limit(50).execute())
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        log.exception("health: %s runs unreadable", engine)
        return None
    done = [_as_datetime(row.get("completed_at")) for row in getattr(result, "data", None) or []
            if row.get("status") == "completed" and engine in (row.get("engines_run") or [])]
    return max((d for d in done if d is not None), default=None)


def _frozen_counts(supa, since: datetime) -> dict[str, int] | None:
    """Forecasts frozen at/after `since`, grouped by forecaster.

    `None` (not `{}`) when the query FAILS: an unreadable table means "we do not know how many froze",
    which must not be reported as zero, because zero is a measurement of a search nobody performed.
    An empty dict here means the table WAS read and genuinely held no rows in the window.
    """
    try:
        # Counted in the database: this table takes ~19k rows a day and a plain select stops at
        # PostgREST's 1000-row cap, so counting returned rows reports most families as silent.
        rows = supa.rpc("journal_frozen_counts", {"since": since.isoformat()}).execute().data or []
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        log.exception("health: frozen counts unreadable")
        return None
    counts: dict[str, int] = {}
    for row in rows:
        name = row.get("forecaster")
        if name:
            counts[name] = counts.get(name, 0) + int(row.get("n") or 0)
    return counts


def _frozen_days_by_family(supa, since: datetime) -> dict[str, set[str]] | None:
    """Family -> the CT dates it froze on since `since` (same RPC, day buckets kept).
    None on a failed read, like _frozen_counts: unknown, not empty."""
    try:
        rows = supa.rpc("journal_frozen_counts", {"since": since.isoformat()}).execute().data or []
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        log.exception("health: frozen days unreadable")
        return None
    days: dict[str, set[str]] = {}
    for row in rows:
        name, day = row.get("forecaster"), row.get("day")
        if name and day:
            days.setdefault(name, set()).add(str(day))
    return days


def orderbook_root() -> Path:
    return Path(os.getenv(ORDERBOOK_ROOT_ENV, DEFAULT_ORDERBOOK_ROOT))


def newest_orderbook_age_seconds(root: Path | None = None, now: datetime | None = None) -> float | None:
    """Age of the newest order-book file under `root`, or None when there is no file at all."""
    now = now or datetime.now(timezone.utc)
    base = root or orderbook_root()
    newest: float | None = None
    if not base.exists():
        return None
    for path in base.rglob("*.jsonl.gz"):
        try:
            age = (now - datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)).total_seconds()
        except OSError:
            continue
        newest = age if newest is None else min(newest, age)
    return newest


def _expected_cadences() -> dict[str, str | None]:
    """Family -> cadence, from the journal registry, excluding baselines and market pseudo-forecasters.

    The registry is imported lazily so this module stays importable without credentials (registry
    builds clients at import time). A family missing from the registry is simply not listed.
    """
    from tradehub.journal.registry import FORECASTERS

    out: dict[str, str | None] = {}
    for fc in FORECASTERS:
        name = fc.name
        if name.startswith("baseline_") or name.startswith("kalshi_implied_"):
            continue
        out[name] = getattr(fc, "cadence", None)
    return out


HISTORY_DAYS = 14


def build_history(*, completed_runs: list[tuple[str, str]], journal_days: set[str],
                  frozen_rows: list[tuple[str, str]], diag_rows: list[tuple[str, list[str]]],
                  cadences: dict[str, str | None], days_list: list[str],
                  session_days: set[str] | None = None) -> dict[str, Any]:
    """The Health heatmap's 14-day grid (phase-3 §2), pure.

    Inputs arrive pre-bucketed by the collector as (kind, CT-date) pairs:
    completed scanner runs, journal score days, (forecaster, day) freezes, and
    (day, flags) diagnostics. A timer cell is "silent" only on evidence: the
    timer completed on BOTH neighbouring days in the window and not this one --
    a gap inside an active stretch. Window edges and quiet stretches make no
    claim ("none"), the same discipline as the point-in-time report. Family
    cells carry their frozen count (the page shades by it); a daily-cadence
    family silent by the same neighbour rule is marked, monthly/meeting
    families make no daily claim. The orderbooks timer has no history source
    (filesystem ages only) and is honestly absent from the grid."""
    run_days: dict[str, set[str]] = {}
    for kind, day in completed_runs:
        run_days.setdefault(kind, set()).add(day)
    frozen: dict[tuple[str, str], int] = {}
    for name, day, n in frozen_rows:
        frozen[(name, day)] = frozen.get((name, day), 0) + n
    diag: dict[str, list[str]] = {}
    for day, flags in diag_rows:
        diag.setdefault(day, []).extend(flags)

    def timer_cells(days_with: set[str]) -> list[dict[str, Any]]:
        cells = []
        for i, day in enumerate(days_list):
            if day in days_with:
                cells.append({"date": day, "status": "ok"})
            elif 0 < i < len(days_list) - 1 and days_list[i - 1] in days_with and days_list[i + 1] in days_with:
                cells.append({"date": day, "status": "silent"})
            else:
                cells.append({"date": day, "status": "none"})
        return cells

    timers = {kind: timer_cells(run_days.get(kind, set())) for kind in ("scan", "settle")}
    timers["journal"] = timer_cells(journal_days)

    families: dict[str, list[dict[str, Any]]] = {}
    for name, cadence in sorted(cadences.items()):
        days_with = {d for (n, d) in frozen if n == name}
        cells = []
        for i, day in enumerate(days_list):
            count = frozen.get((name, day), 0)
            if count:
                cells.append({"date": day, "status": "ok", "count": count})
            elif cadence == "daily" and 0 < i < len(days_list) - 1 \
                    and days_list[i - 1] in days_with and days_list[i + 1] in days_with \
                    and (session_days is None or day in session_days):
                # A non-session day between two frozen session days is a market closure,
                # not a gap (Thanksgiving 2026-11-26 read "silent" before this gate): the
                # journal never freezes on one, so the cell makes no claim.
                cells.append({"date": day, "status": "silent", "count": 0})
            else:
                cells.append({"date": day, "status": "none", "count": 0})
        families[name] = cells

    diagnostics = [{"date": day, "status": ("flags" if diag.get(day) else "none"),
                    "flags": diag.get(day, [])} for day in days_list]
    return {"days": days_list, "timers": timers, "families": families, "diagnostics": diagnostics}


def _history(supa, now: datetime, cadences: dict[str, str | None]) -> dict[str, Any] | None:
    """Bucket the last HISTORY_DAYS (CT) of runs/freezes/scores for the grid.
    None on any read failure -- the page then says the heatmap is unavailable
    rather than drawing a quiet fortnight nobody measured."""
    from zoneinfo import ZoneInfo
    ct = ZoneInfo("America/Chicago")
    today = now.astimezone(ct).date()
    days_list = [(today - timedelta(days=i)).isoformat() for i in range(HISTORY_DAYS - 1, -1, -1)]
    since = (now - timedelta(days=HISTORY_DAYS)).isoformat()

    def day_of(ts: str) -> str:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(ct).date().isoformat()

    try:
        runs = (supa.table("scanner_runs").select("completed_at,engines_run")
                .eq("status", "completed").gte("completed_at", since).execute().data or [])
        scores = (supa.table("journal_scores").select("computed_at")
                  .gte("computed_at", since).execute().data or [])
        frozen_rows = supa.rpc("journal_frozen_counts", {"since": since}).execute().data or []
        diag_runs = (supa.table("backtest_runs").select("created_at,engine,diagnostics")
                     .not_.is_("diagnostics", "null").gte("created_at", since).execute().data or [])
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        return None
    completed = [(kind, day_of(r["completed_at"])) for r in runs if r.get("completed_at")
                 for kind in (r.get("engines_run") or []) if kind in ("scan", "settle")]
    journal_days = {day_of(s["computed_at"]) for s in scores if s.get("computed_at")}
    frozen = [(r["forecaster"], str(r["day"]), int(r["n"])) for r in frozen_rows]
    diags = []
    for r in diag_runs:
        d = r.get("diagnostics") or {}
        flags = [f"{r.get('engine')}: {f['feature']}: {flag}" for f in d.get("features") or []
                 for flag in (f.get("flags") or [])]
        flags += [f"{r.get('engine')}: {flag}" for flag in (d.get("residuals") or {}).get("flags") or []]
        if flags:
            diags.append((day_of(r["created_at"]), flags))
    from datetime import date as _date

    from tradehub.journal.nyse import is_session
    session_days = {d for d in days_list if is_session(_date.fromisoformat(d))}
    return build_history(completed_runs=completed, journal_days=journal_days, frozen_rows=frozen,
                         diag_rows=diags, cadences=cadences, days_list=days_list,
                         session_days=session_days)


def public_health_report(report: dict[str, Any]) -> dict[str, Any]:
    """The public view of the health report (handover item 6): the endpoint
    used to serve ~60KB of internals to anyone, 56KB of it the 14-day
    history matrices. Liveness consumers get the verdict -- status, timers,
    per-family freeze counts, the problems list -- and the matrices move
    behind the admin-gated /api/health/full."""
    return {k: v for k, v in report.items() if k != "history"}


def collect_health(supa, *, now: datetime | None = None, orderbook_dir: Path | None = None) -> dict[str, Any]:
    """Read every input and assemble the report. Read-only; never raises."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=FROZEN_WINDOW_HOURS)

    timers = {
        # The journal's last scorecard write is written every run, frozen or not, so it is the
        # honest "the journal ran" signal.
        "journal": _latest(supa, "journal_scores", "computed_at"),
        # Both hourly jobs record their runs in scanner_runs; only a completed run counts.
        "scan": _latest_run(supa, "scan"),
        "settle": _latest_run(supa, "settle"),
        "orderbooks": None,  # derived from the filesystem below, not from a table
    }
    orderbook_age = newest_orderbook_age_seconds(orderbook_dir, now)
    if orderbook_age is not None:
        timers["orderbooks"] = now - timedelta(seconds=orderbook_age)

    frozen = _frozen_counts(supa, since)
    # The session window only exists when it reaches further than the plain 24h one
    # (a market closure is in the way); on a plain session day both measurements coincide
    # and the second read would say nothing new.
    session_start = frozen_window_start(now)
    frozen_session: dict[str, int] | None = None
    driven: frozenset[str] | None = None
    session_window_hours: int | None = None
    if session_start < since:
        frozen_session = _frozen_counts(supa, session_start)
        session_window_hours = int(round((now - session_start).total_seconds() / 3600))
        days = _frozen_days_by_family(supa, now - timedelta(days=14))
        driven = market_week_families(days) if days is not None else None
    cadences = _expected_cadences()

    # Fetch all calendar entries to determine which daily families have targets in the window
    # (now, now+24h]. If the calendar read fails, fall back to cadence-only behavior.
    calendar_by_family = _fetch_calendar_by_family(supa, now)

    report = build_health_report(
        timers=timers,
        frozen_by_family=frozen,
        cadences=cadences,
        orderbook_age_seconds=orderbook_age,
        now=now,
        untracked=UNTRACKED_TIMERS,
        calendar_by_family=calendar_by_family,
        diagnostics=_latest_diagnostics(supa),
        history=_history(supa, now, cadences),
        kalshi_demo=_kalshi_demo_counts(supa, now),
        frozen_by_family_session=frozen_session,
        market_week=driven,
        session_window_hours=session_window_hours,
    )
    if not _db_answers(supa):
        report["db_unreadable"] = True
    return report


def _db_answers(supa) -> bool:
    try:
        supa.table("scanner_runs").select("id").limit(1).execute()
        return True
    except Exception:  # noqa: BLE001 - not answering is the finding
        return False


def _kalshi_demo_counts(supa, now: datetime) -> dict[str, dict[str, int]] | None:
    """Per ET day (today, yesterday): the live gate's gated gas buys in
    fifteen_rule_decisions, and how many the demo runner placed or skipped
    with a row. None on any read failure."""
    try:
        from zoneinfo import ZoneInfo

        from tradehub import fifteen_tracking
        from tradehub import kalshi_demo as kd
        from tradehub.journal.store import select_all
        et = ZoneInfo("America/New_York")
        today = now.astimezone(et).date()
        start = datetime(today.year, today.month, today.day, tzinfo=et) - timedelta(days=1)
        version, _since = fifteen_tracking._live_gate(supa)
        buys = select_all(supa, kd.DECISIONS, lambda q: q.eq("series", kd.SERIES)
                          .eq("action", "buy").gte("close_time", start.isoformat()), ("target",))
        orders = {r["target"]: r for r in select_all(
            supa, kd.ORDERS, lambda q: q.eq("series", kd.SERIES)
            .gte("window_close", start.isoformat()), ("id",))}
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        return None
    out = {d: {"gated_buys": 0, "placed": 0, "skipped": 0} for d in ("today", "yesterday")}
    for b in buys:
        if b.get("gate_version") != version:
            continue
        day = "today" if _as_datetime(b["close_time"]).astimezone(et).date() == today else "yesterday"
        out[day]["gated_buys"] += 1
        row = orders.get(b["target"])
        if row is not None and row.get("kalshi_order_id"):
            out[day]["placed"] += 1
        elif row is not None and row.get("status") in kd.SKIP_STATUSES:
            out[day]["skipped"] += 1
    return out


def _latest_diagnostics(supa) -> dict[str, Any] | None:
    """The diagnostics of the newest backtest run that recorded any (§6.1), with
    the run's identity -- flags without provenance would be unactionable. None
    when the table is unreadable or no run has measured yet."""
    try:
        result = (supa.table("backtest_runs").select("engine,mode,created_at,date_to,diagnostics")
                  .not_.is_("diagnostics", "null")
                  .order("created_at", desc=True).limit(1).execute())
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table/column
        return None
    rows = getattr(result, "data", None) or []
    if not rows:
        return None
    row = rows[0]
    diag = row.get("diagnostics") or {}
    feature_flags = [f"{f['feature']}: {flag}" for f in diag.get("features") or [] for flag in (f.get("flags") or [])]
    return {"engine": row.get("engine"), "mode": row.get("mode"), "run_at": row.get("created_at"),
            "window_end": row.get("date_to"), "feature_flags": feature_flags,
            "residual_flags": (diag.get("residuals") or {}).get("flags") or []}


def _fetch_calendar_by_family(supa, now: datetime) -> dict[str, list[dict[str, Any]]] | None:
    """Read all calendar entries and group by family, filtered to the (now, now+24h] window.
    Returns None on failure."""
    try:
        # Use select_all pattern from journal/store.py to page through all entries
        from tradehub.journal.store import select_all
        lo = now.isoformat()
        hi = (now + timedelta(hours=FROZEN_WINDOW_HOURS)).isoformat()
        rows = select_all(
            supa, "journal_calendars", lambda q: q.gte("cutoff_at", lo).lte("cutoff_at", hi), ("target",)
        )
        by_family: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            family = row.get("family")
            if family:
                by_family.setdefault(family, []).append(row)
        return by_family
    except Exception:  # noqa: BLE001 - health must never 500 on a missing table
        return None
