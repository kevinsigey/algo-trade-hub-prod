"""Macro predictions dashboard composition (phase-3 §1).

Pure: composes the three macro cards (jobs, CPI, PPI) from reads the hub
already makes -- the jobs scorecard rows, the scoreboard's current runs, and
the journal's scores/forecasts/settlements. No forecasting, no storage; a
source that arrives empty yields that card's section as None, which the page
renders as "unavailable" rather than as a zero or a clean record.

Card semantics stay engine-honest: jobs trails are VALUES (thousands of jobs:
ours vs the market's mean vs the first print); CPI and gas trails are
PROBABILITIES (ours vs the Kalshi-implied freeze vs the outcome). `trail_kind`
says which, and the page renders them differently -- one shape, never one
meaning smuggled into another's units.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping, Sequence

TRAIL_N = 8


def _diagnostic_flags(diagnostics: Mapping[str, Any] | None) -> list[str]:
    if not diagnostics:
        return []
    flags = [f"{f.get('feature')}: {flag}"
             for f in diagnostics.get("features") or [] for flag in (f.get("flags") or [])]
    flags += list((diagnostics.get("residuals") or {}).get("flags") or [])
    return flags


def _scoreboard_record(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"source": "scoreboard", "n_settled": row.get("n_settled"),
            "brier_ours": row.get("brier_ours"), "brier_market": row.get("brier_market"),
            "gate_status": row.get("gate_status"), "promotion_status": row.get("promotion_status"),
            "diagnostics_flags": _diagnostic_flags(row.get("diagnostics"))}


def _journal_record(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"source": "journal", "n_settled": row.get("n_settled"),
            "brier_ours": row.get("brier"), "brier_market": row.get("brier_baseline"),
            "gap": row.get("gap"), "gap_se": row.get("gap_se"),
            "gate_status": None, "promotion_status": None, "diagnostics_flags": []}


def _month_label(ref: str) -> str:
    try:
        return date.fromisoformat(ref).strftime("%b %Y")
    except (TypeError, ValueError):
        return str(ref)


def _jobs_card(rows: Sequence[Mapping[str, Any]], record: dict | None, today: date,
               u3: dict | None = None) -> dict[str, Any]:
    ordered = sorted(rows, key=lambda r: r.get("reference_month") or "")
    settled = [r for r in ordered if r.get("first_print") is not None]
    live = [r for r in ordered if r.get("first_print") is None]
    call = None
    if live:
        cur = live[-1]
        call = {"label": f"{_month_label(cur['reference_month'])} payrolls",
                "ours": cur.get("nowcast_mu"), "market": cur.get("kalshi_mean_1h"),
                "last_actual": settled[-1].get("first_print") if settled else None,
                "as_of": cur.get("release_date")}
    elif settled:
        cur = settled[-1]
        call = {"label": f"{_month_label(cur['reference_month'])} payrolls",
                "ours": cur.get("nowcast_mu"), "market": cur.get("kalshi_mean_1h"),
                "last_actual": cur.get("first_print"), "as_of": cur.get("release_date")}
    next_release = None
    for r in ordered:
        rel = r.get("release_date")
        if rel and rel >= today.isoformat() and r.get("first_print") is None:
            next_release = rel
            break
    trail = [{"label": _month_label(r["reference_month"]), "ours": r.get("nowcast_mu"),
              "market": r.get("kalshi_mean_1h"), "actual": r.get("first_print")}
             for r in settled[-TRAIL_N:]]
    return {"key": "jobs", "title": "Jobs nowcast", "predicts": "Next nonfarm payrolls print",
            "detail_href": "/jobs", "display_only": False, "call": call, "record": record,
            "trail": trail, "trail_kind": "value", "next_release": next_release, "u3": u3}


def _prob_parts(*, forecaster: str, market_forecaster: str,
                forecasts: Sequence[Mapping[str, Any]], outcomes: Mapping[str, float]):
    """(call, trail) for one probability forecaster paired with its market row:
    the live unsettled call and the settled trail, both by target."""
    ours = [f for f in forecasts if f.get("forecaster") == forecaster]
    # Settlements are keyed by target alone (one realised outcome per target),
    # and the market's freeze pairs with ours by target -- its latest freeze
    # for that target, since both freeze inside the same scan window.
    market: dict[str, Mapping[str, Any]] = {}
    for f in forecasts:
        if f.get("forecaster") != market_forecaster:
            continue
        cur = market.get(f.get("target"))
        if cur is None or (f.get("frozen_at") or "") >= (cur.get("frozen_at") or ""):
            market[f.get("target")] = f
    # The forecaster's live version = the version carrying its score record's
    # weight (most settled targets); headline CPI and core share a name, and the
    # card is the headline story.
    by_version: dict[str, list] = {}
    for f in ours:
        by_version.setdefault(f.get("forecaster_version"), []).append(f)
    live_version = None
    if by_version:
        live_version = max(by_version, key=lambda v: sum(
            1 for f in by_version[v] if f.get("target") in outcomes))
    mine = [f for f in ours if f.get("forecaster_version") == live_version]
    unsettled = [f for f in mine if f.get("target") not in outcomes]
    call = None
    if unsettled:
        cur = max(unsettled, key=lambda f: f.get("frozen_at") or "")
        mkt = market.get(cur.get("target"))
        call = {"label": str(cur.get("target")), "ours": cur.get("probability"),
                "market": (mkt or {}).get("probability"), "last_actual": None,
                "as_of": cur.get("frozen_at")}
    settled = sorted((f for f in mine if f.get("target") in outcomes),
                     key=lambda f: f.get("target") or "")
    trail = []
    for f in settled[-TRAIL_N:]:
        mkt = market.get(f.get("target"))
        trail.append({"label": str(f.get("target")), "ours": f.get("probability"),
                      "market": (mkt or {}).get("probability"),
                      "actual": outcomes[f.get("target")]})
    return call, trail


def _prob_card(*, key: str, title: str, predicts: str, detail_href: str, display_only: bool,
               forecaster: str, market_forecaster: str,
               forecasts: Sequence[Mapping[str, Any]], outcomes: Mapping[str, float],
               record: dict | None) -> dict[str, Any]:
    call, trail = _prob_parts(forecaster=forecaster, market_forecaster=market_forecaster,
                              forecasts=forecasts, outcomes=outcomes)
    return {"key": key, "title": title, "predicts": predicts, "detail_href": detail_href,
            "display_only": display_only, "call": call, "record": record,
            "trail": trail, "trail_kind": "probability", "next_release": None}


def build_macro(*, jobs_rows: Sequence[Mapping[str, Any]],
                scoreboard_rows: Sequence[Mapping[str, Any]],
                journal_scores: Sequence[Mapping[str, Any]],
                journal_forecasts: Sequence[Mapping[str, Any]],
                journal_settlements: Sequence[Mapping[str, Any]],
                today: date) -> dict[str, Any]:
    """The /api/macro body. Every input may be empty (a failed read upstream);
    the affected sections come out None/empty, never fabricated."""
    runs = {r.get("engine"): r for r in scoreboard_rows}
    outcomes = {s.get("target"): s.get("outcome")
                for s in journal_settlements if s.get("outcome") is not None}
    scores = {(s.get("forecaster"), s.get("forecaster_version")): s for s in journal_scores}

    # KXU3 folds into the Jobs card (the audit's call: the unemployment level is
    # the same release's second number, not a fourth card). Call and record come
    # from the journal rows; absent until the forecaster has frozen or settled.
    u3_scores = [s for (name, _v), s in scores.items() if name == "unrate_nowcast"]
    u3_record = _journal_record(max(u3_scores, key=lambda s: s.get("n_settled") or 0) if u3_scores else None)
    u3_call, _u3_trail = _prob_parts(forecaster="unrate_nowcast",
                                     market_forecaster="kalshi_implied_unrate",
                                     forecasts=journal_forecasts, outcomes=outcomes)
    u3 = {"call": u3_call, "record": u3_record} if (u3_call or u3_record) else None

    # The Macro dashboard is Jobs + CPI + PPI (Kevin's redesign, 2026-11-03):
    # oil left for its own Commodities tab, and CPI/PPI are full cards again
    # so the page is one glanceable grid. CPI stays display_only -- it is a
    # wrapped Cleveland Fed nowcast by the audit's verdict, and its record
    # still reads from the scoreboard run. PPI is our own journal model; it
    # has no detail page, so its card links to the Model Tracker.
    ppi_scores = [s for (name, _v), s in scores.items() if name == "ppi_nowcast"]
    ppi_record = _journal_record(max(ppi_scores, key=lambda s: s.get("n_settled") or 0) if ppi_scores else None)

    cards = [
        _jobs_card(jobs_rows, _scoreboard_record(runs.get("labor_nowcast")), today, u3=u3),
        _prob_card(key="cpi", title="CPI", predicts="Next CPI print",
                   detail_href="/cpi", display_only=True,
                   forecaster="cpi_nowcast", market_forecaster="kalshi_implied_cpi",
                   forecasts=journal_forecasts, outcomes=outcomes,
                   record=_scoreboard_record(runs.get("cpi_nowcast"))),
        _prob_card(key="ppi", title="PPI", predicts="Next PPI print",
                   detail_href="/journal", display_only=False,
                   forecaster="ppi_nowcast", market_forecaster="kalshi_implied_ppi",
                   forecasts=journal_forecasts, outcomes=outcomes, record=ppi_record),
    ]
    return {"as_of": today.isoformat(), "quick": [], "cards": cards}


MACRO_FORECASTERS = ("cpi_nowcast", "kalshi_implied_cpi", "ppi_nowcast", "kalshi_implied_ppi",
                     "unrate_nowcast", "kalshi_implied_unrate")


def compose_macro(supabase) -> tuple[dict[str, Any], bool]:
    """The /api/macro payload plus a degraded flag: (payload, degraded).

    The reads the endpoint used to make inline, moved here so the hourly
    precompute (tradehub/precompute.py) builds the identical payload.
    Per-source isolation is the design: one dead source degrades its own
    card's sections (and sets degraded, so the result is never cached or
    snapshotted as if it were whole) instead of taking the dashboard down.
    """
    import logging
    from datetime import datetime, timezone

    from tradehub.gate_status import DEFAULT_GATE_STATUS, latest_gate_statuses
    from tradehub.journal import store
    from tradehub.scoreboard import current_runs as _current_runs

    log = logging.getLogger(__name__)
    degraded = False

    def guarded(read, fallback):
        nonlocal degraded
        try:
            return read()
        except Exception:  # noqa: BLE001 - per-source isolation is the design
            log.exception("macro source read failed")
            degraded = True
            return fallback

    runs = guarded(lambda: store.select_all(
        supabase, "backtest_runs", lambda q: q, ("id",)), [])
    rows = _current_runs(runs) if runs else []
    pairs = {(r["engine"], r["engine_version"]) for r in rows if r["engine"] and r["engine_version"]}
    if pairs:
        try:
            promotion = latest_gate_statuses(supabase, pairs)
        except Exception:  # noqa: BLE001 - fails closed, like the scoreboard
            log.exception("macro promotion lookup failed")
            degraded = True
            promotion = {}
        for r in rows:
            r["promotion_status"] = promotion.get((r["engine"], r["engine_version"]), DEFAULT_GATE_STATUS)
    jobs_rows = guarded(lambda: (supabase.table("jobs_scorecard").select("*")
                                 .eq("series", "payrolls").order("reference_month").execute().data or []), [])
    scores = guarded(lambda: store.select_all(
        supabase, "journal_scores", lambda q: q,
        ("forecaster", "forecaster_version")), [])
    forecasts = guarded(lambda: store.select_all(
        supabase, "journal_forecasts",
        lambda q: q.in_("forecaster", list(MACRO_FORECASTERS)), ("id",)), [])
    # Only the macro forecasts' targets: the whole table is 613k rows, read hourly by offset pages.
    settlements = guarded(lambda: store.settlement_rows(supabase, [f["target"] for f in forecasts if f.get("target")]), [])
    payload = build_macro(jobs_rows=jobs_rows, scoreboard_rows=rows, journal_scores=scores,
                          journal_forecasts=forecasts, journal_settlements=settlements,
                          today=datetime.now(timezone.utc).date())
    return payload, degraded
