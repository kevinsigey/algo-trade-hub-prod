"""POST /api/kalshi-live/trading: Kevin-only, and it writes the lane's halt."""
from fastapi.testclient import TestClient

from tests.workshop_fake import DB
from tradehub import kalshi_live_lane as lane
from tradehub.api import admin, main
from tradehub.api.dependencies import get_supabase


def test_switch_needs_admin():
    db = DB()
    main.app.dependency_overrides[get_supabase] = lambda: db
    try:
        r = TestClient(main.app).post("/api/kalshi-live/trading", json={"enabled": False})
    finally:
        main.app.dependency_overrides.clear()
    assert r.status_code == 401
    assert not db.db.get(lane.STATE_TABLE)


def test_switch_off_and_on():
    db = DB()
    main.app.dependency_overrides[get_supabase] = lambda: db
    main.app.dependency_overrides[admin.require_admin] = lambda: {"email": "k"}
    try:
        c = TestClient(main.app)
        off = c.post("/api/kalshi-live/trading", json={"enabled": False}).json()
        halt = {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}["halt"]
        on = c.post("/api/kalshi-live/trading", json={"enabled": True}).json()
    finally:
        main.app.dependency_overrides.clear()
    assert off["enabled"] is False and halt["reason"] == "paused_by_kevin"
    assert on["enabled"] is True
    assert {r["key"]: r["value"] for r in db.db[lane.STATE_TABLE]}["halt"]["halted"] is False
