"""Strategies page: the trials that are not 15-minute models (Kevin,
2026-11-24). One read-only GET that assembles one row per preregistered
shadow from its existing evaluator -- counts, a headline score and a
status only; no tickers, no positions, no order path. Each row is
fail-soft on its own: an unreadable store reads as "no public read yet".
The 15-minute shadows are not here; the page reads them off the
fifteen-rule board it already fetches."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from tradehub.api.dependencies import get_supabase
from tradehub.api.swr import SwrCache

router = APIRouter()


def _row(id_, name, tests, needed, unit):
    return {"id": id_, "name": name, "tests": tests, "n": None, "needed": needed,
            "unit": unit, "score": None, "score_label": None,
            "status": "no_read", "note": None}


def v7_pairs(supa) -> int:
    """Settled pairs as the prereg counts them: a v7 target that settled,
    with a v4 row for it decided on the same pass (equal `decided_at`).
    ~80s of paged reads at 24k targets, so it runs in its own hourly job (scripts/oil_v7_pairs_run)."""
    from tradehub.journal import store
    from tradehub.journal.forecasters.oil_hl import HL_VERSION
    from tradehub.journal.forecasters.oil_v7 import RV_VERSION

    v7 = store.fetch_forecasts(supa, "oil_wti_hourly", RV_VERSION)
    targets = sorted({r["target"] for r in v7})
    settled = store.fetch_settlements(supa, targets) if targets else {}
    v4 = {r["target"]: (r.get("payload") or {}).get("decided_at")
          for r in (store.fetch_forecasts(supa, "oil_wti_hourly", HL_VERSION, targets) if targets else [])}
    return len({r["target"] for r in v7
                if r["target"] in settled
                and v4.get(r["target"]) is not None
                and v4[r["target"]] == (r.get("payload") or {}).get("decided_at")})


def _oil_v7(_supa, row):
    """From the hourly journal job's snapshot. Stale past 4 hours reads as no read."""
    from tradehub import snapshots

    snap = snapshots.read_snapshot("oil_v7_pairs", max_age_seconds=4 * 3600)
    if snap is None:
        raise LookupError("no fresh oil_v7_pairs snapshot")
    row["n"] = snap["payload"]["n"]
    row["status"] = "recording"
    row["note"] = "Verdict on the paired Brier vs v4 at 300 settled pairs or Jan 15, 2027"


def _leaps(supa, row):
    from tradehub import leaps_shadow as ls

    s = ls.trial_summary(ls._rows(supa), now=datetime.now(timezone.utc),
                         stored=ls._stored_verdicts(supa))
    gate = s["gate"]
    row["n"], row["needed"] = gate["pairs"], gate["needed"]
    row["status"] = {"killed": "killed", "pass": "eligible", "complete": "eligible"}.get(gate["state"], "recording")
    if s.get("mean_carry_drag_pct") is not None:
        row["score"], row["score_label"] = round(s["mean_carry_drag_pct"], 2), "carry drag %/yr"
    row["note"] = gate.get("reason")


def _band(supa, row):
    from tradehub.valuation import band_crossing as bc

    rows = (supa.table(bc.CROSSINGS).select("action, score_20").execute().data) or []
    f = bc.falsifier_summary(rows)
    row["n"], row["needed"] = f["graded"], f["gate"]
    row["score"], row["score_label"] = f["mean_score"], "mean +20d score"
    row["status"] = {"survived": "eligible", "shelved": "killed"}.get(f["status"], "recording")


def _watcher(supa, row):
    from tradehub import level_watcher as lw

    fams = (supa.table(lw.FAMILY_STATE).select("*").execute().data) or []
    row["n"] = max((int(f.get("graded_count") or 0) for f in fams), default=0)
    row["needed"] = lw.DEMOTION_GATE
    demoted = sum(1 for f in fams if f.get("demoted_at"))
    row["status"] = "killed" if fams and demoted == len(fams) else "recording"
    row["note"] = f"{len(fams)} rule famil{'y' if len(fams) == 1 else 'ies'}, {demoted} demoted; bar is per family"


def _valuation(supa, row):
    from tradehub.valuation import grading, verdict_store

    a = grading.authority_summary(verdict_store.all_grades(supa))
    row["n"], row["needed"] = a["relative_passes"], a["gate"]
    row["score"], row["score_label"] = a["pass_rate"], "pass rate"
    row["status"] = "eligible" if a["status"] == "authority_gate_met" else "recording"
    row["note"] = f"{a['graded_verdicts']} verdicts graded"


def _weekend_fade(_supa, row):
    """From the daily snapshot (#640); no table. Stale past 4 days reads as no read."""
    from tradehub import snapshots

    snap = snapshots.read_snapshot("weekend_fade", max_age_seconds=4 * 86400)
    if snap is None:
        raise LookupError("no fresh weekend_fade snapshot")
    p = snap["payload"]
    spy = p["forward"]["spy"]
    row["n"], row["status"] = spy["n"], p["state"]
    row["score"], row["score_label"] = spy["mean_pct"], "mean % / trade"
    ins = (p.get("in_sample") or {}).get("spy") or {}
    row["note"] = (f"In-sample (not counted): {ins.get('n')} SPY trades, "
                   f"{ins.get('mean_pct')}% each after cost")


def _oil_stop_loss(_supa, row):
    """From the daily snapshot (#647); no table. `needed` is a planning number:
    the band decides. Stale past 4 days reads as no read."""
    from tradehub import snapshots

    snap = snapshots.read_snapshot("oil_stop_loss", max_age_seconds=4 * 86400)
    if snap is None:
        raise LookupError("no fresh oil_stop_loss snapshot")
    s = snap["payload"]["summary"]
    by = s["by_status"]
    row["n"], row["status"] = s["n"], s["state"]
    row["score"], row["score_label"] = s["diff_cents"], "¢ a trade vs holding"
    band = ("band after 5 days" if s["band_lo_cents"] is None
            else f"band {s['band_lo_cents']:+.1f} to {s['band_hi_cents']:+.1f}¢")
    row["note"] = (f"{by.get('stopped', 0)} stopped, {band}; not counted: "
                   f"{by.get('no_stop', 0)} bought at 35¢ or less, "
                   f"{by.get('gap', 0) + by.get('unsettled', 0)} unmeasurable")


def _oil_real_ask(_supa, row):
    """From the same nightly job as the stop-loss. Stale past 4 days reads as no read."""
    from tradehub import snapshots

    snap = snapshots.read_snapshot("oil_real_ask", max_age_seconds=4 * 86400)
    if snap is None:
        raise LookupError("no fresh oil_real_ask snapshot")
    s = snap["payload"]["summary"]
    by = s["by_status"]
    row["n"], row["status"] = s["n"], s["state"]
    row["score"], row["score_label"] = s["net_cents"], "¢ a contract"
    parts = ["band after 5 days" if s["band_lo_cents"] is None
             else f"band {s['band_lo_cents']:+.1f} to {s['band_hi_cents']:+.1f}¢"]
    if s["priced"]:
        parts.append(f"all {s['priced']} decisions with a quote, bought or not: {s['recorded_cents']:+.1f}¢ at the saved price, "
                     f"{s['all_cents']:+.1f}¢ at the real one")
    parts.append(f"not bought: {by.get('edge_gone', 0) + by.get('price_ran', 0)} no longer worth buying, "
                 f"{by.get('no_quote', 0)} no usable quote; {by.get('gap', 0) + by.get('unsettled', 0)} unmeasurable")
    row["note"] = "; ".join(parts)


FILE_BACKED = (_oil_v7, _weekend_fade, _oil_stop_loss, _oil_real_ask)  # served without a DB

TRIALS = [
    ("oil-hourly-v7", "Hourly oil v7 (realised-vol spread)",
     "Does a 1-minute realised-vol spread forecast WTI hourly better than v4?", 300, "settled pairs", _oil_v7),
    ("leaps", "LEAPS shadow",
     "Do deep LEAPS deliver a share position's gains for less cash?", 4, "pairs", _leaps),
    ("band-crossing", "Band-crossing grader",
     "Do buys at the valuation band edges beat the market over 20 days?", 20, "graded entries", _band),
    ("level-watcher", "Level watcher",
     "Do price-level alerts call the next 5 days' move?", 20, "graded triggers", _watcher),
    ("valuation-debates", "Valuation debates",
     "Do the debate verdicts beat their peers over 20–60 days?", 40, "passing verdicts", _valuation),
    ("weekend-fade", "Weekend fade",
     "Do SPY/QQQ run against BTC's weekend move after the open?", 40, "forward trades", _weekend_fade),
    ("oil-stop-loss", "Oil stop-loss at 35¢",
     "Does selling a 15-minute oil trade once its bid hits 35¢ beat holding it to the close?",
     350, "scored trades", _oil_stop_loss),
    ("oil-real-ask", "Oil at the real price",
     "Does the main oil rule make money at the price Kalshi showed when the order would have gone out?",
     330, "trades", _oil_real_ask),
]


# Dec 17: v7 passed 24k rows and the paged reads took 15-60s, so the Lab trials never reached
# the page. The trials move hourly at most; a 5-minute copy is exact enough.
_TRIALS_CACHE = SwrCache(300)


@router.get("/api/strategies/trials", tags=["Strategies"])
def strategies_trials(supabase=Depends(get_supabase)) -> dict:
    return _TRIALS_CACHE.get(lambda: _build_trials(supabase), client=supabase)


def _build_trials(supabase) -> dict:
    out = []
    for id_, name, tests, needed, unit, fill in TRIALS:
        row = _row(id_, name, tests, needed, unit)
        if supabase is not None or fill in FILE_BACKED:
            try:
                fill(supabase, row)
            except Exception:  # noqa: BLE001 -- one bad store never hides the others
                row.update(_row(id_, name, tests, needed, unit))
        out.append(row)
    return {"trials": out}


@router.get("/api/calibration-map", tags=["Strategies"])
def get_calibration_map():
    """Kalshi calibration map (Strategy Lab, Price map tab): where the market's
    own price is biased and whether that survives the spread and fee. Built
    nightly by a host cron running tradehub/sql/calibration_map.sql in the DB
    container; this only serves the file. Missing or unreadable is a 503."""
    import json
    import os
    from pathlib import Path

    from fastapi import HTTPException

    path = Path(os.environ.get("TRADEHUB_CALIBRATION_MAP", "/cache/calibration_map.json"))
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        raise HTTPException(503, detail="calibration map not built yet (nightly job)")
    except (OSError, ValueError) as exc:
        raise HTTPException(503, detail=f"calibration map unreadable: {exc}")
