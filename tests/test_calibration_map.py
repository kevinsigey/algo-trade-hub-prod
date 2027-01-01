import json

from fastapi.testclient import TestClient


def test_calibration_map_serves_file_and_503s_when_missing(tmp_path, monkeypatch):
    from tradehub.api import main

    f = tmp_path / "cal.json"
    f.write_text(json.dumps({"generated_at": "2027-01-01T00:00:00Z", "cells": [{"family": "silver_15m", "bucket": 1}]}))
    monkeypatch.setenv("TRADEHUB_CALIBRATION_MAP", str(f))
    client = TestClient(main.app)
    r = client.get("/api/calibration-map")
    assert r.status_code == 200 and r.json()["cells"][0]["family"] == "silver_15m"

    monkeypatch.setenv("TRADEHUB_CALIBRATION_MAP", str(tmp_path / "absent.json"))
    assert client.get("/api/calibration-map").status_code == 503
