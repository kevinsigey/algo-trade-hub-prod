"""Paper auto-picker per market (Kevin, 2026-12-16): replays, day by day, a cautious
switch to whichever rule has done best so far, and flags a switch for Kevin to approve.

Walk-forward on each model's board ``daily`` rows ([day, trades, cents]): before each
day, stay on the live rule unless a challenger has MIN_TRADES trades and beats the live
rule's average so far by MARGIN_CENTS; then score that day's trades of the pick.
Replayed Dec 16 over Nov 6-Dec 16: chasing the daily leader lost 3c a trade on Brent
(15 switches); this cautious form matched the live rule except on silver (+4c -> +8c).

A suggestion is a notification, never a switch: a challenger with SUGGEST_TRADES
trades whose band low end sits above the live rule's average. Killed tests never are.
"""

from __future__ import annotations

from typing import Any

MIN_TRADES = 80
MARGIN_CENTS = 5.0
SUGGEST_TRADES = 150


def _pick(hist: dict[str, list[float]]) -> str:
    n, c = hist.get("live", (0, 0.0))
    if n < 30:
        return "live"
    base = c / n
    ok = {v: c / n for v, (n, c) in hist.items()
          if v != "live" and n >= MIN_TRADES and c / n > base + MARGIN_CENTS}
    return max(ok, key=ok.get) if ok else "live"


def _cents(acc: list[float]) -> float | None:
    return round(acc[1] / acc[0], 2) if acc[0] else None


def pick(card: dict[str, Any], killed: set[str] = frozenset()) -> dict[str, Any] | None:
    """The card's walk-forward auto-pick record, current pick and suggestion."""
    models = {m["version"]: m for m in card.get("models", []) if m.get("daily")}
    if "live" not in models:
        return None
    by = {v: {d: (n, c) for d, n, c in m["daily"]} for v, m in models.items()}
    hist = {v: [0, 0.0] for v in by}
    picker, main = [0, 0.0], [0, 0.0]
    switches, current = 0, "live"
    for day in sorted({d for days in by.values() for d in days}):
        choice = _pick(hist)
        switches += choice != current
        current = choice
        for acc, v in ((picker, choice), (main, "live")):
            if day in by[v]:
                acc[0] += by[v][day][0]
                acc[1] += by[v][day][1]
        for v, days in by.items():
            if day in days:
                hist[v][0] += days[day][0]
                hist[v][1] += days[day][1]
    live = models["live"]
    suggest = None
    for v, m in models.items():
        lo = (m.get("edge") or {}).get("band_lo")
        if (v == "live" or v in killed or m.get("trades", 0) < SUGGEST_TRADES or lo is None
                or live.get("net_cents") is None or lo <= live["net_cents"]):
            continue
        if suggest is None or lo > suggest["band_lo"]:
            suggest = {"version": v, "label": m.get("label") or v, "trades": m["trades"],
                       "net_cents": m.get("net_cents"), "band_lo": lo}
    return {"picker_cents": _cents(picker), "picker_trades": picker[0],
            "main_cents": _cents(main), "main_trades": main[0], "switches": switches,
            "current": current,
            "current_label": models[current].get("label") or current,
            "suggest": suggest}



def announce(client, cards: list[dict]) -> None:
    """One gate alert per market and suggested rule, ever (write_gate_alert dedupes).
    A request for Kevin's word, never a switch. Fail-soft."""
    from tradehub.gate_alerts import write_gate_alert
    for card in cards:
        s = (card.get("auto_pick") or {}).get("suggest")
        if s:
            write_gate_alert(
                client, family="fifteen", version=f"autopick:{card['series']}:{s['version']}",
                event="suggest", title=f"{card['commodity']}: suggest switching to {s['label']}",
                body=(f"{s['trades']} paper trades at {s['net_cents']:+.1f}c a contract; even its "
                      f"unlucky end ({s['band_lo']:+.1f}c) beats the live rule's average. "
                      "Check it at the real price; a switch needs Kevin's word."),
                evidence={"series": card["series"], **s})
