"""Energy news from GDELT GKG 2.1 15-minute files into `news_energy_articles` (news spec Phase 2,
Kevin's go 2026-12-08; study and spec in Projects.nosync/news-study).

Every pass reads lastupdate.txt, then streams each of the last few GKG files not yet done,
keeps the energy rows with the study's filters, and upserts them on url. Each row carries the
study's keyword topics and oil-direction score (headline-level, only for headlines that are about
energy themselves), plus `seen_at`, the moment we stored it: the minute-5 freeze reads only rows
seen by then, so every later test is causal. Rows older than 60 days are deleted.

A record only: nothing here places an order or changes a forecast.
"""

from __future__ import annotations

import io
import json
import re
import urllib.request
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

TABLE = "news_energy_articles"
VIEW = "news_features_15m"
RETENTION = timedelta(days=60)
BACKFILL_FILES = 8  # 2 hours: a missed or late pass catches up
LASTUPDATE = "https://data.gdeltproject.org/gdeltv2/lastupdate.txt"
GKG_URL = "https://data.gdeltproject.org/gdeltv2/{}.gkg.csv.zip"

THEMES = re.compile(r"ECON_OILPRICE|ENV_OIL|ENV_NATURALGAS|ECON_GASOLINEPRICE|FUEL_PRICES|ENV_FOSSILFUELS|"
                    r"ECON_ENERGY_PRICES|ENV_COAL|TAX_FNCACT_OPEC|ECON_OPEC")
BROAD_THEMES = re.compile(r"ECON_OILPRICE|ENV_OIL|ENV_NATURALGAS")
ENERGY_RE = re.compile(r"\b(oil|crude|opec|brent|wti|barrels?|petroleum|refiner\w*|refinery|gasoline|diesel|hormuz|"
                       r"natural gas|natgas|lng|henry hub|pipelines?|tankers?|shale|drilling|rig count)\b", re.IGNORECASE)
NOT_ENERGY = re.compile(r"olive oil|palm oil|cooking oil|vegetable oil|essential oil|fish oil|oil paint|coconut oil|"
                        r"cbd oil|hair|skin|recipe|gas leak|gas station robbery|tear gas|nerve gas", re.IGNORECASE)
TOPICS = {
    "opec": r"opec|output|production|quota|saudi|supply|unwind|shale|drilling|rig count",
    "conflict": r"iran|israel|russia|ukrain|hormuz|houthi|red sea|attack|strike|sanction|war\b|missile|drone|"
                r"venezuela|tanker|seiz|military|gaza|lebanon",
    "inventories": r"inventor|stockpile|\beia\b|\bapi\b|stocks? (draw|build|fell|rose)|storage|cushing|spr\b|"
                   r"strategic reserve",
    "demand": r"demand|china|econom|recession|\bfed\b|rate cut|tariff|gdp|jobs|inflation|dollar|trade war|stimulus",
    "weather": r"weather|cold|winter|heat|hurricane|storm|freez|\blng\b|natural gas|natgas|henry hub|power",
    "recap": r"(oil|crude|brent|wti|prices?|futures|gas) (rise|rises|fall|falls|climb|climbs|drop|drops|slip|slips|"
             r"jump|jumps|gain|gains|edge|edges|settle|settles|extend|extends|rebound|rebounds|steady|hold)",
}
TOPIC_RES = {k: re.compile(v, re.IGNORECASE) for k, v in TOPICS.items()}
BULL = ("cut", "cuts", "curb", "disrupt", "outage", "attack", "sanction", "draw", "shortage", "tight", "escalat",
        "halt", "seiz", "blockade", "explosion", "refinery fire", "freez", "cold", "stimulus", "embargo", "shut",
        "strike", "threat", "tension", "deficit", "lower output", "reduce output", "hurricane", "conflict", "war")
BEAR = ("glut", "surplus", "build", "boost output", "raise output", "increase output", "hike output", "ceasefire",
        "truce", "peace", "nuclear deal", "slowdown", "recession", "weak", "oversupply", "eases", "easing", "resume",
        "reopen", "record output", "record production", "unwind", "tariff", "demand concern", "demand worries",
        "mild", "warm")
_TITLE = re.compile(r"<PAGE_TITLE>([^<]*)")


def direction(title: str) -> int:
    s = title.lower()
    d = sum(k in s for k in BULL) - sum(k in s for k in BEAR)
    return (d > 0) - (d < 0)


def parse_line(line: str, seen_at: str) -> dict | None:
    """One GKG row -> an article row, or None when it is not energy news (the study's filters)."""
    f = line.split("\t")
    if len(f) < 27:
        return None
    m = _TITLE.search(f[26])
    title = (m.group(1).strip() if m else "").replace("&amp;", "&").replace("&#39;", "'").replace("&quot;", '"')
    strict = bool(ENERGY_RE.search(title)) and not NOT_ENERGY.search(title)
    if not (strict or BROAD_THEMES.search(f[7])):
        return None
    if not f[4].startswith("http"):
        return None
    try:
        tone = float(f[15].split(",")[0])
    except ValueError:
        tone = None
    t = datetime.strptime(f[1], "%Y%m%d%H%M%S").replace(tzinfo=UTC).isoformat()
    return {"t": t, "seen_at": seen_at, "source": f[3][:200], "url": f[4][:2000], "title": title[:500],
            "tone": tone, "strict": strict,
            "topics": [k for k, rx in TOPIC_RES.items() if rx.search(title)] if strict else [],
            "direction": direction(title) if strict else None}


MAX_ZIP = 50 << 20      # GKG zips run ~6 MB
MAX_UNZIPPED = 400 << 20  # and unzip to ~20 MB: anything far past that is refused, not inflated


def _get(url: str) -> bytes:
    raw = urllib.request.urlopen(url, timeout=90).read(MAX_ZIP + 1)
    if len(raw) > MAX_ZIP:
        raise ValueError("download over size cap")
    return raw


def latest_stamp(get=_get) -> datetime:
    line = next(x for x in get(LASTUPDATE).decode().splitlines() if x.endswith(".gkg.csv.zip"))
    return datetime.strptime(line.rsplit("/", 1)[1][:14], "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def file_rows(stamp: datetime, seen_at: str, get=_get) -> list[dict]:
    raw = get(GKG_URL.format(stamp.strftime("%Y%m%d%H%M%S")))
    z = zipfile.ZipFile(io.BytesIO(raw))
    member = z.infolist()[0]
    if member.file_size > MAX_UNZIPPED:
        raise ValueError("unzipped size over cap")
    with z.open(member) as fh:
        rows = {}
        for line in io.TextIOWrapper(fh, encoding="utf-8", errors="replace"):
            r = parse_line(line.rstrip("\n"), seen_at)
            if r:
                rows[r["url"]] = r  # one url per file: the upsert can't touch a row twice
    return list(rows.values())


def run_pass(supa, now: datetime, state_path: Path, get=_get) -> dict:
    done = set(json.loads(state_path.read_text())) if state_path.exists() else set()
    newest = latest_stamp(get)
    out = {"newest": newest.isoformat(), "files": 0, "rows": 0, "failed": []}
    for i in range(BACKFILL_FILES - 1, -1, -1):
        stamp = newest - timedelta(minutes=15 * i)
        key = stamp.strftime("%Y%m%d%H%M%S")
        if key in done:
            continue
        try:
            rows = file_rows(stamp, datetime.now(UTC).isoformat(), get)
        except Exception as exc:  # noqa: BLE001 -- GDELT skips the odd file; retried next pass
            out["failed"].append(f"{key}: {str(exc)[:80]}")
            continue
        for j in range(0, len(rows), 500):
            # ignore_duplicates: a url keeps its first seen_at, so a re-run never moves it later
            supa.table(TABLE).upsert(rows[j:j + 500], on_conflict="url", ignore_duplicates=True).execute()
        done.add(key)
        out["files"] += 1
        out["rows"] += len(rows)
    cutoff = now - RETENTION
    supa.table(TABLE).delete().lt("t", cutoff.isoformat()).execute()
    keep = (newest - timedelta(minutes=15 * BACKFILL_FILES)).strftime("%Y%m%d%H%M%S")
    state_path.write_text(json.dumps(sorted(k for k in done if k >= keep)))
    return out


def features_at(features: list[dict], moment: datetime) -> dict | None:
    """The newest 15-minute bucket fully seen by `moment` (from the news_features_15m view):
    the news the minute-5 freeze knew."""
    best = None
    for f in features:
        seen = f.get("seen_max")
        if seen is None:
            continue
        seen = seen if isinstance(seen, datetime) else datetime.fromisoformat(str(seen))
        if seen <= moment and (best is None or str(f["bucket"]) > str(best["bucket"])):
            best = f
    return {k: v for k, v in best.items() if k != "seen_max"} if best else None
