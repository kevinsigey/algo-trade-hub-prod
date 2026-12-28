"""Daily Telegram summary of live trades (Kevin, 2026-12-28).

Cron at 00:05 ET sends a glance: yesterday, last 7 days and since Dec 1, plus the best and worst
model this week. Kevin wanted it glanceable; the per-model breakdown is behind /details, and
/status gives the same glance for today so far. `--poll` (cron every minute) answers those
commands, only from TELEGRAM_CHAT_ID.
The model is the schedule rule that owned the decision's ET block (gold/silver NO can come
from either rule, so they're labelled by market alone).
"""

from __future__ import annotations

import sys
from collections import defaultdict
from datetime import date, datetime, timedelta

import requests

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


def build_details(rows: list[dict], day: date) -> str:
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


def _money(rs: list[dict]) -> float:
    return sum(float(r.get("pnl") or 0) for r in rs)


def build_summary(rows: list[dict], day: date, label: str = "Yesterday") -> str:
    """The glance: how we're doing as a whole, in five lines."""
    settled = [r for r in rows if r.get("status") == "settled"]
    et_day = lambda r: _dt(r.get("settled_at") or r["window_close"]).astimezone(ET).date()
    today = [r for r in settled if et_day(r) == day]
    week = [r for r in settled if day - timedelta(days=6) <= et_day(r) <= day]
    alltime = [r for r in settled if SINCE <= et_day(r) <= day]
    d = _money(today)
    dot = "⚪" if not today else ("🟢" if d >= 0 else "🔴")
    wins = sum(1 for r in today if float(r.get("pnl") or 0) > 0)
    out = [f"{dot} Kalshi live, {day:%a %b %-d}",
           f"{label}: {d:+.2f} ({wins} of {len(today)} won)" if today else f"{label}: no trades",
           f"7 days: {_money(week):+.2f} · since {SINCE:%b %-d}: {_money(alltime):+.2f}"]
    groups: dict[str, list] = defaultdict(list)
    for r in week:
        groups[model_of(r)].append(r)
    if groups:
        ranked = sorted(groups.items(), key=lambda kv: _money(kv[1]))
        (wk, wv), (bk, bv) = ranked[0], ranked[-1]
        out.append(f"Best: {bk} {_money(bv):+.2f} · worst: {wk} {_money(wv):+.2f}")
    out.append("/details for the breakdown")
    return "\n".join(out)


def _rows():
    from tradehub.core.env import load_local_env
    from tradehub.core.supabase_client import get_client
    load_local_env()
    return _select_all(get_client(), ORDERS)


def answer(text: str, rows_fn=_rows, now: datetime | None = None) -> str | None:
    """Reply for a command, or None when it isn't one of ours."""
    words = (text or "").strip().split()
    cmd = words[0].split("@")[0].lower() if words else ""
    now = now or datetime.now(ET)
    if cmd == "/status":
        return build_summary(rows_fn(), now.astimezone(ET).date(), label="Today so far")
    if cmd == "/details":
        return build_details(rows_fn(), now.astimezone(ET).date())
    if cmd in ("/start", "/help"):
        return "/status: today so far\n/details: by model, today, 7 days, since Dec 1"
    return None


def poll(get=requests.get) -> int:
    """Answer pending commands from Kevin's chat, then confirm them so none is answered twice."""
    token, chat = health_alerts._token(), health_alerts._chat_id()
    if not token or not chat:
        return 0
    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:   # a requests error carries the URL, which holds the token: log only the class name
        updates = get(url, params={"timeout": 0}, timeout=10).json().get("result") or []
    except (requests.RequestException, ValueError) as exc:
        print("poll failed:", type(exc).__name__)
        return 0
    for u in updates:
        msg = u.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue
        reply = answer(msg.get("text"))
        if reply:
            health_alerts.send_alert(reply)
    if updates:
        try:
            get(url, params={"offset": updates[-1]["update_id"] + 1, "timeout": 0}, timeout=10)
        except requests.RequestException as exc:
            print("confirm failed:", type(exc).__name__)
    return len(updates)


def main() -> int:
    if "--poll" in sys.argv:
        poll()
        return 0
    day = datetime.now(ET).date() - timedelta(days=1)
    text = build_summary(_rows(), day)
    print(text)
    if "--dry-run" not in sys.argv:
        print("sent:", health_alerts.send_alert(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
