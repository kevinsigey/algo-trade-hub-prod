"""side50-offhours-v1 and side50-news-weather-v1
(docs/superpowers/specs/2026-12-08-side50-news-offhours-prereg.md)."""

from datetime import UTC, datetime

from tradehub import fifteen_candidates as fc

PREREG = fc.SIDE50_PREREG_AT


def _fc(target, frozen_at, p, ask, bid):
    return {"target": target, "frozen_at": frozen_at, "probability": p,
            "payload": {"yes_ask": ask, "yes_bid": bid, "price": 70.0}}


def _news(n, t="2026-12-09T14:00:00+00:00", seen="2026-12-09T14:10:00+00:00"):
    return [{"t": t, "seen_at": seen}] * n


def test_offhours_keeps_only_side50_buys_outside_weekday_day():
    rows = [_fc("night", "2026-12-09T03:05:00+00:00", 0.70, 0.50, 0.48),   # Tue 22:00 ET
            _fc("day", "2026-12-09T15:05:00+00:00", 0.70, 0.50, 0.48),     # Wed 10:00 ET
            _fc("sat", "2026-12-12T15:05:00+00:00", 0.70, 0.50, 0.48),     # Saturday
            _fc("weak", "2026-12-09T04:05:00+00:00", 0.58, 0.47, 0.45)]    # gross pick, net < 10 pts
    ds = {d["target"]: d for d in fc.raw_decisions(fc.OFF_HOURS, rows, {}, fc.WTI, PREREG)}
    assert {t: d["reason"] for t, d in ds.items()} == {
        "night": None, "day": "on_hours", "sat": None, "weak": "not_side50"}


def test_weather_needs_five_headlines_seen_by_the_freeze():
    row = [_fc("w", "2026-12-09T15:05:00+00:00", 0.70, 0.50, 0.48)]       # opens 15:00 UTC
    run = lambda news: fc.raw_decisions(fc.NEWS_WEATHER, row, {}, fc.BRENT, PREREG, news=news)[0]["reason"]
    assert run(_news(5)) is None
    assert run(_news(4)) == "weather_light"
    assert run(_news(5, seen="2026-12-09T15:06:00+00:00")) == "weather_light"   # stored after the freeze
    assert run(_news(5, t="2026-12-09T14:50:00+00:00")) == "weather_light"      # inside the last 15 min
    assert run(None) == "no_news"


def test_registered_and_off_the_demo_lane():
    assert [s.version for s in fc.RAW_SHADOWS][2:] == ["side50-offhours-v1", "side50-news-weather-v1",
                                                        "side50-calm-only-v1", "side50-loud-only-v1"]
    assert PREREG == datetime(2026, 12, 9, tzinfo=UTC)
    for s in (fc.OFF_HOURS, fc.NEWS_WEATHER, fc.NEWS_CALM, fc.NEWS_LOUD):
        assert s.version not in fc.CANDIDATES


def test_calm_and_loud_split_on_prior_hour_counts_seen_by_the_freeze():
    row = [_fc("w", "2026-12-09T15:05:00+00:00", 0.70, 0.50, 0.48)]       # opens 15:00 UTC

    def news(n, conflict=0, seen="2026-12-09T14:10:00+00:00"):
        return ([{"t": "2026-12-09T14:00:00+00:00", "seen_at": seen, "topics": ["conflict"]}] * conflict
                + [{"t": "2026-12-09T14:00:00+00:00", "seen_at": seen, "topics": []}] * (n - conflict))

    def both(ns):
        return tuple(fc.raw_decisions(s, row, {}, fc.WTI, PREREG, news=ns)[0]["reason"]
                     for s in (fc.NEWS_CALM, fc.NEWS_LOUD))
    assert both(news(44, 14)) == (None, "calm")
    assert both(news(45)) == ("loud", None)
    assert both(news(20, 15)) == ("loud", None)
    assert both(news(45, seen="2026-12-09T15:06:00+00:00")) == (None, "calm")   # stored after the freeze
    assert both(None) == ("no_news", "no_news")
