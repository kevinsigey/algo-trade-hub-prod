from datetime import date

from tradehub.scripts.kalshi_daily_summary import build_summary


def row(series, side, pnl, settled, frozen, n=1, status="settled", lane="live-schedule-v1"):
    return {"series": series, "side": side, "pnl": pnl, "contracts_filled": n, "status": status,
            "lane": lane, "settled_at": settled, "window_close": settled, "frozen_at": frozen,
            "created_at": frozen}


def test_daily_summary_groups_by_model_and_keeps_running_totals():
    rows = [
        row("KXWTI15M", "yes", 0.55, "2026-12-28T06:15:00+00:00", "2026-12-28T06:05:00+00:00"),  # 01:05 ET trend
        row("KXBRENT15M", "no", -0.40, "2026-12-28T18:15:00+00:00", "2026-12-28T18:05:00+00:00"),  # 13:05 ET side50
        row("KXGOLD15M", "no", -0.30, "2026-12-28T15:15:00+00:00", "2026-12-28T15:05:00+00:00", n=2),
        row("KXWTI15M", "yes", 0.40, "2026-12-24T06:15:00+00:00", "2026-12-24T06:05:00+00:00"),   # in 7 days
        row("KXWTI15M", "no", 0.30, "2026-12-10T15:15:00+00:00", "2026-12-10T15:05:00+00:00",
            lane="live-trend-v1"),                                                                # old lane
        row("KXWTI15M", "yes", 9.0, "2026-12-29T06:15:00+00:00", "2026-12-29T06:05:00+00:00"),   # after: ignored
        row("KXGOLD15M", "no", None, "2026-12-28T15:15:00+00:00", "2026-12-28T15:05:00+00:00",
            status="skipped_cap"),
    ]
    text = build_summary(rows, date(2026, 12, 28))
    day, week, alltime = text.split("\n\n")
    assert "WTI trend YES: 1/1 won, +0.55 (+55.0c/contract)" in day
    assert "Brent side50 NO: 0/1 won, -0.40" in day
    assert "Gold NO: 0/1 won, -0.30 (-15.0c/contract)" in day
    assert "Day total: 1/3 won, -0.15" in day
    assert "Not sent: cap 1" in day
    assert "WTI trend YES: 2/2 won, +0.95" in week and "trend NO" not in week
    assert "WTI trend NO: 1/1 won, +0.30" in alltime and "Total: 3/5 won, +0.55" in alltime


def test_daily_summary_with_no_trades_says_so():
    assert "No settled trades." in build_summary([], date(2026, 12, 28))
