from tradehub.fifteen_autopick import pick

LIVE = {"version": "live", "net_cents": 4.0, "edge": {"band_lo": -5.0}, "trades": 200,
        "daily": [[f"d{i:02d}", 10, 40.0] for i in range(10)]}
LATE = {"version": "late", "label": "Late", "net_cents": 12.0, "edge": {"band_lo": 5.0},
        "trades": 200, "daily": [[f"d{i:02d}", 20, 240.0] for i in range(10)]}


def test_switches_only_after_80_trades_and_a_5c_lead_then_suggests():
    r = pick({"models": [LIVE, LATE]})
    # late reaches 80 trades after day 4, so days 0-3 stay on the live rule
    assert (r["current"], r["switches"]) == ("late", 1)
    assert r["picker_trades"] == 4 * 10 + 6 * 20
    assert r["picker_cents"] == round((4 * 40 + 6 * 240) / 160, 2)
    assert r["main_cents"] == 4.0
    assert r["suggest"]["version"] == "late"


def test_no_suggestion_for_killed_or_band_not_above_live():
    assert pick({"models": [LIVE, LATE]}, killed={"late"})["suggest"] is None
    weak = {**LATE, "edge": {"band_lo": 3.9}}
    assert pick({"models": [LIVE, weak]})["suggest"] is None


def test_small_lead_never_switches():
    close = {**LATE, "daily": [[f"d{i:02d}", 20, 160.0] for i in range(10)]}  # 8c vs 4c
    assert pick({"models": [LIVE, close]})["switches"] == 0
