"""Free-model filing reads: its own table, newest first, errors stored once, 429 pauses, backfill marked."""
from types import SimpleNamespace

import requests

from tradehub.stock_lab import free_reads as fr


class _Q:
    def __init__(self, db, table):
        self.db, self.table, self.rows = db, table, list(db.get(table, []))

    def select(self, *_a):
        return self

    def eq(self, col, val):
        self.rows = [r for r in self.rows if r[col] == val]
        return self

    def lt(self, col, val):
        self.rows = [r for r in self.rows if r[col] < val]
        return self

    def in_(self, col, vals):
        self.rows = [r for r in self.rows if r[col] in vals]
        return self

    def order(self, col, desc=False):
        self.rows.sort(key=lambda r: r[col], reverse=desc)
        return self

    def limit(self, n):
        self.rows = self.rows[:n]
        return self

    def insert(self, row):
        self.db.setdefault(self.table, []).append(row)
        self.rows = [row]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class _Supa:
    def __init__(self, db):
        self.db = db

    def table(self, name):
        return _Q(self.db, name)


def _filing(acc, ticker, day, status="extracted"):
    return {"accession": acc, "ticker": ticker, "doc_url": f"u/{acc}", "filed_at": f"{day}T21:05:00+00:00",
            "status": status}


def test_reads_newest_first_into_its_own_table_and_marks_backfill():
    db = {"guidance_filings": [_filing("a1", "old", "2026-11-12"), _filing("a2", "new", "2026-12-11"),
                               _filing("a3", "bad", "2026-12-12", status="failed"),
                               _filing("a4", "gone", "2026-12-01")],
          fr.TABLE: [{"accession": "a4"}]}
    asked = []
    ask = lambda text, key: asked.append(text) or ("improved", "beat and raise", "nvidia/x:free")
    out = fr.run(_Supa(db), fetch=lambda url: f"<p>{url}</p>", ask_fn=ask, key="k", limit=5)
    assert out == {"read": 2, "failed": 0}
    assert asked == ["u/a2", "u/a1"]                                   # newest first; failed and done skipped
    rows = {r["accession"]: r for r in db[fr.TABLE] if "ticker" in r}
    assert rows["a2"]["backfill"] is False and rows["a1"]["backfill"] is True
    assert rows["a2"]["ticker"] == "NEW" and rows["a2"]["classification"] == "improved"
    assert "forward_file_classifications" not in db                      # never the store band_crossing reads


def test_a_bad_read_is_stored_with_its_error_and_a_429_pauses():
    db = {"guidance_filings": [_filing("a1", "x", "2026-12-11"), _filing("a2", "y", "2026-12-12")], fr.TABLE: []}

    def boom(text, key):
        raise ValueError("classification 'maybe' is not one of")
    assert fr.run(_Supa(db), fetch=str, ask_fn=boom, key="k") == {"read": 0, "failed": 2}
    assert all(r["classification"] is None if "classification" in r else "error" in r for r in db[fr.TABLE])

    db = {"guidance_filings": [_filing("a1", "x", "2026-12-11")], fr.TABLE: []}

    def limited(text, key):
        raise requests.HTTPError(response=SimpleNamespace(status_code=429))
    assert fr.run(_Supa(db), fetch=str, ask_fn=limited, key="k") == {"read": 0, "failed": 0, "paused": "rate limited"}
    assert db[fr.TABLE] == []                                            # nothing stored: tried again next run
    assert fr.run(_Supa(db), fetch=str, key="") == {"skipped": "no model key"}


def test_ask_parses_free_model_json_and_refuses_other_values():
    def post(url, headers, json, timeout):
        assert json["models"] == list(fr.MODELS) and all(m.endswith(":free") for m in json["models"])
        content = 'Sure: {"classification": "Deteriorated", "reason": "FY guide cut to $2.10"}'
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"model": "nvidia/m:free", "choices": [{"message": {"content": content}}]})
    assert fr.ask("text", key="k", post=post) == ("deteriorated", "FY guide cut to $2.10", "nvidia/m:free")

    def bad(url, headers, json, timeout):
        return SimpleNamespace(raise_for_status=lambda: None,
                               json=lambda: {"choices": [{"message": {"content": '{"classification": "great"}'}}]})
    try:
        fr.ask("text", key="k", post=bad)
    except ValueError as exc:
        assert "great" in str(exc)
    else:
        raise AssertionError("an unknown value must not be stored")


def test_nightly_grades_the_test_and_the_backfill_apart(monkeypatch):
    from tradehub.scripts import stock_lab_run as run
    rows = [{"ticker": "A", "classification": "improved", "as_of": "2026-12-11", "backfill": False, "created_at": "t"},
            {"ticker": "B", "classification": "deteriorated", "as_of": "2026-11-11", "backfill": True, "created_at": "t"},
            {"ticker": "C", "classification": None, "as_of": "2026-11-11", "backfill": True, "created_at": "t"}]
    monkeypatch.setattr(run, "_read_all", lambda supa, table, cols: rows if table == fr.TABLE else [])
    seen = []
    monkeypatch.setattr(run, "_grade", lambda r, closes, now: seen.append([x["ticker"] for x in r]) or {"n_graded": 0})
    out = run._free_filings(None, None, None)
    assert [g["id"] for g in out] == ["classifications-free", "classifications-free-backfill"]
    assert seen == [["A"], ["B", "C"]]


def test_board_lists_the_free_rows_after_muses():
    from datetime import UTC, datetime

    from tradehub.stock_lab.board import build_board
    free = [{"id": "classifications-free", "name": "Free", "n_graded": 0}]
    out = build_board([], {}, {}, {}, {}, [], datetime(2026, 12, 10, tzinfo=UTC),
                      filing={"n_graded": 3, "needed": 40}, free_filings=free)
    assert [f["id"] for f in out["filings"]] == ["classifications", "classifications-free"]
    assert out["counts"]["filing_n"] == 3                                 # the card's count stays Muse's


def test_the_model_gets_earlier_guidance_and_consensus_from_the_hub():
    db = {"guidance_filings": [_filing("q2", "WMT", "2026-08-20"), _filing("q3", "WMT", "2026-11-19"),
                               _filing("x", "LOW", "2026-11-18")],
          "guidance_records": [
              {"accession": "q2", "period": "FY27", "metric": "eps_adjusted", "unit": "usd_per_share",
               "low": 2.75, "high": 2.85, "consensus": 2.88},
              {"accession": "q3", "period": "FY27", "metric": "eps_adjusted", "unit": "usd_per_share",
               "low": 2.84, "high": 2.89, "consensus": 2.887},
              {"accession": "q3", "period": "FY27", "metric": "revenue", "unit": "usd",
               "low": 7.5e11, "high": 7.6e11, "consensus": None},
              {"accession": "x", "period": "FY26", "metric": "revenue", "unit": "usd", "low": 9e10, "high": 9.2e10,
               "consensus": 9.1e10}],
          fr.TABLE: [{"accession": "q2"}, {"accession": "x"}]}
    seen = []
    fr.run(_Supa(db), fetch=lambda u: "release text", key="k",
           ask_fn=lambda text, key: seen.append(text) or ("improved", "r", "nvidia/m:free"))
    (text,) = seen
    assert text.startswith("RECORDS\n- earlier guide (2026-08-20): FY27 eps_adjusted 2.75 to 2.85\n"
                           "- this release guides FY27 eps_adjusted 2.84 to 2.89; analyst consensus 2.887\n")
    assert text.endswith("RELEASE\nrelease text") and "LOW" not in text and "FY26" not in text
    assert db[fr.TABLE][-1]["model"] == "nvidia/m:free+records"
    assert fr.records(_Supa(db), "AAPL", "none", "2026-12-01") == ""      # nothing on file: the release alone
