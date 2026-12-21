#!/usr/bin/env python3
"""Is anything broken in the background? Runs every minute on the VPS host, from the deploy crontab.

On 2026-12-21 the database gateway returned 502 for 6 hours: live trading stopped, every job failed,
and nobody was told, because the alert itself is a database row. So this check needs neither the
database nor the app: standard library only, state and result in plain files. The site reads the
result (GET /api/background-status): a banner for what matters now, a card on Health for the rest.

Install (the repo copy is the source): scp to /home/deploy/background_check.py, then in the crontab
* * * * * flock -n /tmp/background-check.lock python3 /home/deploy/background_check.py >> /home/deploy/background-check.log 2>&1
"""
from __future__ import annotations

import calendar
import glob
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CACHE = "/opt/stack/volumes/tradehub-cache"
OUT = f"{CACHE}/background_status.json"
LOGS = "/home/deploy"
STATE = f"{LOGS}/.background-check.json"
HOST = "40-160-91-131.sslip.io"
SITES = {"trade": "Trade hub", "sports": "Sports hub", "nfl": "NFL", "nba": "NBA", "cfb": "College football",
         "pl": "Premier League", "f1": "F1"}
# A deploy recreates the app container for a minute or two, so nothing counts as down before this.
GRACE_MIN = 4
GRACE = {"job:news": 45}   # GDELT often publishes a file late; the next run backfills it
# What each thing is and what its failure means for the reader. Only facts the code backs.
ABOUT = {
    "db": ("Database", "Live trading stops and pages show old or missing numbers."),
    "live-lane": ("Live trading", "No new real-money bets are being placed."),
    "api": ("Trade hub data", "Pages on this site can't load fresh numbers."),
    "ticks:kalshi_top": ("Kalshi price recorder", "Prices missed now can't be recovered for later tests."),
    "ticks:hl": ("Market price recorder", "Prices missed now can't be recovered for later tests."),
    "disk": ("Server disk", "When it fills up, jobs and updates start failing."),
    "memory": ("Server memory", "Jobs may be killed partway through."),
    "job:scan": ("Hourly forecast scan", "Forecasts wait for the next run."),
    "job:settle": ("Settling finished markets", "Finished markets wait for the next run to be scored."),
    "job:journal": ("Prediction journal", "Forecast scores wait for the next run."),
    "job:portfolio": ("Paper portfolio snapshot", "The paper portfolio shows its last saved numbers."),
    "job:paper-orders": ("Paper orders", "Paper orders and fills go unchecked until the next run."),
    "job:paper-protect": ("Paper stop orders", "Paper stops and fills go unchecked until the next run."),
    "job:orderbooks": ("Kalshi order-book snapshot", "One hour of research data is missing."),
    "job:news": ("Energy news feed", "News figures wait for the next run."),
    "job:ideas-shadow": ("Ideas shadow track", "Ideas' paper record misses this run."),
    "job:whale-fade": ("Whale-fade paper test", "The paper test misses this run."),
    "job:paper-feed": ("Sports paper prices", "The sports paper ledger misses this price reading."),
    "log:band-crossing": ("Valuation zone scan", "Moves between valuation zones aren't logged until it works."),
    "log:level-watcher": ("Price-level watcher", "Watched price levels may not trigger alerts."),
    "log:fifteen-min": ("15-minute paper rules", "The paper tests miss this window."),
    "log:fifteen-tape": ("15-minute price tape", "The 15-minute markets miss this reading."),
    "log:fifteen-rule-build": ("Strategy scoreboard build", "Strategy Lab shows its last built numbers."),
    "log:precompute": ("Page refresh", "Some pages show their last saved numbers."),
    "log:valuation-watch": ("Valuation refresh", "Guidance shows its last saved valuations."),
    "log:hubdb-backup": ("Database backup", "The newest backup is missing."),
}
CAUSES = (  # first match wins
    (r"50[234]\b|Bad Gateway|Gateway Time|state_unreadable", "couldn't reach the database"),
    (r"exit 137|MemoryError|oom-kill", "ran out of memory"),
    (r"No space left", "the disk is full"),
    (r"result: timeout|run: timeout|TimeoutExpired", "took too long and was stopped"),
    (r"Traceback|exit \d|\"errors\"|failed: ", "crashed"),
)
# A cron log's newest output shows one of these when its run failed.
LOG_ERROR = re.compile(rb'Traceback \(most recent call last\)|"errors": \["|Bad Gateway|": "failed: ')
SKIP_LOGS = {"kalshi-live.log", "background-check.log"}   # the live lane has its own check
# Each check gives (key, label, ok, detail). ok None = no new evidence, keep the last answer.
# A scheduled job adds (when that run ended, when it next runs).
Check = tuple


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


def epoch(stamp: str) -> float | None:
    """systemd's "Mon 2026-12-21 19:05:41 UTC"."""
    try:
        return float(calendar.timegm(time.strptime(stamp.strip(), "%a %Y-%m-%d %H:%M:%S UTC")))
    except ValueError:
        return None


def check_jobs() -> list[Check]:
    names = subprocess.run(["systemctl", "list-units", "--all", "--no-legend", "--plain", "tradehub-*.service",
                            "paper-feed.service"], capture_output=True, text=True, timeout=20).stdout
    out = []
    for unit in (line.split()[0] for line in names.splitlines() if line.strip()):
        show = subprocess.run(["systemctl", "show", unit, "-p", "Result", "-p", "ActiveState", "-p",
                               "ExecMainStatus", "-p", "ExecMainExitTimestamp"], capture_output=True, text=True, timeout=20).stdout
        p = dict(line.split("=", 1) for line in show.splitlines() if "=" in line)
        name = unit.removesuffix(".service").removeprefix("tradehub-")
        # A running job has reset its Result, which says nothing about the run that failed before it.
        ok = None if p.get("ActiveState") == "activating" else p.get("Result") == "success"
        timer = subprocess.run(["systemctl", "show", unit.replace(".service", ".timer"), "-p", "NextElapseUSecRealtime"],
                               capture_output=True, text=True, timeout=20).stdout.partition("=")[2]
        out.append((f"job:{name}", f"{name} job", ok,
                    f"last run: {p.get('Result', '?')} (exit {p.get('ExecMainStatus', '?')})",
                    epoch(p.get("ExecMainExitTimestamp", "")), epoch(timer)))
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


def describe(key: str, label: str, detail: str, since: float | None, db_outages: list[tuple]) -> dict:
    """The reader's version of a check: a plain name, the likely cause, what it means."""
    name, means = ABOUT.get(key, (label, "This task's last run didn't finish." if key.startswith(("job:", "log:"))
                                  else "The site may not load."))
    cause = next((text for rx, text in CAUSES if re.search(rx, detail)), None)
    if key in ("db", "api") or key.startswith("site:"):
        cause = "isn't answering"
    elif key in ("disk", "memory"):
        cause = detail   # "96% full"
    elif key.startswith("ticks:"):
        cause = "stopped writing"
    elif key == "live-lane" and cause is None:
        cause = "stopped itself" if detail.startswith("stopped itself") else "the trading loop isn't running"
    elif since and key.startswith("job:") and any(a <= since <= b for a, b in db_outages):
        cause = "the database was down when it ran"
    return {"label": name, "means": means, "cause": cause or "failed"}


def judge(checks: list[Check], state: dict, now: float) -> dict:
    """Fold this run into the state: how long each thing has been failing, and the outage history."""
    seen, events = state.setdefault("checks", {}), state.setdefault("events", [])
    for key, label, ok, detail, *extra in checks:
        c = seen.setdefault(key, {"since": None, "down": False})
        c["label"] = label
        ran, c["next"] = extra or (None, None)
        if ok is None:
            continue
        c["detail"], c["at"] = detail, now
        if ok:
            if c["down"]:
                events.append({"key": key, "label": label, "start": c["since"], "end": now, "detail": c.get("why", "")})
            c.update(since=None, down=False)
            c.pop("why", None)
        else:
            c["since"] = min(c["since"] or now, ran or now)
            c["why"] = detail
    for key, c in seen.items():
        if c["since"] and now - c["since"] >= 60 * GRACE.get(key, GRACE_MIN):
            c["down"] = True
    state["events"] = events[-50:]
    outages = [(e["start"], e["end"]) for e in state["events"] if e["key"] == "db"]
    if (db := seen.get("db", {})).get("since"):
        outages.append((db["since"], now))
    rows = [{"key": k, "down": c["down"], "since": c["since"] if c["down"] else None, "next": c.get("next"),
             "job": k.startswith(("job:", "log:")), "detail": c.get("detail", ""),
             **describe(k, c["label"], c.get("detail", ""), c["since"], outages)} for k, c in seen.items()]
    past = [{**e, "label": describe(e["key"], e["label"], e["detail"], None, [])["label"]} for e in state["events"][::-1]]
    # The database and the trading loop first: when they fail, the job failures are usually their fault.
    first = {"db": 0, "live-lane": 1}
    rows.sort(key=lambda r: (not r["down"], first.get(r["key"], 2), r["since"] or 0, r["label"]))
    return {"built_at": now, "checks": rows, "events": past}


def write_json(path: str, value: dict) -> None:
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp, path)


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
        lines = [f"DOWN: {k} - {down[k]['detail']}" for k in new] + [f"BACK: {k}" for k in fixed]
        print(time.strftime("%FT%TZ", time.gmtime(now)), " | ".join(lines), flush=True)


if __name__ == "__main__":
    main()
