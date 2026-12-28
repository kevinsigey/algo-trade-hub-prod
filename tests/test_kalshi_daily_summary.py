from datetime import date

from tradehub.scripts import kalshi_daily_summary as ds
from tradehub.scripts.kalshi_daily_summary import build_details, build_summary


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
    text = build_details(rows, date(2026, 12, 28))
    day, week, alltime = text.split("\n\n")
    assert "WTI trend YES: 1/1 won, +0.55 (+55.0c/contract)" in day
    assert "Brent side50 NO: 0/1 won, -0.40" in day
    assert "Gold NO: 0/1 won, -0.30 (-15.0c/contract)" in day
    assert "Day total: 1/3 won, -0.15" in day
    assert "Not sent: cap 1" in day
    assert "WTI trend YES: 2/2 won, +0.95" in week and "trend NO" not in week
    assert "WTI trend NO: 1/1 won, +0.30" in alltime and "Total: 3/5 won, +0.55" in alltime


def test_daily_summary_with_no_trades_says_so():
    assert "No settled trades." in build_details([], date(2026, 12, 28))
    assert "Yesterday: no trades" in build_summary([], date(2026, 12, 28))


ROWS = [row("KXWTI15M", "yes", 0.55, "2026-12-28T06:15:00+00:00", "2026-12-28T06:05:00+00:00"),
        row("KXBRENT15M", "no", -0.40, "2026-12-28T18:15:00+00:00", "2026-12-28T18:05:00+00:00"),
        row("KXGOLD15M", "no", -0.30, "2026-12-24T15:15:00+00:00", "2026-12-24T15:05:00+00:00")]


def test_glance_is_five_lines_and_answers_how_we_are_doing():
    lines = build_summary(ROWS, date(2026, 12, 28)).split("\n")
    assert len(lines) == 5 and lines[0].startswith("🟢")
    assert lines[1] == "Yesterday: +0.15 (1 of 2 won)"
    assert lines[2] == "7 days: -0.15 · since Dec 1: -0.15"
    assert lines[3] == "Best: WTI trend YES +0.55 · worst: Brent side50 NO -0.40"


def test_commands_answer_only_known_ones():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc)
    assert ds.answer("/status", lambda: ROWS, now).split("\n")[1].startswith("Today so far: +0.15")
    assert "Since Dec 1:" in ds.answer("/details@Kevocado_Tradehub_Bot", lambda: ROWS, now)
    assert ds.answer("hi", lambda: ROWS, now) is None and ds.answer("", lambda: ROWS, now) is None


def test_poll_replies_to_kevins_chat_only_and_confirms(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    sent, calls = [], []
    monkeypatch.setattr(ds.health_alerts, "send_alert", lambda m: sent.append(m) or True)
    monkeypatch.setattr(ds, "answer", lambda text: f"re:{text}" if text.startswith("/") else None)

    class R:
        def __init__(self, j): self.j = j
        def json(self): return self.j

    def get(url, params, timeout):
        calls.append(params)
        return R({"result": [{"update_id": 7, "message": {"chat": {"id": 42}, "text": "/status"}},
                             {"update_id": 8, "message": {"chat": {"id": 99}, "text": "/details"}},
                             {"update_id": 9, "message": {"chat": {"id": 42}, "text": "hi"}}]})
    assert ds.poll(get) == 3
    assert sent == ["re:/status"] and calls[-1]["offset"] == 10


def test_poll_failure_never_prints_the_token(monkeypatch, capsys):
    import requests
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "SECRET123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")

    def get(url, params, timeout):
        raise requests.ConnectionError(f"failed {url}")
    assert ds.poll(get) == 0
    assert "SECRET123" not in capsys.readouterr().out
