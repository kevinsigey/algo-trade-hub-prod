"""The two-feed tick recorder (issue #647, Part A): Hyperliquid's perps and
Kalshi's 15-minute books side by side, every message stamped on arrival.

Why: the live lane's edge exists only before Kalshi reprices (issue #619 —
+6.1c a contract at the frozen price, -0.4c at the ask ~30s later). This
records what a tick-driven lane would have seen, so the reprice lag and
the edge left at 0.2/0.5/1/3s can be measured before any money goes back.

RECORD ONLY. It never places, amends or cancels an order: the Kalshi key
signs the websocket handshake (GET /trade-api/ws/v2) and nothing else.

Feeds, one gzip JSONL file per feed per UTC hour under TICK_DIR:
  hl      Hyperliquid trades, bbo and l2Book (top 5 levels) for the coins of
          every 15-minute series (WTI, Brent, natgas, gold, silver, copper,
          see HL_COINS). Since 2026-12-12 the crypto pair reads bbo only
          (native BTC / ETH; its books and trades are far too busy for disk).
  kalshi  Kalshi orderbook_snapshot/orderbook_delta, ticker and trade for
          every open market of KALSHI_SERIES; new windows are added
          as the once-a-minute REST listing finds them. Crypto is excluded
          here (RAW_SERIES): the raw feed is the disk hog, the reduced feed
          carries crypto.
  kalshi_top  the same Kalshi stream reduced as it arrives: one line per change
          of a market's best bid/ask (price and size) and one per trade.
          About 10x smaller than `kalshi`; it is what the studies read.
          Every series, crypto included.
  rtt     one timed GET /exchange/status a minute: our own round trip,
          the floor under any latency a tick lane could reach.
  side50  the stage 2 paper shadow (docs/superpowers/specs/
          2026-12-07-side50-live-price-shadow-prereg.md): the side50 rule
          decided live on these same frames, one line per decision with its
          simulated sends. Paper: it writes records, nothing else.
Files are named <UTC hour>.<run start HHMMSS>.jsonl.gz. Each line is {"recv_ns": <time.time_ns() on arrival>, "msg": <frame>}, or
{"recv_ns", "event": ...} for connects, drops and refusals; gaps are read
off those events. Raw `kalshi` files (~330 MB a day for oil alone) are kept RAW_KEEP_DAYS;
every other feed KEEP_DAYS. The Mac pulls the kept feeds nightly for good
(scripts/pull_archive.sh).

Run: python -m tradehub.scripts.tick_recorder   (single instance by flock;
the deploy crontab starts it every minute, like binance_ws_collect).
"""

from __future__ import annotations

import asyncio
import fcntl
import gzip
import json
import os
import random
import time
import urllib.request
import zlib
from datetime import UTC, datetime, timedelta

import websockets

from tradehub.engines.fifteen_min import SERIES_COINS

TICK_DIR = os.environ.get("TICK_DIR", "/cache/ticks")
HL_WS = "wss://api.hyperliquid.xyz/ws"
HL_COINS = ("xyz:CL", "xyz:BRENTOIL", "xyz:NATGAS", "xyz:GOLD", "xyz:SILVER", "xyz:COPPER",
            "xyz:SP500", "xyz:JPY", "xyz:EUR", "xyz:PLATINUM", "BTC", "ETH")  # fifteen_min.SERIES_COINS; crypto off Hyperliquid's native perps
KALSHI_HOST = "api.elections.kalshi.com"
KALSHI_WS_PATH = "/trade-api/ws/v2"
KALSHI_SERIES = ("KXWTI15M", "KXBRENT15M", "KXNATGAS15M", "KXGOLD15M", "KXSILVER15M", "KXCOPPER15M",
                 "KXINX15M", "KXUSDJPY15M", "KXEURUSD15M", "KXPLATINUM15M",
                 "KXBTC15M", "KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M", "KXBNB15M", "KXHYPE15M")
# The paper shadows price only series with a Hyperliquid coin (fifteen_min.SERIES_COINS);
# the other crypto books (2026-12-13) are recorded for the crypto study alone.
SHADOW_SERIES = frozenset(SERIES_COINS)
# Kalshi's own feed of the CF Benchmarks indexes the crypto markets settle on (2026-12-13):
# 5 Hz for five coins, 1 Hz (with the running 60 s average) for BNB and HYPE.
RTI_SUBS = ({"channels": ["cfbenchmarks_value_5hz"],
             "index_ids": ["BRTI", "ETHUSD_RTI", "SOLUSD_RTI", "XRPUSD_RTI", "DOGEUSD_RTI"]},
            {"channels": ["cfbenchmarks_value"], "index_ids": ["BNBUSD_RTI", "HYPEUSD_RTI"]})
# The raw feed stays futures-only (disk, 2026-12-12): crypto frames go to kalshi_top alone.
RAW_SERIES = ("KXWTI15M", "KXBRENT15M", "KXNATGAS15M", "KXGOLD15M", "KXSILVER15M", "KXCOPPER15M")
KALSHI_CHANNELS = ["orderbook_delta", "ticker", "trade"]
BOOK_LEVELS = 5
KEEP_DAYS = 4   # 2026-12-21: kalshi_top ~600 MB a day filled the disk; the oil stop-loss reads 4 days back at most, and the Mac archive pulls nightly and keeps everything (no --delete)
KEEP_FOREVER = ("side50", "trend")   # the paper shadows' decisions: tiny, and schedule_board reads them all
# Each rule's open decisions, rewritten as they are made. The live lane reads one of them
# (kalshi_live_lane.FAST_FILE); since 2026-12-10 that is the trend-agree file. It trades only
# oil on its schedule plus gold/silver NO (kalshi_live_lane.LIVE_SERIES); the rest is paper.
LIVE_DECISIONS = {"side50": "side50_live.json", "trend": "trend_live.json"}
RAW_KEEP_DAYS = 1   # 2026-12-12: raw kalshi roughly triples with six series; the disk was at 88%
RAW_FEEDS = ("kalshi",)
FLUSH_SECONDS = 5
GZIP_LEVEL = 3
HOUR_NS = 3600 * 10**9
# The lane's feed-lag guard (2026-12-23): Kalshi frames reached us up to ~8 s after Kalshi sent
# them in busy hours. Once a second the Kalshi loop writes the worst lag it saw that second.
LAG_FILE = "kalshi_lag.json"
LAG_BAR_MS = 1000   # kalshi_live_lane.MAX_FEED_LAG_MS: a frame over it is published at once
LIST_SECONDS = 60
# Closed windows stay subscribed (they go quiet). Past this many, reconnect with only the open set:
# a ~1s recorded gap about every 8 hours instead of an unbounded subscription list. Scaled for the
# six series (four new windows an hour per series; 64 was the two-series cadence).
MAX_SUBSCRIBED = 320   # 13 series from 2026-12-13


# -- storage ------------------------------------------------------------------

class Sink:
    """Gzip JSONL, one file per (feed, UTC hour, process run). Each run writes
    its own files (the run tag is its start time), so a restart never appends
    to a file a killed run left without its gzip trailer."""

    def __init__(self, root: str, feed: str, run_tag: str | None = None):
        self.root, self.feed = root, feed
        self.run_tag = run_tag or datetime.now(UTC).strftime("%H%M%S")
        self._hour: str | None = None
        self._hour_start = self._hour_end = 0   # ns at which the current file's hour ends: path_for runs once an hour, not per frame
        self._fh = None
        self._last_flush = 0.0

    def path_for(self, ns: int) -> str:
        hour = datetime.fromtimestamp(ns / 1e9, UTC).strftime("%Y-%m-%dT%H")
        return os.path.join(self.root, self.feed, f"{hour}.{self.run_tag}.jsonl.gz")

    def write(self, record: dict) -> None:
        self._write_line(record["recv_ns"], json.dumps(record, separators=(",", ":")))

    def write_raw(self, ns: int, raw: str) -> None:
        """A frame as it came off the socket, wrapped as {"recv_ns", "msg"} without a
        json round trip (2026-12-23: the re-encode was a third of the raw sink's cost)."""
        # Kalshi ends each frame with a newline; JSON never holds a raw one inside a string.
        self._write_line(ns, f'{{"recv_ns":{ns},"msg":{raw.replace(chr(10), "")}}}')

    def _write_line(self, ns: int, line: str) -> None:
        if self._fh is None or not self._hour_start <= ns < self._hour_end:
            path = self.path_for(ns)
            self.close()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # Level 3 (2026-12-23): level 9 cost ~2x the CPU on the feed thread for ~15% less disk.
            self._fh = gzip.open(path, "ab", compresslevel=GZIP_LEVEL)  # noqa: SIM115 -- held open for the hour
            self._hour = path
            self._hour_start = ns // HOUR_NS * HOUR_NS
            self._hour_end = self._hour_start + HOUR_NS
            prune(self.root, datetime.fromtimestamp(ns / 1e9, UTC))
        self._fh.write((line + "\n").encode())
        now = time.monotonic()
        if now - self._last_flush >= FLUSH_SECONDS:
            self._fh.flush()  # a sync flush: a killed process loses at most FLUSH_SECONDS
            self._last_flush = now

    def event(self, name: str, **detail) -> None:
        self.write({"recv_ns": time.time_ns(), "event": name, **detail})

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None


def prune(root: str, now: datetime, keep_days: int = KEEP_DAYS, raw_keep_days: int = RAW_KEEP_DAYS) -> int:
    """Delete hour files older than their feed's window; returns how many went."""
    gone = 0
    for feed in os.listdir(root) if os.path.isdir(root) else ():
        folder = os.path.join(root, feed)
        if not os.path.isdir(folder) or feed in KEEP_FOREVER:
            continue
        days = raw_keep_days if feed in RAW_FEEDS else keep_days
        cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H")
        for name in os.listdir(folder):
            if name.endswith(".jsonl.gz") and name[:13] < cutoff:
                os.remove(os.path.join(folder, name))
                gone += 1
    return gone


def read_lines(path: str):
    """Every record in one file, tolerating a cut-off tail: a recorder killed
    mid-hour leaves no gzip trailer, which `gzip -dc` refuses but zlib reads
    up to the last flush."""
    dec, tail = zlib.decompressobj(31), b""
    with open(path, "rb") as fh:  # streamed: a raw hour is ~250 MB unpacked and the VPS has little RAM
        while chunk := fh.read(1 << 20):
            *lines, tail = (tail + dec.decompress(chunk)).split(b"\n")
            yield from _parse(lines)
    yield from _parse([tail])


def _parse(lines):
    held = b""
    for line in lines:
        if held:
            line, held = held + line, b""
        try:
            yield json.loads(line)
        except ValueError:
            # Dec 23 19:04-19:3x raw files split each record before its closing brace (the
            # frame's own newline): join it to the next line. Else the half-written last line.
            if line.startswith(b'{"recv_ns"') and not line.endswith(b"}}"):
                held = line


DUST = 1e-6  # deltas are floats: a level summed back to ~1e-15 is empty, not a live quote


class TopBook:
    """Best bid/ask per Kalshi market, rebuilt from snapshot + delta frames.
    Yes bids are the bid; the ask is 1 - best No bid. apply() returns a
    kalshi_top record when a market's top changes (or for a trade), else None."""

    def __init__(self):
        self.books: dict[str, dict[str, dict[float, float]]] = {}
        self.best: dict[str, dict[str, tuple[float | None, float]]] = {}
        self.top: dict[str, tuple] = {}

    @staticmethod
    def _best(side: dict[float, float]) -> tuple[float | None, float]:
        live = [(p, q) for p, q in side.items() if q > DUST]
        return max(live) if live else (None, 0.0)

    def apply(self, msg: dict) -> dict | None:
        kind, body = msg.get("type"), msg.get("msg") or {}
        tk = body.get("market_ticker")
        if kind == "trade":
            return {"trade": {"tk": tk, "yes": float(body["yes_price_dollars"]),
                              "n": float(body["count_fp"]), "taker": body.get("taker_side")}}
        if kind == "orderbook_snapshot":
            self.books[tk] = {side: {round(float(p), 4): float(q) for p, q in body.get(f"{side}_dollars_fp", [])}
                              for side in ("yes", "no")}
            self.best[tk] = {side: self._best(levels) for side, levels in self.books[tk].items()}
        elif kind == "orderbook_delta" and tk in self.books:
            name = body["side"]
            side = self.books[tk][name]
            price = round(float(body["price_dollars"]), 4)
            q = side[price] = side.get(price, 0.0) + float(body["delta_fp"])
            best_p, _ = self.best[tk][name]
            # Only a change at or above the best moves it; a full rescan only when the best empties.
            if q > DUST and (best_p is None or price >= best_p):
                self.best[tk][name] = (price, q)
            elif price == best_p:
                self.best[tk][name] = self._best(side)
        else:
            return None
        bid, bid_sz = self.best[tk]["yes"]
        no_bid, ask_sz = self.best[tk]["no"]
        top = (bid, None if no_bid is None else round(1 - no_bid, 4), bid_sz, ask_sz)
        if self.top.get(tk) == top:
            return None
        self.top[tk] = top
        return {"tk": tk, "bid": top[0], "ask": top[1], "bid_sz": bid_sz, "ask_sz": ask_sz}


# -- frame trimming (what is kept is what the analysis reads) ------------------

def trim_hl(msg: dict) -> dict | None:
    """Drop what the lag study never reads: trade hashes and wallet
    addresses, book levels past the top 5. Subscription acks and pongs go."""
    channel = msg.get("channel")
    data = msg.get("data")
    if channel == "trades" and isinstance(data, list):
        return {"channel": channel, "data": [
            {k: t.get(k) for k in ("coin", "side", "px", "sz", "time", "tid")} for t in data]}
    if channel == "l2Book" and isinstance(data, dict):
        levels = data.get("levels") or [[], []]
        return {"channel": channel, "data": {"coin": data.get("coin"), "time": data.get("time"),
                                             "levels": [side[:BOOK_LEVELS] for side in levels]}}
    if channel == "bbo" and isinstance(data, dict):
        return msg
    return None


HL_CHANNELS = {"BTC": ("bbo",), "ETH": ("bbo",)}   # the crypto books are too busy for full recording
HL_CHANNELS_ALL = ("trades", "bbo", "l2Book")


def hl_subscriptions(coins=HL_COINS) -> list[dict]:
    return [{"method": "subscribe", "subscription": {"type": kind, "coin": coin}}
            for coin in coins for kind in HL_CHANNELS.get(coin, HL_CHANNELS_ALL)]


def kalshi_subscribe(cmd_id: int, tickers: list[str]) -> dict:
    return {"id": cmd_id, "cmd": "subscribe",
            "params": {"channels": KALSHI_CHANNELS, "market_tickers": sorted(tickers)}}


def raw_keep(msg: dict, series=RAW_SERIES) -> bool:
    """The raw kalshi sink's crypto filter: a market frame is kept only for a RAW_SERIES
    ticker; protocol frames (no market ticker) are tiny and stay, so gaps stay readable."""
    body = msg.get("msg")
    ticker = body.get("market_ticker") if isinstance(body, dict) else None
    return ticker is None or ticker.split("-")[0] in series


# -- feeds ---------------------------------------------------------------------

def _backoff(current: float, stable: bool) -> float:
    return 2.0 if stable else min(current * 2, 60.0)


class Shadow:
    """The side50 paper shadow, fenced off: any error it raises is recorded
    once a minute at most and never reaches the feeds."""

    def __init__(self, root: str, kind: str = "side50"):
        from pathlib import Path

        from tradehub.research.side50_live_price import LiveShadow
        self.sink = Sink(root, kind)
        self.live = LiveShadow(self.sink.write, kind=kind)
        self._last_err = 0.0
        self._published: set[str] = set()
        self.live_path = os.path.join(root, LIVE_DECISIONS[kind])
        self.call(lambda: self.sink.event("warmed", hl_events=self.live.warm(Path(root), time.time_ns())))

    def publish(self) -> None:
        """The live lane's decision source (Kevin, 2026-12-08): every open side50
        decision, rewritten atomically the moment a new one is made. Data only:
        the lane re-checks the edge at the live ask before it sends anything."""
        from tradehub.research.side50_live_price import close_of
        decided = self.live.study.decided
        if decided.keys() == self._published:
            return
        self._published = set(decided)
        now = time.time_ns()
        rows = [{"ticker": t, "series": d["series"], "side": d["side"], "p": d["p"],
                 "cost": d["cost"], "decided_ns": d["decided_ns"], "close_time": c.isoformat(),
                 "hl_10s_bp": d.get("hl_10s_bp")}
                for t, d in decided.items()
                if (c := close_of(t)) is not None and c.timestamp() * 1e9 > now]
        tmp = self.live_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"written_ns": now, "decisions": rows}, fh)
        os.replace(tmp, self.live_path)

    def call(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001 -- the shadow must never stop the recorder
            if time.monotonic() - self._last_err >= 60:
                self._last_err = time.monotonic()
                try:
                    self.sink.event("shadow_error", error=f"{type(exc).__name__}: {exc}"[:200])
                except Exception:  # noqa: BLE001, S110 -- a full disk fails the feeds' own writes, not this
                    pass


async def run_hl(sink: Sink, shadows: list[Shadow] = ()) -> None:
    backoff = 2.0
    while True:
        up = time.monotonic()
        try:
            async with websockets.connect(HL_WS, max_size=2**22, ping_interval=20) as ws:
                for sub in hl_subscriptions():
                    await ws.send(json.dumps(sub))
                sink.event("connected")
                async for raw in ws:
                    ns = time.time_ns()
                    try:
                        kept = trim_hl(json.loads(raw))
                    except (ValueError, TypeError, AttributeError):
                        continue  # one malformed frame never kills the feed
                    if kept is not None:
                        sink.write({"recv_ns": ns, "msg": kept})
                        for shadow in shadows:
                            shadow.call(shadow.live.on_hl, ns, kept)
                            shadow.call(shadow.publish)
        except Exception as exc:  # noqa: BLE001 -- reconnect forever; the drop is recorded
            sink.event("disconnected", error=f"{type(exc).__name__}: {exc}"[:200])
        backoff = _backoff(backoff, time.monotonic() - up >= 60)
        await asyncio.sleep(backoff * random.uniform(0.75, 1.25))


def open_tickers() -> set[str]:
    """Every open market of KALSHI_SERIES, from the public REST listing."""
    from tradehub.data.kalshi_live import KalshiLive
    live = KalshiLive()
    return {r["ticker"] for s in KALSHI_SERIES for r in live.open_raws(s) if r.get("ticker")}


def _ws_headers() -> dict:
    """The handshake's signed headers. Only _sign_request is called: this
    process holds no reference it could place an order through."""
    from tradehub.core.kalshi_live_portfolio import KalshiLivePortfolio
    headers = KalshiLivePortfolio()._sign_request("GET", KALSHI_WS_PATH)
    headers.pop("Content-Type", None)
    return headers


def shadow_wants(top: dict) -> bool:
    """A book top or a trade of a series the shadows decide. Trade frames carry their
    ticker one level down; a KeyError here dropped the socket every trade (Dec 13-14)."""
    tk = top.get("tk") or (top.get("trade") or {}).get("tk") or ""
    return tk.split("-")[0] in SHADOW_SERIES


class LagMeter:
    """Kalshi's send time to our receipt, worst per second, written atomically to `path` as
    {"written_ns", "lag_ms", "frames"}. The live lane sends nothing when it is missing, old or
    over its bar (kalshi_live_lane.MAX_FEED_LAG_MS). Paper data only: it trades nothing."""

    def __init__(self, path: str):
        self.path = path
        self.worst = 0.0
        self.frames = 0
        self._next = 0
        self._published = 0.0

    def see(self, ns: int, msg: dict) -> None:
        sent = msg.get("sending_ts_ms") if isinstance(msg, dict) else None
        crossed = False
        if sent is not None:
            lag = ns / 1e6 - float(sent)
            # Crossing the lane's bar is written at once, not at the second's end, so no
            # decision made on this frame can be sent on the last (clean) reading.
            crossed = lag > LAG_BAR_MS >= self.worst and self._published <= LAG_BAR_MS
            self.worst = max(self.worst, lag)
            self.frames += 1
        if (ns >= self._next or crossed) and self.frames:
            self._next = ns + 10**9
            self._dump(ns, round(self.worst, 1))
            self._published = self.worst
            self.worst, self.frames = 0.0, 0

    def current(self) -> float:
        """The worst lag of this second so far, or of the last one written if worse."""
        return max(self.worst if self.frames else 0.0, self._published)

    def _dump(self, ns: int, lag_ms: float | None) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump({"written_ns": ns, "lag_ms": lag_ms, "frames": self.frames}, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass  # a full disk fails the feed's own writes; the lane reads a stale file as lagged

    def close(self) -> None:
        """A dropped connection: no lag known, so the lane must not trade on the old reading."""
        self._dump(time.time_ns(), None)


async def _refresh_subscriptions(ws, sink: Sink) -> None:
    """Lists open markets every LIST_SECONDS and subscribes the new ones. Any failure closes
    the socket, so run_kalshi reconnects as it did when this ran inline."""
    try:
        await _subscribe_loop(ws, sink)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 -- recorded, then the reconnect path takes over
        sink.event("subscribe_error", error=f"{type(exc).__name__}: {exc}"[:200])
        await ws.close()


async def _subscribe_loop(ws, sink: Sink) -> None:
    subscribed: set[str] = set()
    cmd_id = 0
    while True:
        fresh = await asyncio.to_thread(open_tickers) - subscribed
        if fresh:
            cmd_id += 1
            await ws.send(json.dumps(kalshi_subscribe(cmd_id, list(fresh))))
            subscribed |= fresh
            sink.event("subscribed", tickers=sorted(fresh))
        if len(subscribed) > MAX_SUBSCRIBED:
            sink.event("resubscribing", count=len(subscribed))
            await ws.close()  # ends the read loop; run_kalshi reconnects with only the open set
            return
        await asyncio.sleep(LIST_SECONDS)


async def run_kalshi(sink: Sink, top_sink: Sink, shadows: list[Shadow] = ()) -> None:
    backoff = 2.0
    while True:
        up = time.monotonic()
        try:
            headers = await asyncio.to_thread(_ws_headers)
        except Exception as exc:  # noqa: BLE001 -- no key in this container: say so, retry slowly
            sink.event("refused", error=f"{type(exc).__name__}: {exc}"[:200])
            await asyncio.sleep(600)
            continue
        try:
            async with websockets.connect(f"wss://{KALSHI_HOST}{KALSHI_WS_PATH}", additional_headers=headers,
                                          max_size=2**22, ping_interval=20) as ws:
                sink.event("connected")
                book = TopBook()  # a fresh connection resends snapshots
                lag = LagMeter(os.path.join(sink.root, LAG_FILE))
                # Subscriptions refresh in their own task: the read loop is a plain `async for`
                # (2026-12-23: a wait_for per frame cost a task per frame on the feed thread).
                refresher = asyncio.create_task(_refresh_subscriptions(ws, sink))
                try:
                    async for raw in ws:
                        ns = time.time_ns()
                        try:
                            msg = json.loads(raw)
                            lag.see(ns, msg)
                            if raw_keep(msg):
                                sink.write_raw(ns, raw if isinstance(raw, str) else raw.decode())
                            top = book.apply(msg)
                        except (ValueError, TypeError, KeyError, AttributeError):
                            continue
                        if top:
                            top_sink.write({"recv_ns": ns, **top})
                            for shadow in shadows if shadow_wants(top) else ():
                                shadow.live.study.k_lag_ms = lag.current()
                                shadow.call(shadow.live.on_top, ns, top)
                                shadow.call(shadow.publish)
                finally:
                    refresher.cancel()
                    lag.close()
                    for shadow in shadows:
                        shadow.live.study.k_lag_ms = None   # no feed: decisions made now are unknown
        except Exception as exc:  # noqa: BLE001
            sink.event("disconnected", error=f"{type(exc).__name__}: {exc}"[:200])
        backoff = _backoff(backoff, time.monotonic() - up >= 60)
        await asyncio.sleep(backoff * random.uniform(0.75, 1.25))


def rti_row(msg: dict) -> dict | None:
    """One index print as a compact row: id, value, CF's own timestamp (ms)."""
    if msg.get("type") not in ("cfbenchmarks_value_5hz", "cfbenchmarks_value"):
        return None
    m = msg["msg"]
    d = json.loads(m["data"])
    return {"id": m["index_id"], "v": float(d["value"]), "src_ms": d["time"]}


async def run_rti(sink: Sink) -> None:
    backoff = 2.0
    while True:
        up = time.monotonic()
        try:
            headers = await asyncio.to_thread(_ws_headers)
            async with websockets.connect(f"wss://{KALSHI_HOST}{KALSHI_WS_PATH}", additional_headers=headers,
                                          ping_interval=20) as ws:
                for i, params in enumerate(RTI_SUBS, 1):
                    await ws.send(json.dumps({"id": i, "cmd": "subscribe", "params": params}))
                sink.event("connected")
                async for raw in ws:
                    ns = time.time_ns()
                    try:
                        row = rti_row(json.loads(raw))
                    except (ValueError, TypeError, KeyError):
                        continue
                    if row:
                        sink.write({"recv_ns": ns, **row})
        except Exception as exc:  # noqa: BLE001
            sink.event("disconnected", error=f"{type(exc).__name__}: {exc}"[:200])
        backoff = _backoff(backoff, time.monotonic() - up >= 60)
        await asyncio.sleep(backoff * random.uniform(0.75, 1.25))


def _timed_status() -> dict:
    start = time.perf_counter_ns()
    with urllib.request.urlopen(
            f"https://{KALSHI_HOST}/trade-api/v2/exchange/status", timeout=10) as resp:
        resp.read()
        code = resp.status
    return {"rtt_ms": round((time.perf_counter_ns() - start) / 1e6, 2), "status": code}


async def run_rtt(sink: Sink) -> None:
    while True:
        try:
            sink.write({"recv_ns": time.time_ns(), "msg": await asyncio.to_thread(_timed_status)})
        except Exception as exc:  # noqa: BLE001
            sink.event("rtt_failed", error=f"{type(exc).__name__}: {exc}"[:200])
        await asyncio.sleep(60)


async def run(root: str) -> None:
    shadows = []
    for kind in LIVE_DECISIONS:
        try:
            shadows.append(Shadow(root, kind))
        except Exception:  # noqa: BLE001 -- no shadow beats no recorder
            pass
    await asyncio.gather(run_hl(Sink(root, "hl"), shadows),
                         run_kalshi(Sink(root, "kalshi"), Sink(root, "kalshi_top"), shadows),
                         run_rtt(Sink(root, "rtt")), run_rti(Sink(root, "rti")))


def main() -> int:
    os.makedirs(TICK_DIR, exist_ok=True)
    lock = open(os.path.join(TICK_DIR, "tick-recorder.lock"), "w")  # noqa: SIM115 -- held for the process life
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # another recorder already holds the feeds
    asyncio.run(run(TICK_DIR))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
