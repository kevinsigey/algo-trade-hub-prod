"""Share-class tickers reach Yahoo in its own spelling and come back in ours."""
import sys
import types

import pandas as pd

from tradehub.screening import sources


def test_share_classes_are_asked_for_with_a_dash_and_returned_with_a_dot(tmp_path, monkeypatch):
    asked = []

    def download(tickers, **_kw):
        asked.extend(tickers)
        cols = pd.MultiIndex.from_product([["Close"], tickers])
        return pd.DataFrame([[1.0, 2.0]], index=pd.to_datetime(["2026-12-18"]), columns=cols)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    closes = sources.DataStore(cache_dir=tmp_path).prices(["BF.B", "CEG"])
    assert asked == ["BF-B", "CEG"] and list(closes.columns) == ["BF.B", "CEG"]
