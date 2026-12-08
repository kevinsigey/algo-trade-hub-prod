"""News spec Phase 2: the GKG row filter, the direction score, and the minute-5 freeze
reading only news seen by then."""
from datetime import UTC, datetime, timedelta

from tests.test_fifteen_tracking import CLOSE, OPEN, TARGET, CaptureSupa, _patch_reads, tape
from tradehub import fifteen_tracking as tracking
from tradehub import news_ingest as ni
from tradehub import oil_fifteen_rule as rule


def gkg(title: str, themes: str = "", url: str = "https://x.com/a") -> str:
    f = [""] * 27
    f[1], f[3], f[4], f[7], f[15] = "20261208170000", "x.com", url, themes, "-2.5,1,3.5,4.5"
    f[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>"
    return "\t".join(f)


def test_parse_line_keeps_energy_and_scores_it():
    r = ni.parse_line(gkg("Oil jumps as Houthi attack disrupts Red Sea tankers"), "2026-12-08T17:03:00+00:00")
    assert r["strict"] and r["tone"] == -2.5 and r["direction"] == 1
    assert "conflict" in r["topics"] and "recap" in r["topics"]
    assert ni.parse_line(gkg("OPEC+ agrees to boost output as glut fears grow"), "s")["direction"] == -1
    assert ni.parse_line(gkg("Best olive oil recipe for winter"), "s") is None
    assert ni.parse_line(gkg("Markets close mixed"), "s") is None
    themed = ni.parse_line(gkg("Markets close mixed", themes="ECON_OILPRICE;"), "s")
    assert themed and not themed["strict"] and themed["topics"] == [] and themed["direction"] is None


def test_offset5_freezes_only_news_seen_by_minute_5(monkeypatch):
    _patch_reads(monkeypatch, targets={"oil_wti_15m": [{"target": TARGET, "cutoff_at": CLOSE.isoformat()}]},
                 forecasts={"oil_wti_15m": []}, settlements={TARGET: 1})
    monkeypatch.setattr(tracking, "fetch_ticks", lambda supa, series, close_times: [])
    monkeypatch.setattr(tracking, "fetch_tracked_offsets", lambda supa, targets: {})
    freeze = OPEN + timedelta(minutes=5)
    feats = [{"bucket": (OPEN - timedelta(minutes=15)).isoformat(), "seen_max": (OPEN + timedelta(minutes=2)).isoformat(),
              "n": 7, "conflict": 3},
             {"bucket": OPEN.isoformat(), "seen_max": (freeze + timedelta(seconds=30)).isoformat(),
              "n": 99, "conflict": 50}]  # landed after the freeze: must not be read
    monkeypatch.setattr(tracking, "_news_features", lambda supa, since: feats)
    supa = CaptureSupa()
    tracking.record_offsets(supa, datetime(2026, 11, 14, tzinfo=UTC), candles_fn=lambda c, s, e: tape())
    rows = {k[2]: v for k, v in supa.tables[rule.OFFSETS_TABLE].items()}
    assert rows[5]["news"] == {"bucket": feats[0]["bucket"], "n": 7, "conflict": 3}
    assert all(rows[k]["news"] is None for k in rows if k != 5)
