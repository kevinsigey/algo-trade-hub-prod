import json
from pathlib import Path

from tradehub.stock_lab.kinds import kind_of

FIXTURE = Path(__file__).parent / "fixtures" / "stock_lab_specs.json"


def test_live_ideas_kinds():
    specs = json.loads(FIXTURE.read_text())
    got = {int(k): kind_of(v) for k, v in specs.items()}
    assert got[16] == "option" and got[42] == "timed"
    assert all(got[i] == "hold" for i in (17, 33, 38, 39, 45, 47, 51, 54, 57, 58))


def test_missing_fields_is_hold():
    assert kind_of({}) == "hold"
