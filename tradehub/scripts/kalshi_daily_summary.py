"""Daily Telegram summary of live trades by model (Kevin, 2026-12-28).

Cron at 00:05 ET: yesterday's settled live trades grouped by market, model and side, with
7-day and since-Dec-1 running totals per model, so the record can be followed over time.
The model is the schedule rule that owned the decision's ET block (gold/silver NO can come
from either rule, so they're labelled by market alone).
"""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date, datetime, timedelta

from tradehub import health_alerts
from tradehub.kalshi_live_lane import ET, LANE, METALS_NO_SERIES, ORDERS, _dt, _select_all, scheduled

SINCE = date(2026, 12, 1)
NAMES = {"KXWTI15M": "WTI", "KXBRENT15M": "Brent", "KXGOLD15M": "Gold", "KXSILVER15M": "Silver",
         "KXNATGAS15M": "Natgas"}


def model_of(r: dict) -> str:
    market = NAMES.get(r["series"], r["series"])
    if r["series"] in METALS_NO_SERIES:
        return f"{market} {r['side'].upper()}"
    if r.get("lane") != LANE:   # pre-schedule lanes: live-side50-v1, live-trend-v1, live-raw-v1
        rule = str(r.get("lane") or "?").removeprefix("live-").removesuffix("-v1")
    else:
        rule, _ = scheduled(_dt(r.get("frozen_at") or r["created_at"]))
    return f"{market} {rule} {r['side'].upper()}"


def _line(label: str, rs: list[dict]) -> str:
    n = sum(int(r.get("contracts_filled") or 0) for r in rs)
    pnl = sum(float(r.get("pnl") or 0) for r in rs)
    wins = sum(1 for r in rs if float(r.get("pnl") or 0) > 0)
    cpc = f"{pnl / n * 100:+.1f}c" if n else "—"
    return f"{label}: {wins}/{len(rs)} won, {pnl:+.2f} ({cpc}/contract)"


def build_summary(rows: list[dict], day: date) -> str:
    settled = [r for r in rows if r.get("status") == "settled"]
    et_day = lambda r: _dt(r.get("settled_at") or r["window_close"]).astimezone(ET).date()
    today = [r for r in settled if et_day(r) == day]
    week = [r for r in settled if day - timedelta(days=6) <= et_day(r) <= day]
    alltime = [r for r in settled if SINCE <= et_day(r) <= day]
    out = [f"Kalshi live, {day:%a %b %-d}"]
    if not today:
        out.append("No settled trades.")
    else:
        groups: dict[str, list] = defaultdict(list)
        for r in today:
            groups[model_of(r)].append(r)
        out += [_line(k, v) for k, v in sorted(groups.items())]
        out.append(_line("Day total", today))
    skipped = defaultdict(int)
    for r in rows:
        if r.get("lane") == LANE and str(r.get("status", "")).startswith("skipped") \
                and _dt(r["created_at"]).astimezone(ET).date() == day:
            skipped[r["status"]] += 1
    if skipped:
        out.append("Not sent: " + ", ".join(f"{k.removeprefix('skipped_')} {v}" for k, v in sorted(skipped.items())))
    for title, part in (("Last 7 days", week), (f"Since {SINCE:%b %-d}", alltime)):
        groups = defaultdict(list)
        for r in part:
            groups[model_of(r)].append(r)
        out.append(f"\n{title}:")
        out += [_line(k, v) for k, v in sorted(groups.items())]
        out.append(_line("Total", part))
    return "\n".join(out)


def main() -> int:
    from tradehub.core.env import load_local_env
    from tradehub.core.supabase_client import get_client
    load_local_env()
    day = datetime.now(ET).date() - timedelta(days=1)
    text = build_summary(_select_all(get_client(), ORDERS), day)
    print(text)
    if "--dry-run" not in sys.argv:
        print("sent:", health_alerts.send_alert(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
