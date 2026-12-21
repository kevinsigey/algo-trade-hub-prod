#!/usr/bin/env python3
"""A Mac notification when something behind the trade hub breaks, and when it recovers.

Runs every 2 minutes on Kevin's Mac (launchd com.tradehub.background-alert). It asks from outside the
server, so it also notices the whole server or the checker itself being down. Standard library only.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

URL = os.environ.get("BACKGROUND_STATUS_URL", "https://trade.40-160-91-131.sslip.io/api/background-status")
STATE = os.environ.get("BACKGROUND_ALERT_STATE", os.path.expanduser("~/tradehub-archive/background-alert.json"))
STALE_S = 300


def get(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return r.read()


def online():
    try:
        return b"Success" in get("http://captive.apple.com/hotspot-detect.html")
    except Exception:
        return False


def down_now():
    """{key: label} of what is broken; None when this Mac is offline and nothing can be said."""
    try:
        body = json.loads(get(URL))
        if not body.get("built_at") or time.time() - body["built_at"] > STALE_S:
            return {"checker": "The background checker"}
        return {c["key"]: c["label"] for c in body["checks"] if c["down"]}
    except Exception:
        return {"server": "The trade hub server"} if online() else None


def notify(title, text):
    subprocess.run(["osascript", "-e", "on run a", "-e",
                    'display notification (item 2 of a) with title (item 1 of a) sound name "Basso"', "-e", "end run",
                    title, text], check=False)


def main():
    try:
        with open(STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    known, misses = state.get("down", {}), state.get("misses", 0)
    now = down_now()
    if now is None:
        return
    # No answer or a stale file: could be a deploy, so wait for the third in a row.
    blind = "server" in now or "checker" in now
    misses = misses + 1 if blind else 0
    if blind and misses < 3:
        now = known
    elif blind:
        now = {**known, **now}  # what was broken before is not known to be fixed
    new = [v for k, v in now.items() if k not in known]
    fixed = [v for k, v in known.items() if k not in now]
    if new:
        notify("Trade hub: something is down", ", ".join(new[:4]) + (f" and {len(new) - 4} more" if len(new) > 4 else ""))
    if fixed:
        notify("Trade hub: back up", ", ".join(fixed[:4]) + (f" and {len(fixed) - 4} more" if len(fixed) > 4 else ""))
    if new or fixed:
        print(time.strftime("%F %T"), "down:", new, "back up:", fixed, flush=True)
    with open(STATE + ".tmp", "w") as f:
        json.dump({"down": now, "misses": misses}, f)
    os.replace(STATE + ".tmp", STATE)


if __name__ == "__main__":
    sys.exit(main())
