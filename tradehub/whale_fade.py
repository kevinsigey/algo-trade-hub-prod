"""Real-time NFL whale-fade PAPER record (kevinsigey/predictor-hub#204; Kevin's go 2026-12-07).

No orders and no credentials: every request is an unauthenticated GET on Kalshi's
public API. The signal is #204's preregistered one, unchanged:

  * Trigger: the FIRST taker YES buy of >= $1,000 notional at a YES price <= $0.30,
    in [anchor - 48h, anchor - 10 min], one per market ticker.
  * Fade: NO on the same market, 10 minutes after the trigger.
  * Series: KXNFLGAME, KXNFLSPREAD, KXNFLTOTAL.

The "large print" is one anonymous trade on the public tape; the tape carries no
trader identity and nothing here tries to recover one.

What this adds over the 2-hourly predictor-hub tracker, which prices the fade at
the next TAPE trade: at trigger + 10 min it reads the live ORDER BOOK and records
the NO ask we would really have paid (and the depth there), next to the tape
price. The gap between the two is what sank the oil pilot (stale recorded price),
so the go-live gate is judged at the book price.

Each pass (one a minute, scripts/whale_fade_run.py):
  1. List the open markets of the three series (3 requests). A market's tape is
     read only when its traded volume grew by at least MIN_CONTRACTS since the
     last pass (a $1,000 buy at <= $0.30 is >= 3,334 contracts), or on first
     sight with that much volume already traded (whole window read, so a trigger
     before we started watching is still found and the "first" rule holds).
  2. Triggered rows whose fade time has come get one book read.
  3. Rows past their game get settled from the market result.

The anchor is `expected_expiration_time`, else `occurrence_datetime` (an open
market's `close_time` is a placeholder ~2 days after the game, never used). This is
#204's preregistered anchor, kept so the record matches the replayed tracker (262/262).
On NFL markets it is the expected END of the game (~3h after kickoff), so the trigger
window includes in-game prints and a fade can be read mid-game.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Any

SERIES = ("KXNFLGAME", "KXNFLSPREAD", "KXNFLTOTAL")
VERSION = "whale-fade-rt-v1"
TABLE = "whale_fade_paper"

MIN_NOTIONAL = 1000.0
MAX_YES_PRICE = 0.30
MIN_CONTRACTS = MIN_NOTIONAL / MAX_YES_PRICE      # 3,333.3: the smallest print that can trigger
WINDOW_BEFORE = timedelta(hours=48)
WINDOW_END_BEFORE = timedelta(minutes=10)
FADE_DELAY = timedelta(minutes=10)
LATE_READ = timedelta(minutes=3)                  # a book read later than this past fade time is flagged
POSITION_CAP_USD = 100.0
SETTLE_AFTER = timedelta(hours=4)                 # after the anchor before asking for the result
GIVE_UP_AFTER = timedelta(days=4)                 # unsettled this long after the anchor: stop asking
OVERLAP = timedelta(minutes=2)                    # tape re-read overlap between passes
REF_SPAN = timedelta(hours=1)                     # tape reference: first trade within this after fade time
PAGE_LIMIT = 1000
MAX_TAPE_PAGES = 20
BUDGET_SECONDS = 50.0                             # the timer fires every minute


def _f(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def anchor_of(market: dict) -> datetime | None:
    return parse_ts(market.get("expected_expiration_time")) or parse_ts(market.get("occurrence_datetime"))


def taker_fee(contracts: float, price: float) -> float:
    """Kalshi taker fee: ceil-to-cent of 0.07 * C * P * (1 - P), in exact decimals."""
    c, p = Decimal(str(contracts)), Decimal(str(price))
    raw = Decimal("0.07") * c * p * (1 - p)
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_CEILING))


def parse_tape(trades: list[dict]) -> list[dict]:
    out = []
    for t in trades:
        ts, yes, count = parse_ts(t.get("created_time")), _f(t.get("yes_price_dollars")), _f(t.get("count_fp"))
        if ts is None or yes is None or count is None:
            continue
        no = _f(t.get("no_price_dollars"))
        out.append({"ts": ts, "id": t.get("trade_id"), "side": t.get("taker_side"), "yes": yes,
                    "no": no if no is not None else round(1 - yes, 4), "count": count})
    return sorted(out, key=lambda r: r["ts"])


def detect_trigger(tape: list[dict], anchor: datetime) -> dict | None:
    """The first taker YES buy of >= $1,000 at YES <= $0.30 inside the window."""
    lo, hi = anchor - WINDOW_BEFORE, anchor - WINDOW_END_BEFORE
    for r in tape:
        if (lo <= r["ts"] <= hi and r["side"] == "yes" and r["yes"] <= MAX_YES_PRICE
                and r["yes"] * r["count"] >= MIN_NOTIONAL):
            return r
    return None


def no_ask_of(book: dict) -> tuple[float, float] | None:
    """(NO ask, contracts there) from a public order book: a NO buyer crosses the
    best YES bid, so the NO ask is 1 - that bid. None when nobody bids YES."""
    levels = (book.get("orderbook_fp") or book.get("orderbook") or {}).get("yes_dollars") or []
    best = max(((_f(p), _f(s)) for p, s in levels), default=None, key=lambda ps: ps[0] or 0)
    if not best or best[0] is None or best[1] is None or not 0 < best[0] < 1 or best[1] <= 0:
        return None
    return round(1 - best[0], 4), best[1]


def fill_at(no_ask: float, depth: float) -> dict:
    """One contract, and the $100-capped position limited to the depth at the ask."""
    cap = min(math.floor(POSITION_CAP_USD / no_ask), math.floor(depth))
    return {"cost_one": round(no_ask + taker_fee(1, no_ask), 4) if depth >= 1 else None,
            "cap_contracts": cap,
            "cap_cost": round(cap * no_ask + taker_fee(cap, no_ask), 2) if cap > 0 else None}


def pnl(result: str, price: float, contracts: float) -> float:
    """Dollar P&L of `contracts` NO bought at `price` (taker fee included)."""
    payout = contracts if result == "no" else 0.0
    return round(payout - contracts * price - taker_fee(contracts, price), 4)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


class Store:
    """The whale_fade_paper table through a Supabase client (fakeable in tests)."""

    def __init__(self, supa):
        self.supa = supa

    def open_rows(self) -> list[dict]:
        res = (self.supa.table(TABLE).select("*").eq("version", VERSION)
               .in_("status", ["triggered", "observed", "no_book"]).execute())
        return res.data or []

    def tickers(self) -> set[str]:
        res = self.supa.table(TABLE).select("ticker").eq("version", VERSION).execute()
        return {r["ticker"] for r in res.data or []}

    def insert(self, row: dict) -> None:
        # (ticker, version) is unique: a second insert for a ticker is ignored, never a second trigger.
        self.supa.table(TABLE).upsert(row, on_conflict="ticker,version", ignore_duplicates=True).execute()

    def update(self, row_id: int, patch: dict) -> None:
        self.supa.table(TABLE).update(patch).eq("id", row_id).execute()


def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def _paged(get, url: str, params: dict, key: str, max_pages: int) -> tuple[list[dict], bool]:
    out, cursor = [], None
    for _ in range(max_pages):
        data = get(url, {**params, **({"cursor": cursor} if cursor else {})})
        out += data.get(key) or []
        cursor = data.get("cursor")
        if not cursor:
            return out, True
    return out, False


def run_pass(now: datetime, get: Callable[..., Any], store: Store, state: dict, *, base: str,
             clock: Callable[[], float] = time.monotonic, budget: float = BUDGET_SECONDS) -> dict:
    """One pass; mutates `state` (volumes and last pass time). Returns a summary."""
    deadline = clock() + budget
    summary = {"listed": 0, "tape_reads": 0, "triggers": 0, "book_reads": 0, "settled": 0,
               "truncated": False, "errors": []}
    known = store.tickers()
    vols: dict[str, float] = state.setdefault("vols", {})
    # Per market: when its tape was last read successfully. A failed or skipped read leaves it,
    # so the retry looks back to the last good read, never just to the last pass.
    read_at: dict[str, str] = state.setdefault("read_at", {})

    for series in SERIES:
        try:
            markets, complete = _paged(get, f"{base}/markets",
                                       {"series_ticker": series, "status": "open", "limit": PAGE_LIMIT},
                                       "markets", 10)
        except Exception as exc:  # noqa: BLE001 -- one series down must not stop the others
            summary["errors"].append(f"list {series}: {exc}")
            continue
        summary["truncated"] |= not complete
        summary["listed"] += len(markets)
        for m in markets:
            ticker, vol, anchor = m.get("ticker"), _f(m.get("volume_fp")) or 0.0, anchor_of(m)
            prev = vols.get(ticker)
            if ticker in known or anchor is None or now < anchor - WINDOW_BEFORE:
                vols[ticker] = vol
                continue
            if vol - (prev or 0.0) < MIN_CONTRACTS:
                # No print since the last look could qualify: the tape is covered up to now.
                vols[ticker], read_at[ticker] = vol, _iso(now)
                continue
            # First sight (or lost state): read the whole window so "first" still holds.
            last = parse_ts(read_at.get(ticker))
            since = anchor - WINDOW_BEFORE if prev is None or last is None else max(
                anchor - WINDOW_BEFORE, last - OVERLAP)
            if since > anchor - WINDOW_END_BEFORE:   # the new volume is all after the window closed
                vols[ticker] = vol
                continue
            if clock() >= deadline:
                summary["truncated"] = True   # vol left unrecorded: next pass re-checks this market
                continue
            try:
                trades, complete = _paged(get, f"{base}/markets/trades",
                                          {"ticker": ticker, "min_ts": int(since.timestamp()),
                                           "limit": PAGE_LIMIT}, "trades", MAX_TAPE_PAGES)
            except Exception as exc:  # noqa: BLE001
                summary["errors"].append(f"tape {ticker}: {exc}")
                continue
            summary["tape_reads"] += 1
            vols[ticker], read_at[ticker] = vol, _iso(now)
            trig = detect_trigger(parse_tape(trades), anchor)
            if trig is None:
                continue
            store.insert({
                "ticker": ticker, "version": VERSION, "series": series,
                "event_ticker": m.get("event_ticker"), "anchor": _iso(anchor),
                "trigger_ts": _iso(trig["ts"]), "trigger_trade_id": trig["id"],
                "trigger_yes_price": trig["yes"], "trigger_contracts": trig["count"],
                "trigger_notional": round(trig["yes"] * trig["count"], 2),
                "detected_at": _iso(now), "detect_lag_s": round((now - trig["ts"]).total_seconds(), 1),
                "tape_complete": complete, "status": "triggered"})
            known.add(ticker)
            summary["triggers"] += 1

    for row in store.open_rows():
        if clock() >= deadline:
            summary["truncated"] = True
            break
        try:
            _advance(row, now, get, store, base, summary)
        except Exception as exc:  # noqa: BLE001 -- one row's failure is retried next pass
            summary["errors"].append(f"row {row.get('ticker')}: {exc}")
    state["last_pass"] = _iso(now)
    return summary


def _advance(row: dict, now: datetime, get, store: Store, base: str, summary: dict) -> None:
    ticker, anchor, trig = row["ticker"], parse_ts(row["anchor"]), parse_ts(row["trigger_ts"])
    fade_at = trig + FADE_DELAY
    if row["status"] == "triggered":
        if now < fade_at:
            return
        if now >= anchor:   # the game started before we could read the book
            store.update(row["id"], {"status": "missed", "book_read_at": _iso(now)})
            return
        quote = no_ask_of(get(f"{base}/markets/{ticker}/orderbook", None))
        summary["book_reads"] += 1
        lag = (now - fade_at).total_seconds()
        patch = {"book_read_at": _iso(now), "read_lag_s": round(lag, 1),
                 "read_late": lag > LATE_READ.total_seconds()}
        if quote is None:
            store.update(row["id"], patch | {"status": "no_book"})
            return
        no_ask, depth = quote
        store.update(row["id"], patch | {"status": "observed", "no_ask": no_ask, "ask_depth": depth}
                     | fill_at(no_ask, depth))
        return
    # observed / no_book: wait for the result, then settle.
    if now < anchor + SETTLE_AFTER:
        return
    market = (get(f"{base}/markets/{ticker}", None) or {}).get("market") or {}
    result = market.get("result")
    if result not in ("yes", "no"):
        if now > anchor + GIVE_UP_AFTER:
            store.update(row["id"], {"status": "unsettled", "settled_at": _iso(now)})
        return
    patch: dict[str, Any] = {"outcome": result, "settled_at": _iso(now)}
    tape = parse_tape(_paged(get, f"{base}/markets/trades",
                             {"ticker": ticker, "min_ts": int(fade_at.timestamp()),
                              "max_ts": int((fade_at + REF_SPAN).timestamp()), "limit": PAGE_LIMIT},
                             "trades", MAX_TAPE_PAGES)[0])
    ref = next((t for t in tape if t["ts"] >= fade_at), None)
    if ref is not None:
        patch |= {"tape_no_price": ref["no"], "tape_ts": _iso(ref["ts"]),
                  "pnl_tape_one": pnl(result, ref["no"], 1)}
    if row["status"] == "observed":
        patch["pnl_one"] = pnl(result, float(row["no_ask"]), 1) if row.get("cost_one") is not None else None
        cap = int(row.get("cap_contracts") or 0)
        patch["pnl_cap"] = pnl(result, float(row["no_ask"]), cap) if cap > 0 else None
    store.update(row["id"], patch | {"status": "settled" if row["status"] == "observed" else "settled_no_book"})
    summary["settled"] += 1
