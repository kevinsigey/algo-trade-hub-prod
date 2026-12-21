#!/usr/bin/env python3
"""Is anything broken in the background? Runs every minute on the VPS host, from the deploy crontab.

On 2026-12-21 the database gateway returned 502 for 6 hours: live trading stopped, every job failed,
and nobody was told, because the alert itself is a database row. So this check needs neither the
database nor the app: standard library only, state and result in plain files. The site reads the
result (GET /api/background-status) and scripts/background_alert.py on Kevin's Mac polls it.

Install (the repo copy is the source): scp to /home/deploy/background_check.py, then in the crontab
* * * * * flock -n /tmp/background-check.lock python3 /home/deploy/background_check.py >> /home/deploy/background-check.log 2>&1
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CACHE = "/opt/stack/volumes/tradehub-cache"
OUT = f"{CACHE}/background_status.json"
LOGS = "/home/deploy"
STATE = f"{LOGS}/.background-check.json"
ENV_FILE = "/opt/stack/.env"
HOST = "40-160-91-131.sslip.io"
SITES = {"trade": "Trade hub", "sports": "Sports hub", "nfl": "NFL", "nba": "NBA", "cfb": "College football",
         "pl": "Premier League", "f1": "F1"}
# A deploy recreates the app container for a minute or two, so nothing counts as down before this.
GRACE_MIN = 4
GRACE = {"job:news": 45}   # GDELT often publishes a file late; the next run backfills it
# A failed job stays failed until its next run, a day away for some: after this it leaves the site-wide
# banner (`quiet`) and stays on the Health page.
JOB_BANNER_S = 2 * 3600
# A cron log's newest output shows one of these when its run failed.
LOG_ERROR = re.compile(rb'Traceback \(most recent call last\)|"errors": \["|Bad Gateway|": "failed: ')
SKIP_LOGS = {"kalshi-live.log", "background-check.log"}   # the live lane has its own check
# Each check gives (key, label, ok, detail). ok None = no new evidence, keep the last answer.
Check = tuple[str, str, "bool | None", str]


def http_status(url: str) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return True, f"HTTP {r.status}"
    except urllib.error.HTTPError as exc:
        return exc.code < 500, f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 - any failure to answer is the finding
        return False, f"no answer ({type(exc).__name__})"


def check_urls() -> list[Check]:
    want = [("db", "Database connection", f"https://db.{HOST}/rest/v1/")]
    want += [(f"site:{k}", f"{name} site", f"https://{k}.{HOST}/") for k, name in SITES.items()]
    want.append(("api", "Trade hub API", f"https://trade.{HOST}/api/background-status"))
    with ThreadPoolExecutor(len(want)) as pool:
        got = list(pool.map(lambda w: http_status(w[2]), want))
    return [(key, label, ok, detail) for (key, label, _), (ok, detail) in zip(want, got)]


def check_live_lane(lines: list[bytes], age_s: float) -> Check:
    """`lines`: the newest log lines, one JSON pass each. Kevin's own pause is not a fault."""
    key, label = "live-lane", "Live trading"
    if age_s > 180:
        return key, label, False, f"the trading loop last ran {age_s / 60:.0f} min ago"
    passes = []
    for line in lines:
        try:
            passes.append(json.loads(line)["kalshi_live"])
        except (ValueError, KeyError, TypeError):
            continue
    passes = [p if isinstance(p, dict) else {"refused": p} for p in passes[-5:]]
    if not passes:
        return key, label, False, "the trading loop's log has no readable pass"
    halted = passes[-1].get("halted")
    if halted == "paused_by_kevin":
        return key, label, True, "paused by Kevin"
    if halted and halted != "state_unreadable":
        return key, label, False, f"stopped itself: {halted}"
    bad = [p for p in passes if p.get("halted") or p.get("refused") or p.get("balance_unavailable")
           or (p.get("errors") and "balance" not in p)]
    if len(bad) == len(passes):
        why = bad[-1].get("halted") or bad[-1].get("refused") or (bad[-1].get("errors") or ["?"])[0]
        return key, label, False, f"every pass fails: {str(why)[:160]}"
    return key, label, True, "running"


def newest_age(folder: str, now: float) -> float:
    times = [e.stat().st_mtime for e in os.scandir(folder) if e.is_file()]
    return now - max(times) if times else float("inf")


def check_recorder(now: float) -> list[Check]:
    out = []
    for folder, label in (("kalshi_top", "Kalshi price recorder"), ("hl", "Market price recorder")):
        age = newest_age(f"{CACHE}/ticks/{folder}", now)
        out.append((f"ticks:{folder}", label, age < 180, f"last write {age:.0f}s ago"))
    return out


def check_jobs() -> list[Check]:
    names = subprocess.run(["systemctl", "list-units", "--all", "--no-legend", "--plain", "tradehub-*.service",
                            "paper-feed.service"], capture_output=True, text=True, timeout=20).stdout
    out = []
    for unit in (line.split()[0] for line in names.splitlines() if line.strip()):
        show = subprocess.run(["systemctl", "show", unit, "-p", "Result", "-p", "ActiveState", "-p",
                               "ExecMainStatus"], capture_output=True, text=True, timeout=20).stdout
        p = dict(line.split("=", 1) for line in show.splitlines() if "=" in line)
        name = unit.removesuffix(".service").removeprefix("tradehub-")
        # A running job has reset its Result, which says nothing about the run that failed before it.
        ok = None if p.get("ActiveState") == "activating" else p.get("Result") == "success"
        out.append((f"job:{name}", f"{name} job", ok,
                    f"last run: {p.get('Result', '?')} (exit {p.get('ExecMainStatus', '?')})"))
    return out


def check_logs(offsets: dict[str, int], folder: str = LOGS) -> list[Check]:
    """Each cron log's bytes since the last look. A quiet log keeps its last answer."""
    out = []
    for path in sorted(glob.glob(f"{folder}/*.log")):
        name = os.path.basename(path)
        if name in SKIP_LOGS:
            continue
        size, start = os.path.getsize(path), offsets.get(name)
        offsets[name] = size
        if start is None or size == start:   # first sight: old errors are history
            continue
        with open(path, "rb") as f:
            f.seek(max(start if size > start else 0, size - 2_000_000))
            new = f.read()
        job = name.removesuffix(".log")
        hit = None
        for hit in LOG_ERROR.finditer(new):
            pass
        detail = "last output is clean" if hit is None else new[hit.start():hit.start() + 200].decode(errors="replace")
        out.append((f"log:{job}", f"{job} job", hit is None, " ".join(re.sub(r"<[^>]*>", " ", detail).split())))
    return out


def check_disk() -> Check:
    s = os.statvfs("/")
    used = 100 * (1 - s.f_bavail / s.f_blocks)
    return "disk", "Server disk", used < 95, f"{used:.0f}% full"


def check_memory(meminfo: str) -> Check:
    kb = {m[0]: int(m[1]) for m in re.findall(r"(\w+):\s+(\d+) kB", meminfo)}
    free = 100 * kb["MemAvailable"] / kb["MemTotal"]
    return "memory", "Server memory", free > 7, f"{free:.0f}% available"


def judge(checks: list[Check], state: dict, now: float) -> dict:
    """Fold this run into the state: how long each thing has been failing, and the outage history."""
    seen, events = state.setdefault("checks", {}), state.setdefault("events", [])
    for key, label, ok, detail in checks:
        c = seen.setdefault(key, {"since": None, "down": False})
        c["label"] = label
        if ok is None:
            continue
        c["detail"], c["at"] = detail, now
        if ok:
            if c["down"]:
                events.append({"key": key, "label": label, "start": c["since"], "end": now, "detail": c.get("why", "")})
            c.update(since=None, down=False)
            c.pop("why", None)
        else:
            c["since"] = c["since"] or now
            c["why"] = detail
    for key, c in seen.items():
        if c["since"] and now - c["since"] >= 60 * GRACE.get(key, GRACE_MIN):
            c["down"] = True
    state["events"] = events[-50:]
    rows = [{"key": k, "label": c["label"], "down": c["down"], "since": c["since"] if c["down"] else None,
             "quiet": bool(c["down"] and k.startswith(("job:", "log:")) and now - c["since"] > JOB_BANNER_S),
             "detail": c.get("detail", "")} for k, c in seen.items()]
    # The database and the trading loop first: when they fail, the job failures are usually their fault.
    first = {"db": 0, "live-lane": 1}
    rows.sort(key=lambda r: (not r["down"], first.get(r["key"], 2), r["since"] or 0, r["label"]))
    return {"built_at": now, "checks": rows, "events": state["events"][::-1]}


def write_json(path: str, value: dict) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp, path)


def telegram(text: str) -> None:
    """Phone alert, only once Kevin has set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (scripts/set-vps-secret.sh)."""
    env = {}
    with open(ENV_FILE, encoding="utf-8") as f:
        for line in f:
            name, _, value = line.strip().partition("=")
            if name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                env[name] = value.strip("'\"")
    if not (env.get("TELEGRAM_BOT_TOKEN") and env.get("TELEGRAM_CHAT_ID")):
        return
    data = urllib.parse.urlencode({"chat_id": env["TELEGRAM_CHAT_ID"], "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage", data, 10).close()
    except Exception as exc:  # noqa: BLE001 - the URL holds the token, so name only the kind of failure
        print(f"telegram send failed: {type(exc).__name__}")


def guarded(key: str, label: str, fn) -> list[Check]:
    """One broken check must not hide the others."""
    try:
        got = fn()
        return got if isinstance(got, list) else [got]
    except Exception as exc:  # noqa: BLE001
        return [(key, label, False, f"check failed: {type(exc).__name__}: {exc}"[:200])]


def live_lane(now: float) -> Check:
    path = f"{LOGS}/kalshi-live.log"
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - 60_000))
        lines = f.read().splitlines()[-20:]
    return check_live_lane(lines, now - os.path.getmtime(path))


def main() -> None:
    now = time.time()
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    before = {k for k, c in state.get("checks", {}).items() if c.get("down")}
    checks = (guarded("urls", "Site checks", check_urls)
              + guarded("live-lane", "Live trading", lambda: live_lane(now))
              + guarded("ticks", "Price recorder", lambda: check_recorder(now))
              + guarded("jobs", "Scheduled jobs", check_jobs)
              + guarded("logs", "Job logs", lambda: check_logs(state.setdefault("offsets", {})))
              + guarded("memory", "Server memory", lambda: check_memory(open("/proc/meminfo").read()))
              + guarded("disk", "Server disk", check_disk))
    status = judge(checks, state, now)
    write_json(STATE, state)
    write_json(OUT, status)
    down = {r["key"]: r for r in status["checks"] if r["down"]}
    new, fixed = [k for k in down if k not in before], [k for k in before if k not in down]
    if new or fixed:
        lines = [f"DOWN: {down[k]['label']} - {down[k]['detail']}" for k in new[:8]]
        lines += [f"Back up: {state['checks'][k]['label']}" for k in fixed[:8]]
        text = "Trade hub\n" + "\n".join(lines)
        print(time.strftime("%FT%TZ", time.gmtime(now)), text.replace("\n", " | "), flush=True)
        telegram(text)


if __name__ == "__main__":
    main()
