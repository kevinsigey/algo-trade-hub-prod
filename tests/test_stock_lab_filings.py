"""Plan task 9: grade the forward-file classifications (improved / deteriorated) against SPY and QQQ."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from tradehub.stock_lab.filings import FILING_MIN_EDGE, grade_classifications

IDX = pd.bdate_range("2026-06-01", periods=90)


def _closes(**paths):
    cols = {"SPY": np.full(90, 100.0), "QQQ": np.full(90, 100.0)}
    cols.update(paths)
    return pd.DataFrame(cols, index=IDX)


def _ramp(total_pct: float, start: int = 1, days: int = 20):
    # Flat, then a straight climb of total_pct over `days` trading days from `start`, then flat.
    p = np.full(90, 100.0)
    p[start:start + days + 1] = np.linspace(100, 100 * (1 + total_pct / 100), days + 1)
    p[start + days + 1:] = p[start + days]
    return p


def test_grade_needs_20_days():
    closes = _closes(AAA=np.full(90, 50.0))
    rows = [{"ticker": "AAA", "classification": "improved", "as_of": str(IDX[80].date())}]
    out = grade_classifications(rows, closes, IDX[-1].date())
    assert out["n_graded"] == 0 and out["spread_20"] is None


def test_spread_sign():
    # Entry is the first close after the print: as_of IDX[0] -> entry IDX[1], +20 -> IDX[21].
    closes = _closes(UP=_ramp(3), DN=_ramp(-1), MID=_ramp(9))
    rows = [{"ticker": "UP", "classification": "improved", "as_of": str(IDX[0].date())},
            {"ticker": "DN", "classification": "deteriorated", "as_of": str(IDX[0].date())},
            {"ticker": "MID", "classification": "intact", "as_of": str(IDX[0].date())}]  # intact is not graded
    out = grade_classifications(rows, closes, IDX[-1].date())
    assert out["n_graded"] == 2
    assert out["spread_20"] == pytest.approx(4.0, abs=1e-9)
    assert out["vs_qqq_20"] == pytest.approx(4.0, abs=1e-9)
    assert out["spread_60"] == pytest.approx(4.0, abs=1e-9)


def test_band_drop_when_hi_below_bar():
    # 12 print days, improved names lag SPY by ~1% at +20: the whole band sits under the +0.5% bar.
    paths, rows = {}, []
    for i in range(12):
        t = f"T{i}"
        paths[t] = _ramp(-1 + (0.05 if i % 2 else -0.05), start=i + 1)
        rows.append({"ticker": t, "classification": "improved", "as_of": str(IDX[i].date())})
    out = grade_classifications(rows, _closes(**paths), IDX[-1].date())
    assert out["band"] is not None
    lo, hi = out["band"]
    assert hi < FILING_MIN_EDGE and out["verdict"] == "drop"


def test_too_few_print_days_gives_no_band():
    closes = _closes(UP=_ramp(3))
    rows = [{"ticker": "UP", "classification": "improved", "as_of": str(IDX[0].date())}]
    out = grade_classifications(rows, closes, IDX[-1].date())
    assert out["band"] is None and out["verdict"] == "too early"


def test_board_puts_document_reads_under_filings():
    from datetime import UTC, datetime

    from tradehub.stock_lab.board import build_board
    trials = [{"id": "valuation-debates", "name": "Valuation debates", "status": "recording"},
              {"id": "band-crossing", "name": "Band crossing", "status": "recording"},
              {"id": "weekend-fade", "name": "Weekend fade", "status": "recording"}]
    filing = {"n_graded": 7, "needed": 40, "spread_20": 1.2, "spread_60": None, "vs_qqq_20": 0.8,
              "band": None, "verdict": "too early", "pass_bar": 0.5, "unit": "%"}
    out = build_board([], {}, {}, {}, {}, trials, datetime(2026, 12, 9, tzinfo=UTC), filing=filing)
    assert [f["id"] for f in out["filings"]] == ["classifications", "band-crossing", "valuation-debates"]
    assert [t["id"] for t in out["trials"]] == ["weekend-fade"]
    assert out["counts"]["filing_n"] == 7 and out["counts"]["filing_needed"] == 40
    assert out["counts"]["trials_recording"] == 1


def test_a_corrected_or_retried_call_counts_once():
    # Append-only store: a retry, then a same-day correction. Only the latest row for (ticker, day) counts.
    closes = _closes(UP=_ramp(3))
    day = str(IDX[0].date())
    rows = [{"ticker": "UP", "classification": "improved", "as_of": day, "recorded_at": "2026-06-01T10:00:00Z"},
            {"ticker": "UP", "classification": "improved", "as_of": day, "recorded_at": "2026-06-01T10:00:05Z"},
            {"ticker": "UP", "classification": "deteriorated", "as_of": day, "recorded_at": "2026-06-01T12:00:00Z"}]
    out = grade_classifications(rows, closes, IDX[-1].date())
    assert out["n_graded"] == 1 and out["spread_20"] == pytest.approx(-3.0, abs=1e-9)
