"""Every stock test the Strategy Lab board shows, mirroring the 15-minute
RawShadow list: one entry per test, with its preregistration, its units and
its pass bar. Workshop ideas register themselves from the ideas table
(workshop_entry); hub trials and, later, Muse feeds are listed here."""

from __future__ import annotations

from dataclasses import dataclass

from tradehub.stock_lab.kinds import kind_of


@dataclass(frozen=True)
class LabEntry:
    id: str
    label: str
    kind: str
    source: str
    spec: str | None
    prereg_at: str | None
    unit: str
    pass_bar: float | None
    plan_sd: float | None
    family: int = 1


def _trial(id_: str, label: str, kind: str, spec: str | None, unit: str) -> LabEntry:
    return LabEntry(id_, label, kind, f"trial:{id_}", spec, None, unit, None, None)


# The equity trials served by /api/strategies/trials (strategies.TRIALS ids).
TRIAL_ENTRIES: list[LabEntry] = [
    _trial("leaps", "LEAPS shadow", "option", "docs/spec-f-leaps-shadow-2026-11-11.md", "pairs"),
    _trial("band-crossing", "Band-crossing grader", "per_trade", None, "graded entries"),
    _trial("level-watcher", "Level watcher", "per_trade", "docs/superpowers/specs/2026-11-09-level-watcher-freeze.md",
           "graded triggers"),
    _trial("valuation-debates", "Valuation debates", "per_trade", None, "passing verdicts"),
    _trial("weekend-fade", "Weekend fade", "per_trade", "docs/superpowers/specs/2026-11-28-weekend-fade-prereg.md",
           "forward trades"),
]


def workshop_entry(idea: dict, spec: dict) -> LabEntry:
    return LabEntry(f"idea-{idea['id']}", idea.get("title") or f"Idea {idea['id']}", kind_of(spec),
                    f"workshop:{idea['id']}", f"/ideas/{idea['id']}", idea.get("live_at") or idea.get("tracked_at"),
                    "% excess vs benchmark", None, None)
