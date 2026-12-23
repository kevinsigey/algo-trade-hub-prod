"""Side50 on live prices: retro tick study, stage 1.

Preregistration: docs/superpowers/specs/2026-12-07-side50-live-price-prereg.md.
Read-only, runs on the Mac against ~/tradehub-archive/ticks. Only network use is
GET /markets/{ticker} on Kalshi's public API for settled results (cached).

One time-ordered pass over the `hl` (Hyperliquid bbo) and `kalshi_top` feeds,
holding live state in memory exactly as an event-driven lane would: every event
re-evaluates the side50 rule for the open windows it touches, the first pass of
the rule is the window's decision, and each decision is then priced at the
Kalshi ask Δ seconds later under the lane's own send-time checks.

    python -m tradehub.research.side50_live_price [--ticks DIR] [--out FILE]

Stage 2 (the forward shadow) is scored with --shadow. --lane adds the live
lane's own record for the same windows, exported from the VPS database:

    ssh ubuntu@<vps> "sudo docker exec hubdb-db psql -U postgres -d postgres -At -c \
      \"select row_to_json(o) from kalshi_live_orders o where lane='live-side50-v1'\"" > lane.jsonl
"""

from __future__ import annotations

import argparse
import functools
import gzip
import heapq
import json
import math
import random
import statistics
import sys
import time
import urllib.request
import zlib
from collections import Counter, deque
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

from tradehub import oil_fifteen_rule as rule
from tradehub.engines.fifteen_min import SERIES_COINS, prob_up, realized_sigma_1m

NY = ZoneInfo("America/New_York")
# Every 15-minute series the recorder reads (oil, gas, the metals, crypto), from one source of truth.
COINS = dict(SERIES_COINS)
# Kalshi's crypto pair trades 24/7: there is no CME halt to respect, so rule.in_halt (the
# 4:45-6:30 PM ET oil/gas halt) applies only to the series below.
CRYPTO_SERIES = frozenset({"KXBTC15M", "KXETH15M"})
# Oil-only assumptions checked when the family grew (2026-12-12):
#   hl_mid(), kalshi_events() and LiveShadow.on_top() filter on COINS, so every series above is
#   admitted; close_of() parses the ticker's own stamp (series-agnostic); series_of() splits on "-";
#   every piece of state (mid, minute_mid, boundary_mid, sigma) is keyed by coin, not by oil;
#   rule.in_halt is the CME 5-6 PM ET halt, which empties the metals and gas books too, so it stays
#   for those; CRYPTO_SERIES skips it (crypto never halts).
DELAYS_S = (0.2, 0.5, 1.0, 3.0, 7.0)
PRIMARY_DELAY = 1.0
START = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)
MIN_ELAPSED_S, MIN_LEFT_S = 90.0, 120.0
# Trend-agree (Kevin, 2026-12-10; amendment docs/superpowers/specs/2026-12-10-live-pilot-trend-agree-amendment.md):
# the raw rule (rule.pick, the gross 10-point bar) from the minute-5 freeze on, kept only when the
# side agrees with the last 15 minutes' move (m15 = ln(mid now / mid 15 minutes ago); YES needs
# m15 > 0, NO needs m15 < 0) -- oil-trend-agree-v1, decided live instead of at the journal freeze.
# Runs unchanged on every COINS series; the metals and gas windows are paper-only (live lane
# accepts KXWTI15M / KXBRENT15M only).
TREND_ELAPSED_S = 300.0
KINDS = ("side50", "trend")
SIGMA_MINUTES = 90
MIN_SIDE_PROB = 0.50
MAX_SLIPPAGE = 0.03
GAP_NS = 15_000_000_000
NS = 1_000_000_000
SEED, DRAWS = 20261207, 10_000
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"


@cache
def close_of(ticker: str) -> datetime | None:
    """KXWTI15M-26DEC070500-00 -> 2026-12-07 05:00 ET, as UTC."""
    try:
        stamp = ticker.split("-")[1]
        local = datetime.strptime(stamp, "%y%b%d%H%M").replace(tzinfo=NY)
    except (IndexError, ValueError):
        return None
    return local.astimezone(UTC)


def series_of(ticker: str) -> str:
    return ticker.split("-")[0]


def _lines(path: Path) -> Iterator[dict]:
    """JSON lines of one gzip file; a truncated tail (a file pulled mid-write) just ends."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                try:
                    yield json.loads(line)
                except ValueError:
                    return
    except (EOFError, OSError, zlib.error):
        return


def hl_mid(msg: dict) -> dict | None:
    """{"coin", "mid"} from a Hyperliquid bbo frame for a modelled coin, else None."""
    if msg.get("channel") != "bbo":
        return None
    data = msg.get("data") or {}
    bbo = data.get("bbo") or []
    if data.get("coin") not in COINS.values() or len(bbo) != 2 or not bbo[0] or not bbo[1]:
        return None
    return {"coin": data["coin"], "mid": (float(bbo[0]["px"]) + float(bbo[1]["px"])) / 2}


def hl_events(root: Path, start_ns: int) -> Iterator[tuple[int, int, str, dict]]:
    first_hour = datetime.fromtimestamp(start_ns / NS, UTC).strftime("%Y-%m-%dT%H")
    for path in sorted((root / "hl").glob("*.jsonl.gz")):
        if path.name[:13] < first_hour:
            continue
        for rec in _lines(path):
            if rec.get("recv_ns", 0) < start_ns or (got := hl_mid(rec.get("msg") or {})) is None:
                continue
            yield rec["recv_ns"], 0, "hl", got


def kalshi_events(root: Path, start_ns: int) -> Iterator[tuple[int, int, str, dict]]:
    for path in sorted((root / "kalshi_top").glob("*.jsonl.gz")):
        for rec in _lines(path):
            if rec.get("recv_ns", 0) < start_ns or "tk" not in rec or "bid_sz" not in rec:
                continue
            if series_of(rec["tk"]) not in COINS:
                continue
            yield rec["recv_ns"], 1, "k", rec


def trend_skip(side: str, now: float | None, before: float | None) -> str | None:
    """The trend-agree gate: None keeps the side (it agrees with m15), else why not."""
    from tradehub.fifteen_candidates import trend_skip_reason
    return trend_skip_reason(side, now, before)


BASELINE_SLACK_S = 5   # chase_bp: the baseline frame may be at most this much older than the look-back


class Study:
    """The event-driven state machine. Feed it events in recv_ns order."""

    def __init__(self, delays=DELAYS_S, kind: str = "side50"):
        assert kind in KINDS, kind
        self.kind = kind
        self.delays = delays
        self.k_lag_ms: float | None = None   # set by the recorder from its LagMeter; None in replays
        self.mid: dict[str, float] = {}
        self.minute_mid: dict[str, dict[int, float]] = {c: {} for c in COINS.values()}
        self.book: dict[str, dict] = {}
        self.open_px: dict[str, float] = {}
        self.decided: dict[str, dict] = {}
        self.pending: list[tuple[int, int, str, float]] = []   # (due_ns, seq, ticker, delay)
        self.last_feed: dict[str, int] = {}
        self.gap_open: dict[str, int] = {}                    # ticker -> worst feed silence while pending
        self._seq = 0
        self.no_read = 0
        self._sigma: dict[tuple[str, int], float | None] = {}
        # Per coin: the mid standing at each 15-minute boundary (a window's open), captured
        # by the first event after the boundary when the feed was live across it.
        self.boundary_mid: dict[tuple[str, int], float] = {}
        self._last_hl: dict[str, tuple[int, float]] = {}
        self._recent: dict[str, deque] = {c: deque() for c in COINS.values()}   # (ns, mid), last ~11 s
        self.windows_seen: set[str] = set()
        self.windows_no_open: set[str] = set()
        self._kmid: dict[str, deque] = {}   # ticker -> (ns, yes mid), last ~61 s: the chase tag

    def k_chase60_c(self, ticker: str, side: str, now_ns: int) -> float | None:
        """Our side's Kalshi mid now minus 60 s ago, in cents (the loss study's chase tag)."""
        hist = self._kmid.get(ticker) or ()
        then = [m for ns, m in hist if ns <= now_ns - 60 * NS]
        if not then or not hist:
            return None
        move = (hist[-1][1] - then[-1]) * 100
        return round(move if side == "yes" else -move, 2)

    # -- model ---------------------------------------------------------------
    def sigma(self, coin: str, minute: int) -> float | None:
        # Built only from minutes before `minute`, which are final once `minute` starts.
        key = (coin, minute)
        if key not in self._sigma:
            self._sigma[key] = self._sigma_uncached(coin, minute)
        return self._sigma[key]

    def _sigma_uncached(self, coin: str, minute: int) -> float | None:
        mids = self.minute_mid[coin]
        run, m = [], minute - 1
        while m in mids and len(run) <= SIGMA_MINUTES:
            run.append(mids[m])
            m -= 1
        if len(run) < 31:
            return None
        return realized_sigma_1m(list(reversed(run)))

    def p_live(self, ticker: str, now_ns: int) -> float | None:
        coin = COINS[series_of(ticker)]
        close = close_of(ticker)
        if coin not in self.mid or ticker not in self.open_px or close is None:
            return None
        sig = self.sigma(coin, now_ns // (60 * NS))
        if sig is None:
            return None
        remaining = (close.timestamp() * NS - now_ns) / (60 * NS)
        return prob_up(self.open_px[ticker], self.mid[coin], sig, remaining)

    def chase_bp(self, coin: str, side: str, now_ns: int, secs: int = 1) -> float | None:
        """The perp's move over the last `secs` seconds toward `side`, in basis points. Positive
        means we would be buying after the move. 1 s: the replay's chasing trades, which did
        worse. 10 s: the loss study's edge (Dec 22), the live lane's gate."""
        then = [(ns, m) for ns, m in self._recent[coin] if ns <= now_ns - secs * NS]
        if not then or coin not in self.mid:
            return None
        if then[-1][0] < now_ns - (secs + BASELINE_SLACK_S) * NS:
            return None  # the coin's feed was silent across the look-back: a stale baseline, no move
        move = math.log(self.mid[coin] / then[-1][1]) * 1e4
        return round(move if side == "yes" else -move, 3)

    # -- events --------------------------------------------------------------
    def feed(self, recv_ns: int, kind: str, data: dict) -> None:
        self._settle_due(recv_ns)
        feed = "hl" if kind == "hl" else "k"
        for t in list(self.gap_open):
            since = max(self.last_feed.get(feed, recv_ns), self.decided[t]["decided_ns"])
            self.gap_open[t] = max(self.gap_open[t], recv_ns - since)
        self.last_feed["hl" if kind == "hl" else "k"] = recv_ns
        if kind == "hl":
            coin = data["coin"]
            prev = self._last_hl.get(coin)
            if prev is not None:
                b = (recv_ns // (15 * 60 * NS)) * 15 * 60 * NS
                if prev[0] <= b <= recv_ns and b - prev[0] <= GAP_NS:
                    self.boundary_mid[(coin, b)] = prev[1]
            self._last_hl[coin] = (recv_ns, data["mid"])
            self.mid[coin] = data["mid"]
            rec = self._recent[coin]
            rec.append((recv_ns, data["mid"]))
            while len(rec) > 1 and rec[1][0] <= recv_ns - 11 * NS:  # 10 s gate + 1 s slack
                rec.popleft()
            self.minute_mid[coin][recv_ns // (60 * NS)] = data["mid"]
            touched = [t for t in self.book if COINS[series_of(t)] == coin]
            # Drop windows closed over a minute ago: no decision or send can need them.
            for t in [t for t in self.book
                      if (c := close_of(t)) is None or c.timestamp() * NS < recv_ns - 60 * NS]:
                if t not in self.decided or all(str(d) in self.decided[t]["sends"] for d in self.delays):
                    self.book.pop(t, None)
        else:
            t = data["tk"]
            self.book[t] = data
            if data.get("bid") is not None and data.get("ask") is not None:
                hist = self._kmid.setdefault(t, deque())
                hist.append((recv_ns, (float(data["bid"]) + float(data["ask"])) / 2))
                while len(hist) > 1 and hist[1][0] <= recv_ns - 61 * NS:
                    hist.popleft()
            touched = [t]
        for t in touched:
            self._maybe_open(t, recv_ns)
            self._maybe_decide(t, recv_ns)

    def _maybe_open(self, ticker: str, now_ns: int) -> None:
        if ticker in self.open_px:
            return
        close = close_of(ticker)
        if close is None:
            return
        opens_ns = int((close - timedelta(minutes=15)).timestamp() * NS)
        if now_ns < opens_ns:
            return
        self.windows_seen.add(ticker)
        # The mid standing at the open, if the feed was live across it; else the window is a gap.
        px = self.boundary_mid.get((COINS[series_of(ticker)], opens_ns))
        if px is None:
            self.windows_no_open.add(ticker)
        else:
            self.windows_no_open.discard(ticker)
            self.open_px[ticker] = px

    def _maybe_decide(self, ticker: str, now_ns: int) -> None:
        if ticker in self.decided or ticker not in self.open_px:
            return
        close = close_of(ticker)
        close_ns = close.timestamp() * NS
        elapsed = (now_ns - (close_ns - 15 * 60 * NS)) / NS
        left = (close_ns - now_ns) / NS
        if elapsed < (TREND_ELAPSED_S if self.kind == "trend" else MIN_ELAPSED_S) or left < MIN_LEFT_S:
            return
        if rule.in_halt(datetime.fromtimestamp(now_ns / NS, UTC).isoformat()) \
                and series_of(ticker) not in CRYPTO_SERIES:
            return
        if now_ns - self.last_feed.get("hl", 0) > GAP_NS:
            return
        b = self.book.get(ticker) or {}
        p = self.p_live(ticker, now_ns)
        if p is None:
            self.no_read += 1
            return
        coin = COINS[series_of(ticker)]
        before = self.minute_mid[coin].get(now_ns // (60 * NS) - 15)
        if self.kind == "trend":
            picked = rule.pick(p, yes_ask=b.get("ask"), yes_bid=b.get("bid"))
            if picked is None:
                return
            side, cost = picked
            edge = (p if side == "yes" else 1 - p) - cost
            if trend_skip(side, self.mid.get(coin), before) is not None:
                return
        else:
            choice = rule.pick_net(p, yes_ask=b.get("ask"), yes_bid=b.get("bid"))
            if choice is None:
                return
            side, cost, edge = choice
            if (p if side == "yes" else 1 - p) < MIN_SIDE_PROB:
                return
        self.decided[ticker] = {"ticker": ticker, "series": series_of(ticker), "side": side,
                                "p": round(p, 5), "cost": cost, "edge": round(edge, 4),
                                "hl_1s_bp": self.chase_bp(coin, side, now_ns),
                                "hl_10s_bp": self.chase_bp(coin, side, now_ns, 10),
                                # The loss study's paper tests (Dec 22): Kalshi's book at the decision
                                # (calibrated edge) and our side's 60 s Kalshi move (chase tag).
                                "yes_bid": b.get("bid"), "yes_ask": b.get("ask"),
                                "k_chase60_c": self.k_chase60_c(ticker, side, now_ns),
                                # The recorder's Kalshi feed lag at the decision (None = unknown); paper
                                # scores drop decisions over CLEAN_LAG_MS (Kevin, 2026-12-23).
                                "k_lag_ms": self.k_lag_ms,
                                # The perp's move over the last 15 minutes (the metals rising-skip
                                # shadow, 2026-12-16; schedule_board.metals_rising scores it).
                                "m15_bp": round(math.log(self.mid[coin] / before) * 1e4, 2) if before else None,
                                # The 60-minute sigma behind p, for the calm-vs-fast recheck (Kevin, 2026-12-16):
                                # compare it with the series' earlier decisions, not with all minutes.
                                "sigma_1m": round(self.sigma(coin, now_ns // (60 * NS)) or 0, 7) or None,
                                "decided_ns": now_ns, "elapsed_s": round(elapsed, 1), "sends": {}}
        self.gap_open[ticker] = 0
        for d in self.delays:
            self._seq += 1
            heapq.heappush(self.pending, (now_ns + int(d * NS), self._seq, ticker, d))

    def _settle_due(self, now_ns: int) -> None:
        while self.pending and self.pending[0][0] < now_ns:
            due, _s, ticker, delay = heapq.heappop(self.pending)
            dec = self.decided[ticker]
            dn = dec["decided_ns"]
            silent = max(self.gap_open.get(ticker, 0),
                         due - max(self.last_feed.get("hl", due), dn), due - max(self.last_feed.get("k", due), dn))
            dec["sends"][str(delay)] = (send_at(dec, self.book.get(ticker) or {})
                                        if silent <= GAP_NS else {"status": "gap"})
            if delay == max(self.delays):
                self.gap_open.pop(ticker, None)


class LiveShadow:
    """Stage 2: the Study run live inside the tick recorder, on frames as they
    arrive. Paper only: `write` receives one record per decision once its last
    send is priced, and that is all it ever does. State older than any window
    can need is dropped, so a long-running recorder stays small."""

    WARMUP_NS = 95 * 60 * NS
    TICK_NS = NS   # housekeeping at most once a second

    def __init__(self, write, delays=DELAYS_S, kind: str = "side50"):
        self.study = Study(delays, kind)
        self.write = write
        self.emitted: set[str] = set()
        self._next_tick = 0

    def warm(self, root: Path, now_ns: int) -> int:
        """Sigma needs 31+ minute-end mids: read them from the hl files on disk."""
        n = 0
        for recv_ns, _o, kind, data in hl_events(root, now_ns - self.WARMUP_NS):
            self.study.feed(recv_ns, kind, data)
            n += 1
        # No window open at start gets an open price: one that spans a restart is lost, not
        # decided again (prereg). Windows opening from here on take their open live.
        self.study.boundary_mid.clear()
        self.study._last_hl.clear()
        return n

    def on_hl(self, recv_ns: int, msg: dict) -> None:
        if (got := hl_mid(msg)) is not None:
            self.study.feed(recv_ns, "hl", got)
            self._tick(recv_ns)

    def on_top(self, recv_ns: int, top: dict) -> None:
        if "tk" in top and "bid_sz" in top and series_of(top["tk"]) in COINS:
            self.study.feed(recv_ns, "k", {"recv_ns": recv_ns, **top})
            self._tick(recv_ns)

    def _tick(self, now_ns: int) -> None:
        if now_ns < self._next_tick:
            return
        self._next_tick = now_ns + self.TICK_NS
        st, last = self.study, str(max(self.study.delays))
        for t, dec in st.decided.items():
            if t not in self.emitted and last in dec["sends"]:
                self.write({"recv_ns": now_ns, **dec})
                self.emitted.add(t)
        # Forget closed windows: a window closed 5+ minutes ago can't decide or send again.
        cutoff = now_ns - 5 * 60 * NS
        for t in [t for t in st.open_px if (c := close_of(t)) is None or c.timestamp() * NS < cutoff]:
            if t in st.decided and t not in self.emitted:
                continue
            for d in (st.open_px, st.decided, st.book, st.gap_open, st._kmid):
                d.pop(t, None)
            self.emitted.discard(t)
        for seen in (st.windows_seen, st.windows_no_open):
            seen -= {t for t in seen if (c := close_of(t)) is None or c.timestamp() * NS < cutoff}
        old_min = now_ns // (60 * NS) - SIGMA_MINUTES - 30
        for mids in st.minute_mid.values():
            for m in [m for m in mids if m < old_min]:
                del mids[m]
        for k in [k for k in st._sigma if k[1] < old_min]:
            del st._sigma[k]
        for k in [k for k in st.boundary_mid if k[1] < cutoff - 60 * 60 * NS]:
            del st.boundary_mid[k]


def send_at(dec: dict, b: dict) -> dict:
    """The lane's send-time checks at the book as it stood at the send."""
    if dec["side"] == "yes":
        ask, size = b.get("ask"), b.get("ask_sz") or 0
    else:
        ask = None if b.get("bid") is None else round(1 - float(b["bid"]), 4)
        size = b.get("bid_sz") or 0
    if ask is None or size < 1 or not 0 < ask < 1:
        return {"status": "no_depth"}
    side_p = dec["p"] if dec["side"] == "yes" else 1 - dec["p"]
    if side_p - ask - rule.fee(ask) < rule.MIN_EDGE - 1e-9:
        return {"status": "edge_gone", "ask": ask}
    if ask - dec["cost"] > MAX_SLIPPAGE + 1e-9:
        return {"status": "slippage_cap", "ask": ask}
    return {"status": "bought", "ask": ask}


def pnl_cents(side: str, ask: float, result: str) -> float:
    won = (result == "yes") == (side == "yes")
    return round(100 * ((1.0 if won else 0.0) - ask - rule.fee(ask)), 4)


def run(events: Iterable[tuple[int, int, str, dict]], study: Study | None = None) -> Study:
    study = study or Study()
    for recv_ns, _order, kind, data in events:
        study.feed(recv_ns, kind, data)
    study._settle_due(1 << 62)
    return study


def fetch_results(tickers: Iterable[str], cache_path: Path) -> dict[str, str]:
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    for t in tickers:
        if cache.get(t) in ("yes", "no"):
            continue
        try:
            with urllib.request.urlopen(f"{KALSHI}/markets/{t}", timeout=20) as r:
                cache[t] = (json.load(r).get("market") or {}).get("result") or ""
        except Exception:  # noqa: BLE001 -- an unknown result just stays unscored
            cache[t] = ""
        time.sleep(0.15)
    cache_path.write_text(json.dumps(cache))
    return cache


def day_bootstrap(rows: list[tuple[str, float]]) -> tuple[float, float, float] | None:
    """Mean and 95% CI of per-trade cents, resampling whole UTC days."""
    if not rows:
        return None
    days: dict[str, list[float]] = {}
    for day, c in rows:
        days.setdefault(day, []).append(c)
    keys = sorted(days)
    rng = random.Random(SEED)
    means = []
    for _ in range(DRAWS):
        pick = [x for k in (rng.choice(keys) for _ in keys) for x in days[k]]
        means.append(statistics.fmean(pick))
    means.sort()
    return (round(statistics.fmean([c for _d, c in rows]), 2),
            round(means[int(0.025 * DRAWS)], 2), round(means[int(0.975 * DRAWS) - 1], 2))


def summarize(study: Study, results: dict[str, str]) -> dict:
    out: dict = {"decisions": len(study.decided), "no_read_events": study.no_read,
                 "windows_seen": len(study.windows_seen), "windows_no_open": len(study.windows_no_open),
                 "by_delay": {}}
    decs = list(study.decided.values())
    days = sorted({datetime.fromtimestamp(d["decided_ns"] / NS, UTC).date().isoformat() for d in decs})
    out["days"] = days
    out["decisions_per_day"] = round(len(decs) / max(1, len(days)), 1)
    out["median_s_from_open"] = statistics.median([d["elapsed_s"] for d in decs]) if decs else None
    for delay in study.delays:
        key = str(delay)
        counts: dict[str, int] = {}
        rows, by_series = [], {}
        for d in decs:
            s = d["sends"].get(key, {"status": "pending"})
            counts[s["status"]] = counts.get(s["status"], 0) + 1
            res = results.get(d["ticker"])
            if s["status"] != "bought" or res not in ("yes", "no"):
                continue
            c = pnl_cents(d["side"], s["ask"], res)
            day = datetime.fromtimestamp(d["decided_ns"] / NS, UTC).date().isoformat()
            rows.append((day, c))
            by_series.setdefault(d["series"], []).append((day, c))
        out["by_delay"][key] = {
            "statuses": counts, "n_scored": len(rows), "cents": day_bootstrap(rows),
            "by_series": {s: day_bootstrap(r) for s, r in by_series.items()}}
    prim = out["by_delay"][str(PRIMARY_DELAY)]["cents"]
    out["verdict"] = ("PASS" if prim and prim[1] > 0 and prim[0] >= 2.0 else "FAIL") if prim else "NO_DATA"
    return out


SHADOW_DAY1 = "2026-12-08"   # stage 2 prereg: earlier decisions are a smoke test, never scored
# Each rule's first scored day and the live lane that trades it.
DAY1 = {"side50": SHADOW_DAY1, "trend": "2026-12-10"}
LANES = {"side50": "live-side50-v1", "trend": "live-trend-v1"}


CLEAN_LAG_MS = 1000   # the live lane's MAX_FEED_LAG_MS
CLEAN_SEED = Path(__file__).with_name("shadow_clean_seed.json")


@functools.lru_cache(maxsize=1)
def _clean_seed() -> dict[str, frozenset]:
    got = json.loads(CLEAN_SEED.read_text())
    return {k: frozenset(v) for k, v in got.items() if isinstance(v, list)}


def clean(kind: str, ticker: str, d: dict) -> bool:
    """Kevin, 2026-12-23: paper scores count only decisions made while the Kalshi feed was on
    time. When the feed lagged, the shadow bought an ask already gone after the perp moved:
    a win live trading can't get. The recorder tags k_lag_ms from Dec 23; earlier decisions
    use the seed built from the archive's Hyperliquid receive lag. Unknown counts as lagged."""
    if "k_lag_ms" in d:
        return d["k_lag_ms"] is not None and float(d["k_lag_ms"]) <= CLEAN_LAG_MS
    return ticker in _clean_seed().get(kind, ())


def shadow_decisions(root: Path, kind: str = "side50", clean_only: bool = False) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in sorted((root / kind).glob("*.jsonl.gz")):
        for rec in _lines(path):
            day = datetime.fromtimestamp(rec.get("decided_ns", 0) / NS, UTC).date().isoformat()
            if "ticker" in rec and day >= DAY1[kind]:
                out.setdefault(rec["ticker"], rec)   # a restart can't decide a window twice; keep the first
    return {t: d for t, d in out.items() if clean(kind, t, d)} if clean_only else out


LANE = "live-side50-v1"


def lane_compare(decisions: dict[str, dict], lane_rows: list[dict], results: dict[str, str],
                 lane_name: str = LANE, day1: str = SHADOW_DAY1) -> dict:
    """The live lane (frozen-forecast decisions, real orders) beside the shadow
    (live-price decisions, Δ = 1 s paper buys), window by window. Context
    only: the prereg's verdict is the shadow's band."""
    key = str(PRIMARY_DELAY)
    # Day 1 by the window's close (from the ticker), not frozen_at: no timezone or null quirks.
    lane = {r["ticker"]: r for r in lane_rows
            if r.get("lane") == lane_name and (c := close_of(r.get("ticker") or "")) is not None
            and c.date().isoformat() >= day1}

    def lane_cents(r: dict) -> float | None:
        n = r.get("contracts_filled") or 0
        return None if not n or r.get("pnl") is None else round(100 * float(r["pnl"]) / n, 4)

    def shadow_cents(t: str) -> float | None:
        snd = decisions[t]["sends"].get(key) or {}
        res = results.get(t)
        if snd.get("status") != "bought" or res not in ("yes", "no"):
            return None
        return pnl_cents(decisions[t]["side"], snd["ask"], res)

    both = sorted(set(decisions) & set(lane))
    tally = lambda xs: dict(sorted(Counter(xs).items()))
    lane_c = {t: c for t, r in lane.items() if (c := lane_cents(r)) is not None}
    shadow_c = {t: c for t in decisions if (c := shadow_cents(t)) is not None}
    paired = [(shadow_c[t], lane_c[t]) for t in both if t in shadow_c and t in lane_c]
    mean = lambda xs: round(statistics.fmean(xs), 2) if xs else None
    # Stage 0 paired test (docs/superpowers/specs/2026-12-11-live-lane-stage0.md): every
    # settled window either side traded, live cents minus shadow cents, a side that did
    # not trade counting 0. Unfilled live orders stay in, so selection shows up here.
    # Only the sides the lane trades: a paused side (NO since Dec 10) is not a missed trade.
    sides = {r.get("side") for r in lane.values()}
    settled = [t for t in set(decisions) | set(lane) if results.get(t) in ("yes", "no")
               and (t in lane or decisions[t]["side"] in sides)]
    gaps = [lane_c.get(t, 0.0) - shadow_c.get(t, 0.0) for t in settled
            if t in lane_c or t in shadow_c]
    gap = {"n": len(gaps), "mean": mean(gaps), "low95": None, "high95": None}
    if len(gaps) >= 2:
        half = 1.96 * statistics.stdev(gaps) / len(gaps) ** 0.5
        gap.update(low95=round(statistics.fmean(gaps) - half, 2),
                   high95=round(statistics.fmean(gaps) + half, 2))
    return {
        "paired_gap_cents": gap,
        "windows": {"shadow": len(decisions), "lane": len(lane), "both": len(both),
                    "same_side": sum(decisions[t]["side"] == lane[t]["side"] for t in both),
                    "shadow_only": len(set(decisions) - set(lane)), "lane_only": len(set(lane) - set(decisions))},
        "lane_statuses": tally(f"{r.get('status')}:{r.get('skip_reason') or ''}".rstrip(":") for r in lane.values()),
        # Where the shadow bought at 1 s, what the lane did in that window.
        "lane_where_shadow_bought": tally(
            f"{lane[t].get('status')}:{lane[t].get('skip_reason') or ''}".rstrip(":") if t in lane else "no_lane_row"
            for t, d in decisions.items() if (d["sends"].get(key) or {}).get("status") == "bought"),
        "cents": {"shadow_bought": {"n": len(shadow_c), "mean": mean(list(shadow_c.values()))},
                  "lane_filled": {"n": len(lane_c), "mean": mean(list(lane_c.values()))},
                  "both_traded": {"n": len(paired), "shadow": mean([a for a, _ in paired]),
                                  "lane": mean([b for _, b in paired])}},
    }


def read_lane(path: Path | None) -> list[dict]:
    if path is None:
        return []
    rows = []
    for line in path.read_text().splitlines():   # an ssh banner or psql notice in the export is skipped
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def score_shadow(root: Path, out_path: Path, cache: Path, lane_path: Path | None = None,
                 kind: str = "side50") -> int:
    from tradehub.edge_stats import band_read
    study = Study(kind=kind)
    study.decided = shadow_decisions(root, kind, clean_only=True)
    results = fetch_results(sorted(study.decided), cache)
    summary = summarize(study, results)
    key = str(PRIMARY_DELAY)
    items = [(datetime.fromtimestamp(d["decided_ns"] / NS, UTC).date().isoformat(),
              pnl_cents(d["side"], d["sends"][key]["ask"], results[t]) / 100)
             for t, d in study.decided.items()
             if d["sends"].get(key, {}).get("status") == "bought" and results.get(t) in ("yes", "no")]
    summary["verdict"] = band_read(items, family=1)   # the prereg's verdict; the bootstrap above is context
    if lane_path is not None:
        summary["vs_live_lane"] = lane_compare(study.decided, read_lane(lane_path), results,
                                               LANES[kind], DAY1[kind])
    out_path.write_text(json.dumps({"summary": summary, "decisions": list(study.decided.values())}, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ticks", default=str(Path.home() / "tradehub-archive" / "ticks"))
    ap.add_argument("--out", default="side50_live_price.json")
    ap.add_argument("--results-cache", default="side50_live_results.json")
    ap.add_argument("--shadow", action="store_true",
                    help="score the stage 2 forward shadow (the side50 feed) instead of replaying ticks")
    ap.add_argument("--lane", help="with --shadow: JSON lines of kalshi_live_orders rows (see the docstring)")
    ap.add_argument("--kind", choices=KINDS, default="side50", help="with --shadow: which rule's feed")
    args = ap.parse_args(argv)
    if args.shadow:
        return score_shadow(Path(args.ticks), Path(args.out), Path(args.results_cache),
                            Path(args.lane) if args.lane else None, args.kind)
    root, start_ns = Path(args.ticks), int(START.timestamp() * NS)
    events = heapq.merge(hl_events(root, start_ns), kalshi_events(root, start_ns), key=lambda e: (e[0], e[1]))
    study = run(events)
    results = fetch_results(sorted(study.decided), Path(args.results_cache))
    summary = summarize(study, results)
    Path(args.out).write_text(json.dumps({"summary": summary, "decisions": list(study.decided.values())},
                                         default=str, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
