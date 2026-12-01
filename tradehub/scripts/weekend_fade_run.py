"""Rebuild the weekend-fade record and write the "weekend_fade" snapshot (#640).

    python -m tradehub.scripts.weekend_fade_run [--in-sample]

Daily after the close. Forward sessions are those after PREREG_AT. The
two-year in-sample replay (not counted) is computed once and carried
forward from the previous snapshot; --in-sample recomputes it. The only
other write is a gate_switch alert on a verdict (notify only). No orders.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

from tradehub import snapshots
from tradehub import weekend_fade as wf

NAME = "weekend_fade"


def freeze(built: dict, prev_payload: dict | None) -> dict:
    """The forward record with history fixed (CodeRabbit on #654): a
    session already recorded keeps its stored row -- data arriving later
    (a backfilled anchor or bar) never moves it into or out of the gate's
    prefix -- and a published verdict never changes."""
    prev_forward = (prev_payload or {}).get("forward") or {}
    kept = {r["session"]: r for r in prev_forward.get("sessions", [])}
    rows = [kept.get(r["session"], r) for r in built["sessions"]]
    forward = wf.record(rows)
    prior = (prev_payload or {}).get("state")
    if prior in ("eligible", "killed"):
        forward["spy"]["state"] = prior
    return forward


def main(argv: list[str]) -> int:
    now = datetime.now(UTC)
    prereg_day = wf.PREREG_AT.astimezone(wf.ET).date()
    prev = snapshots.read_snapshot(NAME, max_age_seconds=10 * 365 * 86400, now=now)
    built = wf.build(now, start=prereg_day, end=now.date(),
                     fetch_closes=wf.live_closes, fetch_bars=wf.live_bars)
    forward = freeze(built, (prev or {}).get("payload"))
    in_sample = (prev or {}).get("payload", {}).get("in_sample")
    if in_sample is None or "--in-sample" in argv:
        in_sample = wf.build(now, start=prereg_day - timedelta(days=730), end=prereg_day - timedelta(days=1),
                             fetch_closes=wf.live_closes, fetch_bars=wf.live_bars)
        for sym in wf.SYMBOLS:  # not counted: the gate never reads it
            in_sample[sym.lower()].pop("state", None)
    state = forward["spy"]["state"]
    snapshots.write_snapshot(NAME, {"prereg_at": wf.PREREG_AT.isoformat(), "state": state,
                                    "forward": forward, "in_sample": in_sample}, now=now)
    if state != "recording":
        try:
            from tradehub.core.supabase_client import get_client
            from tradehub.gate_alerts import write_gate_alert
            spy = forward["spy"]
            write_gate_alert(get_client(), family="weekend", version="weekend-fade", event=state,
                             title=f"Weekend fade is {state}",
                             body=(f"{spy['n']} forward SPY trades, mean {spy['mean_pct']}% "
                                   f"(lower95 {spy['lower95_pct']}%). Promotion is Kevin's call."),
                             evidence={"spy": spy})
        except Exception as exc:  # noqa: BLE001 -- the snapshot is the record
            print(f"gate alert failed: {exc}")
    print(json.dumps({"at": now.isoformat(), "state": state, "spy": forward["spy"],
                      "in_sample_spy": {k: in_sample["spy"][k] for k in ("n", "mean_pct")}}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
