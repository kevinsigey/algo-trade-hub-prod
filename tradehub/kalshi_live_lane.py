"""Kalshi LIVE micro-pilot lane: the 15-minute oil & gas RAW rule on
Kevin's live Kalshi account, real money (issue #590; preregistration
docs/superpowers/specs/2026-11-23-kalshi-live-pilot-prereg.md).

The pilot answers one question the paper record can't: do the paper
fills actually happen? From 2026-12-05 it trades the v4-side50 oil rule
(see LANE below; Nov 24-30 it traded the original gross-bar raw rule
as lane live-raw-v1) on WTI and Brent (gas stays paused), one contract per
decision while the balance is under $45, holds to settlement, and
records every decision's outcome against its paper twin.

Hard rules, all enforced here or in the client guard:

- Writes go only through KalshiLivePortfolio, whose guard requires
  KALSHI_LIVE_ENABLED=1, KALSHI_LIVE_ENV=live and the production host.
  The demo client and this lane can never reach each other's host.
- Buys only, immediate-or-cancel at the live ask: nothing ever rests,
  nothing is ever sold, there are no early exits.
- Hard ceilings in code: 5 contracts per order, 100 contracts per day,
  $25 notional per day. Env vars (KALSHI_LIVE_MAX_*) may lower them,
  never raise them.
- A $2.00 net settled loss in an ET session stops new orders for the
  session; a balance under $5.00 halts the lane until Kevin re-enables
  it, and so does a balance under 80% of the one percent sizing started
  at (Stage 0, 2026-12-11; re-enabling starts a new stage); the 50-fill execution gate and the 150-trade edge gate halt it
  too. Halts are never lifted automatically -- the halt state lives in
  kalshi_live_state and only Kevin clears it.
- One row per (series, target, lane) in kalshi_live_orders; the unique
  constraint is the never-order-twice guarantee.
- The paper rule, its scoring, the demo lane and the Alpaca books are
  untouched: this module only reads them.
"""

from __future__ import annotations

import itertools
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from tradehub import fifteen_tracking, health_alerts, kalshi_prod_book
from tradehub import oil_fifteen_rule as rule
from tradehub.core.kalshi_live_portfolio import NotLiveHostError
from tradehub.fifteen_volregime import clustered_low95
from tradehub.journal import store
from tradehub.journal.kalshi_linked import ticker_of
from tradehub.markets import quote_cents

# Kevin, 2026-12-05 (amendment docs/superpowers/specs/2026-12-05-live-pilot-side50-amendment.md):
# the lane trades the v4-side50 oil rule from here on -- the after-fee 10-point
# bar (rule.pick_net) and only a side the model gives 50% or more. Rows carry
# the lane they were placed under; the gates and the scoreboard judge this
# lane's rows alone, so the raw rule's 32 trades never count toward it.
#
# Kevin, 2026-12-10 (amendment docs/superpowers/specs/2026-12-10-live-pilot-trend-agree-amendment.md):
# the lane trades oil-trend-agree-v1 from here on, decided live by the tick recorder --
# the raw rule's 10-point bar from minute 5, kept only when the side agrees with the last
# 15 minutes' move. Replayed at the live ask 1-5 s after its paper decisions it kept
# +3 to +4c a trade (side50: about 0c). New lane name: its gates start from zero.
LANE = "live-schedule-v1"
MIN_SIDE_PROB = 0.50   # the side50 rule's floor; used only by raw_open_decisions now
RULE = {
    "lane": LANE,
    "name": "Best rule for the time of day (oil-time-schedule-v1)",
    "detail": ("Oil only (WTI, Brent), one rule and side per block of the day (ET): "
               "midnight-6 AM trend-agree YES, 6 AM-noon trend-agree NO, noon-6 PM "
               "side50 NO, 6 PM-midnight side50 YES. Bought at the live price while "
               "the edge there is still positive after the fee. 1 contract per window "
               "across WTI and Brent, held to the close."),
    "since": "2026-12-12",
}
ORDERS = "kalshi_live_orders"
STATE_TABLE = "kalshi_live_state"
DECISIONS = rule.DECISIONS_TABLE
PROD_FILLS = "kalshi_prod_paper_fills"
ALERTS_TABLE = "watcher_alerts"
ALERT_KIND = "kalshi_live"

PASS_INTERVAL = timedelta(minutes=5)     # the runner's cron cadence
CANCEL_BUFFER = timedelta(seconds=60)    # a decision dies a minute before close
FRESHNESS = timedelta(minutes=20)        # a decision older than this is stale
ET = ZoneInfo("America/New_York")

# The pilot's fixed terms (preregistration, issue #590).
STAGE3_BALANCE = 45.0        # stage-3 sizing starts at this balance
# Kevin, 2026-12-15: a flat $2 bet once unlocked (was 2% of balance).
STAGE3_BET_USD = 2.00        # ...each bet buys about this much, up to CEILING_PER_ORDER
# Kevin, 2026-12-11 (docs/superpowers/specs/2026-12-11-live-lane-stage0.md): WTI and
# Brent closing together are nearly one bet, so one contract per window across both.
# Kevin, 2026-12-14: two. Schedule board replay +$16.29 uncapped vs +$12.83 at one (same
# cents a trade); the two bets share an outcome 42 of 44 windows, so a bad window loses double.
# Kevin, 2026-12-14: $1 bets of up to 3 contracts, so two bets fill six.
WINDOW_CAP_CONTRACTS = 6     # under $45: contracts open in one window
DOLLAR_BET_USD = 1.00        # under $45: each bet buys about this much...
DOLLAR_BET_MAX = 3           # ...capped here, so 5-12c longshots don't buy 8-20
WINDOW_CAP_STAGE3_USD = 5.00 # once $2 bets start: window cost cap (two bets at worst payable)
# Kevin, 2026-12-17: overnight $2 bets (PR #750) reverted after one night; $2 waits for
# the stage-3 rules ($45 balance and the 150-trade gate) at every hour.
# Kevin, 2026-12-14: at a $2 net session loss bets drop to 1 contract; at $4 the session
# stops (was: stop at $2). Kevin, 2026-12-15: the downshift holds only while the net loss
# is $2+, so a recovery back under $2 restores normal sizing.
DOWNSHIFT_USD = 2.00         # net settled session loss that sizes every bet at 1 contract
DAILY_STOP_USD = 4.00        # net settled block loss that stops new orders until the next block
# Kevin, 2026-12-17: the downshift and stop count each 6-hour ET block (00/06/12/18) on its
# own -- a bad night needn't stop the afternoon -- by when the order was placed; DAY_CAP_USD
# still stops the whole trading day.
BLOCK_HOURS = 6
DAY_CAP_USD = 8.00           # net settled session loss that stops new orders for the day
FLOOR_USD = 5.00             # balance below this halts the lane
# Kevin, 2026-12-29: the market's own exchange needs only $1 (was the $5 account floor). Kalshi splits
# cash per exchange; Brent's held $4.95 of $8.59 and every pick since Dec 27 was skipped for it.
EXCHANGE_FLOOR_USD = 1.00
# Kevin, 2026-12-28: Dec 22-27 lost ~$18 with no block or day stop firing (a slow bleed under
# both). Net settled loss over the last 72 h (counted from Kevin's last re-enable, if later)
# warns at $3 and halts the lane at $6 until Kevin turns it back on. Both alerts go to Telegram.
ROLLING_HOURS = 72
ROLLING_WARN_USD = 3.00
ROLLING_STOP_USD = 6.00
STAGE_FLOOR_PCT = 0.80       # once %-sizing starts: halt below 80% of the stage-start balance
GATE1_FILLS = 50             # execution check at this many live fills
GATE1_MAX_SLIPPAGE = 0.02    # ...halts if mean fill - frozen exceeds 2c
GATE2_TRADES = 150           # edge check at this many settled live trades

# Hard ceilings in code. Env may lower, never raise.
CEILING_PER_ORDER = 5
# Kevin, 2026-12-15: more trades while the whole system is tested ($25 -> $50, 100 -> 200).
CEILING_PER_DAY_CONTRACTS = 200
CEILING_PER_DAY_NOTIONAL_USD = 50.0
CEILING_SLIPPAGE = 0.03

# Execution amendment (Kevin, 2026-11-25, issue #619; preregistration
# amendment of the same date): sends carry 1c of aggression inside the
# cap, and one bounded re-cross follows an unfilled IOC. What gets
# decided never changes -- only how sends happen. The amendment's
# ledger marks are the orders table's attempts / filled_attempt
# columns: a sent row with attempts >= 1 was sent under the amended
# execution; legacy rows carry 0.
AGGRESSION = 0.01
RECROSS_SUFFIX = "-r1"
# Resting orders (Kevin, 2026-12-14; replay in oil-limit-study/replay.py): a fast decision
# bids 1c under its signal price and rests 30 s instead of crossing IOC at ask + 1c.
REST_S = 30
REST_IMPROVE = 0.01

# Move gate + take the ask (Kevin, 2026-12-22; loss study model-studies/loss-anatomy, spec
# docs/superpowers/specs/2026-12-22-move-gate-take-ask.md): the paper edge sits in decisions made
# after the Hyperliquid perp moved >= 2 bp toward our side in the prior 10 s (live-eligible
# paper Dec 15+: +15.8c [+9.7, +21.9] n=162 vs +1.9c for the rest), and a bid resting 1c under
# the ask filled those only 31-43% of the time against 73-76% for the rest. So only gated
# decisions are sent, and they cross at the ask (IOC, +1c aggression inside the edge cap).
# Off since 2026-12-23 (Kevin): the gate's edge came from seconds the Kalshi feed lagged. On clean
# seconds gated +6.6c (n=149) vs not +6.8c (n=291), so it only cut trades. None = no gate.
MOVE_GATE_BP: float | None = None
TAKE_ASK = True
# Feed-lag guard (Kevin, 2026-12-23): the recorder got Kalshi frames up to ~8 s after Kalshi sent
# them in busy hours, so a fast decision's ask was seconds old. 22 of 29 gated IOCs missed and 6 of
# the 7 fills lost. A fast decision is sent only while the recorder's lag file is fresh and under this.
MAX_FEED_LAG_MS = 1000
LAG_FILE_STALE_S = 5

SENT_STATUSES = ("placed", "filled", "unfilled", "settled")


def _dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _utcnow() -> datetime:
    """The wall clock (a test seam): the send-time close-buffer check."""
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


# -- money ------------------------------------------------------------------

def taker_fee_usd(contracts: int, price: float) -> float:
    """Kalshi's taker fee for one order, rounded UP to the cent per
    order on the actual count: ceil(0.07 * C * P * (1 - P)). At one
    contract and a 40c price that is ceil(1.68c) = 2c (issue #590)."""
    if contracts <= 0 or price <= 0:
        return 0.0
    raw_cents = 0.07 * contracts * price * (1.0 - price) * 100.0
    return math.ceil(raw_cents - 1e-9) / 100.0


def size_contracts(balance_usd: float, ask: float, stage3_unlocked: bool) -> int:
    """Under a $45 balance, or until the 150-trade gate has passed: a $1 bet,
    floor($1 / ask) contracts, 1 to DOLLAR_BET_MAX (Kevin, 2026-12-14; was 1 contract).
    After that: a $2 bet, max(1, floor($2 / ask)); CEILING_PER_ORDER caps it."""
    if balance_usd < STAGE3_BALANCE or not stage3_unlocked:
        if ask <= 0:
            return 1
        return max(1, min(DOLLAR_BET_MAX, math.floor(DOLLAR_BET_USD / ask + 1e-9)))
    if ask <= 0:
        return 1
    return max(1, math.floor(STAGE3_BET_USD / ask + 1e-9))


def _env_ceiling(name: str, ceiling: float) -> float:
    """An env override may only lower a hard ceiling."""
    raw = os.getenv(name)
    if raw is None:
        return ceiling
    try:
        value = float(raw)
    except ValueError:
        return ceiling
    return min(ceiling, value) if value > 0 else ceiling


def max_per_order() -> int:
    return int(_env_ceiling("KALSHI_LIVE_MAX_CONTRACTS_PER_ORDER",
                            CEILING_PER_ORDER))


def max_contracts_per_day(limit_usd: float = CEILING_PER_DAY_NOTIONAL_USD) -> int:
    """Scales with the spend limit: 100 contracts at $25 (4 per dollar)."""
    return int(_env_ceiling("KALSHI_LIVE_MAX_CONTRACTS_PER_DAY",
                            CEILING_PER_DAY_CONTRACTS * limit_usd / CEILING_PER_DAY_NOTIONAL_USD))


def max_notional_per_day_usd(limit_usd: float = CEILING_PER_DAY_NOTIONAL_USD) -> float:
    return _env_ceiling("KALSHI_LIVE_MAX_NOTIONAL_PER_DAY_USD", limit_usd)


# Kevin, 2026-12-15: the daily spend limit steps up $5 after each profitable ET session
# and down $5 after each losing one, between $25 and $100, so a good run grows it
# without a runaway week. Derived from settled history: no stored state.
SPEND_RAMP_FROM = date(2026, 12, 16)
SPEND_RAMP_STEP_USD = 5.00
SPEND_RAMP_MAX_USD = 150.00
# Kevin, 2026-12-15: the trading day runs 18:00 ET to 18:00 ET (Kalshi's evening
# open), so evenings get a fresh limit instead of what the day left over. It is
# named by the date it ends on.
SESSION_START_HOUR = 18


def session_of(at: datetime) -> date:
    """The trading day an instant belongs to: 18:00 ET starts the next date's session."""
    return (at.astimezone(ET) + timedelta(hours=24 - SESSION_START_HOUR)).date()


def block_start(now: datetime) -> datetime:
    """Start of the 6-hour ET block (00, 06, 12, 18) an instant falls in."""
    et = now.astimezone(ET)
    return et.replace(hour=et.hour // BLOCK_HOURS * BLOCK_HOURS, minute=0, second=0, microsecond=0)


def session_start(now: datetime) -> datetime:
    """18:00 ET on the evening the current trading day began."""
    d = session_of(now) - timedelta(days=1)
    return datetime(d.year, d.month, d.day, SESSION_START_HOUR, tzinfo=ET)


def daily_spend_limit(rows: list[dict], today: date) -> float:
    """The day's spend ceiling from the lane's settled P&L on earlier sessions."""
    by_day: dict[date, float] = {}
    for r in rows:
        if r.get("lane") != LANE or r["status"] != "settled":
            continue
        day = session_of(_dt(r.get("settled_at") or r["window_close"]))
        if SPEND_RAMP_FROM <= day < today:
            by_day[day] = by_day.get(day, 0.0) + float(r.get("pnl") or 0)
    limit = CEILING_PER_DAY_NOTIONAL_USD
    for day in sorted(by_day):
        step = SPEND_RAMP_STEP_USD if by_day[day] > 0 else -SPEND_RAMP_STEP_USD if by_day[day] < 0 else 0
        limit = min(SPEND_RAMP_MAX_USD, max(CEILING_PER_DAY_NOTIONAL_USD, limit + step))
    return limit


def max_slippage() -> float:
    """The most the live ask may sit above the frozen quote before the
    cross is refused (the pilot's fixed 3c term)."""
    return _env_ceiling("KALSHI_LIVE_MAX_SLIPPAGE", CEILING_SLIPPAGE)


# Kevin, 2026-12-07 (docs/superpowers/specs/2026-12-05-live-pilot-side50-amendment.md):
# at send time the lane buys while the edge at the live ask is still
# positive after the fee, with no cap on how far the price moved since
# the freeze. The edge itself is the ceiling: a send never pays more
# than the price where the model's edge reaches zero.
SEND_MIN_EDGE = 0.0


def side_prob(model_prob: Any, side: str) -> float | None:
    """The model's chance for the side bought."""
    if model_prob is None:
        return None
    p = float(model_prob)
    return p if side == "yes" else 1.0 - p


def send_edge(p_side: float, price: float) -> float:
    """The edge a send actually gets: the model's chance for the side,
    minus the price, minus Kalshi's fee as charged (rounded up to the
    cent on one contract). The side's own ask, never the other side's bid."""
    return p_side - price - taker_fee_usd(1, price)


def max_price(p_side: float) -> float:
    """The highest whole-cent price that still leaves an edge above
    SEND_MIN_EDGE after the taker fee (0.0 when none does)."""
    c = math.floor(p_side * 100 + 1e-9) / 100
    while c > 0 and send_edge(p_side, c) <= SEND_MIN_EDGE + 1e-9:
        c = round(c - 0.01, 2)
    return max(c, 0.0)


def limit_price(ask: float, p_side: float) -> float:
    """The send limit: the live ask + 1c, never above max_price. Kalshi
    matches at the resting price, so the extra cent costs nothing when
    the book holds; it only rescues a 1c uptick race."""
    return min(round(ask + AGGRESSION, 2), max_price(p_side))


def worst_payable(row: dict) -> float:
    """Per-contract cost a row counts against the daily and window caps
    across passes: its actual fill price once known, else the most any
    send can pay (max_price at its model chance), never the ask
    (CodeRabbit on PR #620). A row with no model chance falls back to
    frozen + the old slippage term."""
    if row.get("fill_price") is not None:
        return float(row["fill_price"])
    ps = side_prob(row.get("model_prob"), row.get("side") or "yes")
    if ps is None:
        return float(row.get("frozen_quote") or 0) + max_slippage()
    return max_price(ps)


def committed(r: dict) -> int:
    """Contracts a row counts against the daily ceilings. Every claimed row
    counts (skips claim 0): a failed or pending claim may have been
    accepted with its response lost. Resolved rows count what filled: an
    unfilled order spent nothing (Kevin, 2026-12-15 -- misses had used up
    the $25 and skipped 23 signals)."""
    key = "contracts_filled" if r["status"] in ("unfilled", "settled") else "contracts_requested"
    return int(r.get(key) or 0)


def spend_today(todays: list[dict]) -> tuple[int, float]:
    """(contracts, dollars) today's rows hold against the daily ceilings."""
    return (sum(committed(r) for r in todays),
            sum(committed(r) * worst_payable(r) for r in todays))


# -- reads / writes -----------------------------------------------------------

def _select(supa, table: str, filters: dict, order: str | None = None,
            desc: bool = False, limit: int = 1000) -> list[dict]:
    query = supa.table(table).select("*")
    for col, val in filters.items():
        query = query.eq(col, val)
    if order:
        query = query.order(order, desc=desc)
    return query.limit(limit).execute().data or []


def _select_all(supa, table: str, page: int = 1000,
                filters: dict | None = None) -> list[dict]:
    """Every row, newest id first, keyset-paged on id (a capped read
    would drop the oldest rows from totals and gate counts; an offset
    page would repeat or skip a row inserted between pages)."""
    out: list[dict] = []
    while True:
        query = supa.table(table).select("*")
        for col, val in (filters or {}).items():
            query = query.eq(col, val)
        query = query.order("id", desc=True)
        if out:
            query = query.lt("id", out[-1]["id"])
        got = query.limit(page).execute().data or []
        out.extend(got)
        if len(got) < page:
            return out


def _update(supa, row: dict, patch: dict) -> None:
    (supa.table(ORDERS).update(patch).eq("id", row["id"]).execute())


def _balance_usd(portfolio) -> tuple[float, dict[int, float], float] | None:
    """(account total, cash per exchange index). Kalshi splits cash by
    exchange (balance_breakdown); an order is paid only from its market's
    exchange, so the total can read $13 while the oil exchange holds 2c
    (Dec 7-8, 2026: every crossable order refused insufficient_balance)."""
    try:
        got = portfolio.get_balance()
    except Exception:  # noqa: BLE001 -- a dead read is a skip, not a crash
        return None
    if not got or got.get("balance") is None:
        return None
    by_exchange: dict[int, float] = {}
    for b in got.get("balance_breakdown") or []:
        try:
            by_exchange[int(b["exchange_index"])] = float(b["balance"])
        except (KeyError, TypeError, ValueError):
            continue
    positions = float(got.get("portfolio_value") or 0) / 100.0  # open positions at market
    return float(got["balance"]) / 100.0, by_exchange, positions


VALUE_HISTORY_MAX = 20000
# Points older than this keep only the last value in each 15-minute window: every
# window's settled trades still show as a step, but a week no longer fills the cap
# (Kevin, 2026-12-15: 4,598 of 5,000 points in the first week).
VALUE_THIN_AFTER = timedelta(days=2)
VALUE_THIN_BUCKET_S = 15 * 60
VALUE_HEARTBEAT = timedelta(hours=1)


def _value_history(state: dict, value: float, now: datetime) -> list[dict] | None:
    """The account value (cash + open positions) history with this read
    appended, or None when nothing new: a point when the value moves by a
    cent, else one an hour so a flat account still draws to now."""
    hist = list((state.get("value_history") or {}).get("points") or [])
    if hist and abs(hist[-1]["usd"] - value) < 0.005 and \
            now - _dt(hist[-1]["at"]) < VALUE_HEARTBEAT:
        return None
    hist.append({"at": _iso(now), "usd": round(value, 2)})
    cutoff = now - VALUE_THIN_AFTER
    old = {}
    for p in hist:
        t = _dt(p["at"])
        if t < cutoff:
            old[int(t.timestamp()) // VALUE_THIN_BUCKET_S] = p  # last point in the window wins
    recent = [p for p in hist if _dt(p["at"]) >= cutoff]
    return (list(old.values()) + recent)[-VALUE_HISTORY_MAX:]


def _exchange_balance(portfolio, ticker: str, total: float,
                      by_exchange: dict[int, float]) -> float:
    """Cash on the ticker's exchange. Without a breakdown it is the total
    (the old single-balance account); with one, an unreadable market
    index reads 0 -- spendable cash is never guessed upward."""
    if not by_exchange:
        return total
    try:
        market = (portfolio.get_market_data(ticker) or {}).get("market") or {}
        return by_exchange.get(int(market["exchange_index"]), 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


# -- lane state (halts and gates persist; they are never auto-lifted) ---------

def _get_state(supa) -> dict[str, Any]:
    """Raises on a failed read: an unread halt must never read as 'not
    halted'. Callers decide (run_once places nothing)."""
    rows = _select(supa, STATE_TABLE, {})
    return {r["key"]: (r.get("value") or {}) for r in rows}


def _set_state(supa, state: dict, values: dict[str, dict]) -> None:
    """Every key in ONE upsert: a gate result and its halt (or unlock)
    land together or not at all. A failed write leaves the gate
    unrecorded, so the next pass re-evaluates it."""
    state.update(values)
    at = _iso(datetime.now(timezone.utc))
    try:
        (supa.table(STATE_TABLE)
         .upsert([{"key": k, "value": v, "updated_at": at}
                  for k, v in values.items()], on_conflict="key")
         .execute())
    except Exception:  # noqa: BLE001 -- the in-memory copy still guards this pass
        pass


def _halt_value(reason: str, now: datetime) -> dict:
    return {"halted": True, "reason": reason, "at": _iso(now)}


def rolling_loss(rows: list[dict], now: datetime, since: datetime | None = None) -> float:
    """Net settled loss (positive = lost) over the last ROLLING_HOURS, from `since` if later."""
    lo = max(now - timedelta(hours=ROLLING_HOURS), since or datetime.min.replace(tzinfo=timezone.utc))
    return -sum(float(r.get("pnl") or 0) for r in rows if r["status"] == "settled"
                and _dt(r.get("settled_at") or r["window_close"]) >= lo)


def _rolling_stop(supa, state: dict, rows: list[dict], now: datetime, summary: dict) -> bool:
    halt = state.get("halt") or {}
    since = _dt(halt["at"]) if halt.get("reason") == "resumed_by_kevin" and halt.get("at") else None
    loss = rolling_loss(rows, now, since)
    summary["rolling_loss"] = round(loss, 2)
    day = now.astimezone(ET).date().isoformat()
    if loss >= ROLLING_STOP_USD:
        _halt(supa, state, "rolling_loss", now)
        summary["halted"] = "rolling_loss"
        _alert(supa, target=f"rolling-stop:{_iso(now)}", event="rolling_stop",
               title="Kalshi live pilot HALTED: 3-day loss stop",
               body=(f"Net settled live losses over the last {ROLLING_HOURS} h reached ${loss:.2f} "
                     f"(stop: ${ROLLING_STOP_USD:.2f}). The lane is halted until Kevin turns "
                     "Auto-trading back on. Real money account."),
               evidence={"rolling_loss": round(loss, 2)}, push=True)
        return True
    if loss >= ROLLING_WARN_USD:
        _alert(supa, target=f"rolling-warn:{day}", event="rolling_warn",
               title="Kalshi live pilot: down $3+ over 3 days",
               body=(f"Net settled live losses over the last {ROLLING_HOURS} h are ${loss:.2f}. "
                     f"The lane halts at ${ROLLING_STOP_USD:.2f}. Real money account."),
               evidence={"rolling_loss": round(loss, 2)}, push=True)
    return False


def _halt(supa, state: dict, reason: str, now: datetime) -> None:
    _set_state(supa, state, {"halt": _halt_value(reason, now)})


def set_trading(supa, enabled: bool, now: datetime) -> dict:
    """Kevin's on/off switch (the site's toggle, 2026-11-30): writes the same
    persisted halt the stops write, so off stops new buys on the next pass
    while open positions still reconcile and settle. On clears any halt,
    including a stop's: re-enabling is Kevin's call, made on purpose. Raises
    on a failed write -- the switch must never report a state it didn't set."""
    value = (_halt_value("paused_by_kevin", now) if not enabled
             else {"halted": False, "reason": "resumed_by_kevin", "at": _iso(now)})
    (supa.table(STATE_TABLE)
     .upsert([{"key": "halt", "value": value, "updated_at": _iso(now)}], on_conflict="key")
     .execute())
    return value


# -- alerts -------------------------------------------------------------------

def _alert(supa, *, target: str, event: str, title: str, body: str,
           evidence: dict[str, Any] | None = None, push: bool = False) -> bool:
    """One pending watcher_alerts row (kind kalshi_live), deduplicated
    on (target, event) across all rows ever written -- the demo lane's
    outbox pattern: an event is announced once, however many passes
    observe it. Fail-soft: a missed alert never breaks the pass."""
    try:
        rows = (supa.table(ALERTS_TABLE).select("id,evidence")
                .eq("kind", ALERT_KIND).execute().data) or []
        for r in rows:
            ev = r.get("evidence") or {}
            if ev.get("target") == target and ev.get("event") == event:
                return False
        ev = dict(evidence or {})
        ev.update({"target": target, "event": event, "lane": LANE})
        supa.table(ALERTS_TABLE).insert({
            "kind": ALERT_KIND, "watch_id": None, "family": "kalshi_live",
            "title": title, "body": body, "evidence": ev,
            "status": "pending",
        }).execute()
        if push:  # straight to Telegram too, once per event; no-op until the bot keys are set
            health_alerts.send_alert(f"{title}\n{body}")
        return True
    except Exception:  # noqa: BLE001
        return False


# -- the raw decisions ---------------------------------------------------------

# Kevin, 2026-11-24 (prereg amendment, issue #590): no new live buys on
# natural gas. The model reads the Hyperliquid perp but Kalshi settles on
# Pyth, and since Nov 10 gas lost 22 trades the perp said it won (1 the
# other way). Open gas rows still settle; lift this when the basis is fixed.
# Kevin, 2026-12-28: silver NO paused live until the Jan 5 review. It went +10c (n=32) Dec 11-16
# to -11.7c +/-5.5 (n=58) Dec 17-23, the clearest leak. The recorder shadows still record it.
# Kevin, 2026-12-28 ("Brent YES only"): gold and WTI paused live too. On clean paper (1 s ask, after fee)
# every gold and WTI rule went from positive Dec 1-16 to negative Dec 17-27; only Brent YES held.
PAUSED_SERIES = frozenset({"KXNATGAS15M", "KXSILVER15M", "KXGOLD15M", "KXWTI15M"})
# Kevin, 2026-12-10: YES side only live; NO stays on paper (live NO fills won 5 of 24
# Dec 8-10 under side50). Superseded 2026-12-12 by SCHEDULE below, which picks the side
# per time of day; kept empty so the schedule alone decides.
PAUSED_SIDES: frozenset = frozenset()

# Kevin, 2026-12-12 ("go live with the best model per time of day"; spec
# docs/superpowers/specs/2026-12-12-live-time-of-day-schedule.md): one rule and one
# side per block of the ET day, the single best at live prices (1 s after the
# decision) over Nov 30-Dec 11, scored leave-one-day-out: +10.2c a trade over 177
# trades. The recorder publishes both rules' decisions; a decision is sent only when
# its rule and side own the block its decision time falls in.
SCHEDULE = (  # (start hour ET, end hour ET, rule, side)
    (0, 6, "trend", "yes"),
    (6, 12, "trend", "no"),
    (12, 18, "side50", "no"),
    (18, 24, "side50", "yes"),
)
TICK_DIR = os.environ.get("TICK_DIR", "/cache/ticks")
SCHEDULE_FILES = {"trend": os.path.join(TICK_DIR, "trend_live.json"),
                  "side50": os.path.join(TICK_DIR, "side50_live.json")}
FAST_FILE = SCHEDULE_FILES["trend"]   # kept for older references


def scheduled(at: datetime) -> tuple[str, str]:
    """The (rule, side) that owns the ET block `at` falls in."""
    h = at.astimezone(ET).hour
    return next((rule, side) for lo, hi, rule, side in SCHEDULE if lo <= h < hi)


# Kevin, 2026-12-28: 3 s, was 15 s. Kalshi catches up to Hyperliquid within 1-2 s, and fills sent
# more than 4 s after the decision lost all month (Dec 1-16 -2.4c n=38 vs +8.7c under 1.5 s).
# Paired with the cron loop running ~55 min instead of 45 s, so there's no per-minute restart gap.
FAST_FRESHNESS = timedelta(seconds=3)
# The recorder also decides natgas, gold, silver and copper (paper shadow, 2026-12-12). The live
# lane trades this allow-list only; a KXCOPPER15M row in a decision file is never sent.
OIL_SERIES = frozenset({"KXWTI15M", "KXBRENT15M"})
# Kevin, 2026-12-14: gold and silver NO live, from either live-price rule, at any hour the
# recorder decides (it skips the halt). Old metals rule's paper NO, Nov 9-Dec 14: gold+silver
# +9.4c a trade (n=201, +-6.2, 26 days); YES lost on all three metals; copper NO +1.7c, left out.
METALS_NO_SERIES = frozenset({"KXGOLD15M", "KXSILVER15M"})
# Kevin, 2026-12-18: WTI YES only, from either rule at any hour, as metals NO. Live-price shadow
# Dec 7-18, first decision per window at the 1 s ask: WTI YES +14.5c [+3, +26] (n=138) vs NO
# +5.0c [-4, +14] (n=239). Brent stays on the time-of-day schedule.
# Kevin, 2026-12-28: Brent YES joins it, from either rule at any hour (no time-of-day block held up
# beyond chance). Clean paper Dec 1-16 -> Dec 17-27: side50 YES +9.5c -> +3.9c, trend YES +7.4c -> +14.8c.
YES_ANY_RULE_SERIES = frozenset({"KXWTI15M", "KXBRENT15M"})
LIVE_SERIES = OIL_SERIES | METALS_NO_SERIES
# Kevin, 2026-12-23: no gold 12-18 ET. Lost live (-11c, n=14) and on clean shadow seconds (-42c, n=16).
GOLD_OFF_HOURS_ET = range(12, 18)
# Kevin, 2026-12-28: Brent NO paused live (both rules: trend NO 06-12 ET, side50 NO 12-18 ET).
# Since Dec 1, side50 NO -18.4c (n=23) and trend NO -13.5c (n=20). Brent YES still trades.
PAUSED_SERIES_SIDES = frozenset({("KXBRENT15M", "no")})


def wanted(series: str, rule_name: str, side: str, decided: datetime) -> bool:
    """Metals: NO from either rule. WTI and Brent: YES from either rule. PAUSED_SERIES still wins upstream."""
    if (series, side) in PAUSED_SERIES_SIDES:
        return False
    if series == "KXGOLD15M" and decided.astimezone(ET).hour in GOLD_OFF_HOURS_ET:
        return False
    if series in METALS_NO_SERIES:
        return side == "no"
    if series in YES_ANY_RULE_SERIES:
        return side == "yes"
    return scheduled(decided) == (rule_name, side)


def window_key(series: str, close_time: str) -> tuple[str, bool]:
    """The window cap's bucket: oil (WTI and Brent are nearly one bet) and metals apart."""
    return close_time, series in METALS_NO_SERIES


def feed_lag_reason(now: datetime, path: str | None = None) -> str | None:
    """None when the recorder's Kalshi feed is current, else why not. Missing, unreadable,
    old or unknown (a dropped socket) all count as lagged: nothing is sent on a guess."""
    import json
    try:
        with open(path or os.path.join(TICK_DIR, "kalshi_lag.json")) as fh:
            got = json.load(fh)
        written = datetime.fromtimestamp(int(got["written_ns"]) / 1e9, timezone.utc)
        lag = got.get("lag_ms")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "feed_lag_unknown"
    if abs((now - written).total_seconds()) > LAG_FILE_STALE_S or lag is None:
        return "feed_lag_unknown"
    return "feed_lag" if float(lag) > MAX_FEED_LAG_MS else None


def fast_open_decisions(supa, now: datetime, paths: dict[str, str] | None = None) -> list[dict]:
    """The recorder's open live-price decisions, fresh ones only, kept only when
    their rule and side own the schedule block of their decision time. An
    unreadable file is no decisions: nothing is ever sent on a guess."""
    import json
    out = []
    for rule_name, path in (paths or SCHEDULE_FILES).items():
        try:
            with open(path) as fh:
                rows = json.load(fh).get("decisions") or []
        except (OSError, ValueError, AttributeError):
            continue
        for d in rows:
            try:
                decided = datetime.fromtimestamp(int(d["decided_ns"]) / 1e9, timezone.utc)
                if not timedelta(0) <= now - decided <= FAST_FRESHNESS:
                    continue
                if not wanted(d["series"], rule_name, d["side"], decided):
                    continue
                out.append({"series": d["series"], "target": f"kalshi:{d['ticker']}",
                            "ticker": d["ticker"], "side": d["side"], "cost": float(d["cost"]),
                            "model_prob": round(float(d["p"]), 5),
                            "frozen_at": _iso(decided), "close_time": d["close_time"],
                            "fast": True, "rule": rule_name, "hl_10s_bp": d.get("hl_10s_bp")})
            except (KeyError, TypeError, ValueError):
                continue
    out.sort(key=lambda d: d["frozen_at"])
    seen: set[str] = set()   # both rules can decide one metals ticker: the earlier one bets
    keep = []
    for d in out:
        if d["series"] in LIVE_SERIES and d["series"] not in PAUSED_SERIES \
                and d["side"] not in PAUSED_SIDES and d["ticker"] not in seen:
            seen.add(d["ticker"])
            keep.append(d)
    return keep


def raw_open_decisions(supa, now: datetime, *, side50: bool = True) -> list[dict]:
    """The RAW rule's buys for windows still open, from the same
    first-frozen reads the paper record uses: rule.pick (the gross
    10-point bar) at the frozen quotes, the halt excluded. Read-only.
    A window with no frozen read yet is not a decision and is omitted."""
    out: list[dict] = []
    lo, hi = now + CANCEL_BUFFER, now + timedelta(minutes=15)
    for name, version, _label in rule.SERIES:
        series = fifteen_tracking._BY_NAME[name]["series"]
        if series in PAUSED_SERIES:
            continue
        targets = [t for t in fifteen_tracking.fetch_targets(supa, name, lo, hi)
                   if _dt(t["cutoff_at"]) > lo]
        if not targets:
            continue
        first = fifteen_tracking._first_forecasts(
            supa, name, version, [t["target"] for t in targets])
        for t in targets:
            frozen = first.get(t["target"])
            if frozen is None:
                continue
            if rule.in_halt(frozen["frozen_at"]):
                continue
            pay = frozen.get("payload") or {}
            p = float(frozen["probability"])
            if side50:
                choice = rule.pick_net(p, yes_ask=pay.get("yes_ask"),
                                       yes_bid=pay.get("yes_bid"))
                if choice is None:
                    continue
                side, cost, _edge = choice
                if (p if side == "yes" else 1.0 - p) < MIN_SIDE_PROB:
                    continue
            else:  # the raw gross-bar rule, for the confirm shadow's prereg
                choice = rule.pick(p, yes_ask=pay.get("yes_ask"),
                                   yes_bid=pay.get("yes_bid"))
                if choice is None:
                    continue
                side, cost = choice
            out.append({
                "series": series, "target": t["target"],
                "ticker": ticker_of(t["target"]),
                "side": side, "cost": cost,
                "model_prob": round(float(frozen["probability"]), 5),
                "frozen_at": frozen["frozen_at"],
                "close_time": _iso(_dt(t["cutoff_at"])),
            })
    return out


def _live_cross_raw(portfolio, ticker: str, side: str,
                    model_prob: Any) -> tuple[float, float] | None:
    """(live ask, edge there after the taker fee) for the chosen side,
    from the live book -- the side50 amendment's after-fee bar, so the
    send-time check is the same bar as the decision. None when the book
    or the probability cannot be read."""
    if model_prob is None:
        return None
    try:
        got = portfolio.get_market_data(ticker)
    except Exception:  # noqa: BLE001 -- an unread book is a skip, not a crash
        return None
    market = (got or {}).get("market") if got else None
    if not market:
        return None
    quotes = quote_cents(market)

    def dollars(key: str) -> float | None:
        cents = quotes.get(key)
        return None if cents is None else cents / 100.0

    yes_ask, yes_bid = dollars("yes_ask"), dollars("yes_bid")
    if yes_ask is None or yes_bid is None or not 0.02 < yes_bid <= yes_ask < 0.98:
        return None
    p = float(model_prob)
    if side == "yes":
        return yes_ask, p - yes_ask - rule.fee(yes_ask)
    no_ask = dollars("no_ask")
    if no_ask is None:
        return None
    return no_ask, yes_bid - p - rule.fee(no_ask)


def _fill_count(order: dict) -> int:
    try:
        return int(float(order.get("fill_count")))
    except (TypeError, ValueError):
        return 0


def _recross_quote(portfolio, d: dict) -> tuple[float, float] | None:
    """Whether the 2026-11-25 amendment's one bounded re-cross may
    send, and at what: (fresh ask, limit) when the window is still
    outside the close buffer, the edge still clears the raw bar at the
    fresh ask, and the fresh ask sits inside the same slippage cap
    (the cap does not move) -- else None. The close buffer is checked
    before the book read and again after it (CodeRabbit on PR #620):
    a slow read must not let the send land inside the buffer. The send
    itself stays with the caller, which persists the re-cross identity
    on the row before it goes out."""
    if _utcnow() >= _dt(d["close_time"]) - CANCEL_BUFFER:
        return None
    cross = _live_cross_raw(portfolio, d["ticker"], d["side"],
                            d.get("model_prob"))
    if cross is None:
        return None
    price, _ = cross
    if send_edge(side_prob(d["model_prob"], d["side"]), price) <= SEND_MIN_EDGE + 1e-9:
        return None
    if _utcnow() >= _dt(d["close_time"]) - CANCEL_BUFFER:
        return None
    return price, limit_price(price, side_prob(d["model_prob"], d["side"]))


class _ProdBook:
    """The cross surface over one production market read (the demo
    lane's adapter, same shape): get_market_data is a pure function of
    the frozen read, and the reader behind it can only GET."""

    def __init__(self, market: dict):
        self._market = market

    def get_market_data(self, ticker: str) -> dict:
        return {"market": self._market}


def _observe_prod_live(supa, d: dict, base_row: dict, contracts: int,
                       prod_keys: set, summary: dict) -> None:
    """The would-have-filled record for one live-lane decision, on all
    three series (issue #590, build item 4): what the production book
    would have done with the same decision under the live lane's own
    raw cross, recorded into kalshi_prod_paper_fills under the lane's
    stamp so the paired comparison exists on every series. Observation
    only; fail-soft, exactly like the demo lane's observer."""
    key = (d["series"], d["target"], LANE)
    if prod_keys is None or key in prod_keys:
        return
    try:
        market = kalshi_prod_book.read_market(base_row["ticker"])
        if market is None:
            return
        quotes = quote_cents(market)
        if all(v is None for v in quotes.values()):
            return

        def dollars(field: str) -> float | None:
            cents = quotes.get(field)
            return None if cents is None else cents / 100.0

        row: dict[str, Any] = {
            "series": d["series"], "target": d["target"],
            "gate_version": LANE, "ticker": base_row["ticker"],
            "side": d["side"], "model_prob": d.get("model_prob"),
            "frozen_quote": base_row.get("frozen_quote"),
            "prod_yes_bid": dollars("yes_bid"),
            "prod_yes_ask": dollars("yes_ask"),
            "prod_no_bid": dollars("no_bid"),
            "prod_no_ask": dollars("no_ask"),
            "ask_size": None, "would_price": None, "contracts": None,
            "status": "no_cross",
            "window_close": base_row["window_close"],
        }
        cross = _live_cross_raw(_ProdBook(market), base_row["ticker"],
                                d["side"], d.get("model_prob"))
        if cross is not None:
            price, edge = cross
            row["would_price"] = price
            row["contracts"] = contracts
            frozen = base_row.get("frozen_quote")
            if edge < rule.MIN_EDGE - 1e-9:
                row["status"] = "no_edge_at_ask"
            elif frozen is not None and price - float(frozen) > max_slippage():
                row["status"] = "slippage_cap"
            else:
                size = kalshi_prod_book.read_ask_size(
                    base_row["ticker"], d["side"], price)
                if size is None:
                    return  # unmeasured depth is not an observation
                row["ask_size"] = size
                row["status"] = "thin" if size < contracts else "would_fill"
        supa.table(PROD_FILLS).insert(row).execute()
        prod_keys.add(key)
        summary["prod_recorded"] += 1
    except Exception as exc:  # noqa: BLE001 -- observation never breaks the pass
        summary["errors"].append(f"prod observe {base_row['target']}: {exc}")


# -- market-confirms paper shadow (#619 follow-up, prereg 2026-12-01) ---------
# Kevin's Nov 30 question: buy only when the live ask has RISEN above the
# frozen quote (the market moved our way), at that ask. In-sample on 349
# RAW oil decisions: +3.6c/contract on the 224 that rose, low95 -1.4c --
# found after the fact, so forward paper only. Never places an order.
CONFIRM_VERSION = "confirm-shadow-v1"
CONFIRM_MAX_LAG = timedelta(seconds=60)    # in-sample read the ask ~30s-1min after freeze


def observe_confirm_shadow(supa, now: datetime, prod_keys: set | None,
                           summary: dict) -> None:
    """One read of the public production book per fresh RAW decision,
    recorded once under CONFIRM_VERSION: a 1-contract would_fill at the
    side's ask when it sits above the frozen quote, not_confirmed
    otherwise. Runs every pass, halted or not (it places nothing); the
    shared _settle_prod_fills settles the would_fill rows. Fail-soft."""
    if prod_keys is None:
        return
    try:
        # Its prereg is on the RAW rule's decisions: keep that population.
        decisions = raw_open_decisions(supa, now, side50=False)
    except Exception as exc:  # noqa: BLE001
        summary["errors"].append(f"confirm decisions: {exc}")
        return
    for d in decisions:
        key = (d["series"], d["target"], CONFIRM_VERSION)
        if (key in prod_keys or _dt(d["close_time"]) <= now + CANCEL_BUFFER
                or now - _dt(d["frozen_at"]) > CONFIRM_MAX_LAG):
            continue
        try:
            market = kalshi_prod_book.read_market(d["ticker"])
            if _utcnow() - _dt(d["frozen_at"]) > CONFIRM_MAX_LAG:
                continue  # the read itself landed past the prereg's 60s
            cross = market and _live_cross_raw(
                _ProdBook(market), d["ticker"], d["side"], d.get("model_prob"))
            if not cross:
                continue  # an unread book is no observation
            ask = cross[0]
            confirmed = ask > float(d["cost"]) + 1e-9
            supa.table(PROD_FILLS).insert({
                "series": d["series"], "target": d["target"],
                "gate_version": CONFIRM_VERSION, "ticker": d["ticker"],
                "side": d["side"], "model_prob": d.get("model_prob"),
                "frozen_quote": d["cost"], "would_price": ask,
                "contracts": 1 if confirmed else None,
                "status": "would_fill" if confirmed else "not_confirmed",
                "window_close": d["close_time"],
            }).execute()
            prod_keys.add(key)
            summary["confirm_recorded"] = summary.get("confirm_recorded", 0) + 1
        except Exception as exc:  # noqa: BLE001 -- observation never breaks the pass
            summary["errors"].append(f"confirm observe {d['target']}: {exc}")


def _band_cents(items: list[tuple[str, float]]) -> tuple[float | None, float | None]:
    """The anytime band on (ET day, $/contract) items, in cents; None until
    edge_stats.MIN_DAYS days."""
    from tradehub import edge_stats
    block = edge_stats.edge_block(edge_stats.cluster_stats(items), 1)
    return (block["band_lo"], block["band_hi"]) if block else (None, None)


def confirm_shadow(rows: list[dict]) -> dict:
    """Scoreboard for the market-confirms shadow. The verdict is the first
    end-of-day band to clear (edge_stats.first_verdict): terminal. It reads
    fills by window close up to the first unsettled one, so a late-settling
    early window can't reshuffle it. Band above +2c -> propose, under -> kill."""
    from tradehub import edge_stats
    mine = [r for r in rows if r.get("gate_version") == CONFIRM_VERSION]
    fills = sorted((r for r in mine if r["status"] == "would_fill"),
                   key=lambda r: _dt(r["window_close"]))
    settled = [r for r in fills if r.get("pnl") is not None]

    def items(part: list[dict]) -> list[tuple[str, float]]:
        return [(_dt(r["window_close"]).astimezone(ET).date().isoformat(), float(r["pnl"]))
                for r in part]

    ready = list(itertools.takewhile(lambda r: r.get("pnl") is not None, fills))
    got, at = edge_stats.first_verdict(items(ready))
    lo, hi = _band_cents(items(settled))
    net = sum(x for _d, x in items(settled)) / len(settled) * 100 if settled else None
    return {"version": CONFIRM_VERSION, "observed": len(mine),
            "confirmed": len(fills), "settled": len(settled),
            "wins": sum(1 for r in settled if float(r["pnl"]) > 0),
            "pnl_usd": round(sum(float(r["pnl"]) for r in settled), 2),
            "net_per_contract_cents": None if net is None else round(net, 2),
            "band_lo_cents": lo, "band_hi_cents": hi, "verdict_trades": at,
            "verdict": {"promote": "propose", "drop": "kill"}.get(got, "recording")}


# -- reconcile / settle ---------------------------------------------------------

def _fill_price_of(fill: dict, side: str) -> float | None:
    """A fill's price for the bought side, dollars. Current API fills
    carry fixed-point dollar strings per side; older shapes carried
    cents. Either reads; anything else is unmeasured."""
    for key in (f"{side}_price_dollars",):
        raw = fill.get(key)
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
    raw = fill.get(f"{side}_price")
    if raw is not None:
        try:
            return float(raw) / 100.0
        except (TypeError, ValueError):
            pass
    return None


def _fills_by_ticker(portfolio, rows: list[dict],
                     summary: dict) -> dict[str, dict | None]:
    """ticker -> (order_id -> aggregated fills) for the rows holding an
    order id: current fills first, historical ones when an order is not
    among them. None for a ticker whose search failed: reconciliation
    must not treat an unread book as unfilled."""
    out: dict[str, dict | None] = {}
    for ticker in {r["ticker"] for r in rows if r.get("kalshi_order_id")}:
        ids = {r["kalshi_order_id"] for r in rows
               if r["ticker"] == ticker and r.get("kalshi_order_id")}
        try:
            fills = list(portfolio.get_fills(ticker=ticker))
            provisional = any(_provisional(r) for r in rows
                              if r["ticker"] == ticker)
            # A provisional row reads both, so a split order is whole.
            if provisional or ids - {f.get("order_id") for f in fills}:
                fills += portfolio.get_historical_fills(ticker)
        except Exception as exc:  # noqa: BLE001
            summary["errors"].append(f"fills read {ticker}: {exc}")
            out[ticker] = None
            continue
        # A fill moving past the cutoff between reads appears once.
        unique = {f.get("fill_id") or f.get("trade_id") or id(f): f
                  for f in fills}
        out[ticker] = _aggregate_fills(unique.values())
    return out


def _aggregate_fills(fills) -> dict[str, dict]:
    """order_id -> {filled, price, fee} aggregated over fills."""
    out: dict[str, dict] = {}
    for f in fills:
        oid = f.get("order_id")
        if not oid:
            continue
        try:
            count = int(float(f.get("count") or f.get("count_fp") or 0))
        except (TypeError, ValueError):
            count = 0
        if count <= 0:
            continue
        agg = out.setdefault(oid, {"filled": 0, "cost": 0.0, "priced": 0,
                                   "fee": 0.0})
        agg["filled"] += count
        try:  # the exchange's fee; None once any fill lacks it
            agg["fee"] = round(agg["fee"] + float(f["fee_cost"]), 4)
        except (KeyError, TypeError, ValueError):
            agg["fee"] = None
        price = _fill_price_of(f, "yes")  # fills price the YES leg
        if price is not None:
            agg["cost"] += price * count
            agg["priced"] += count
    for agg in out.values():
        agg["price"] = (agg["cost"] / agg["priced"]
                        if agg["priced"] else None)
    return out


def _side_price(fill_agg_price: float | None, side: str) -> float | None:
    """The bought side's price from the YES-leg price."""
    if fill_agg_price is None:
        return None
    return fill_agg_price if side == "yes" else round(1.0 - fill_agg_price, 4)


def _executed(order: dict, side: str, filled: int,
              limit: float) -> tuple[float, float, str | None]:
    """(fill price, fee usd, flag) from the create response: V2's
    average_fill_price (YES-leg dollars) and average_fee_paid (per
    contract), else taker_fill_cost_dollars / taker_fees_dollars (order
    totals), else the legacy taker_fill_cost / taker_fees (cents). A price outside (0, limit] or a missing field falls
    back to the limit / the computed fee, flagged -- the limit is the
    worst an IOC buy can fill at."""
    flags = []
    try:
        if order.get("average_fill_price") is not None:
            price = _side_price(float(order["average_fill_price"]), side)
        elif order.get("taker_fill_cost_dollars") is not None:
            price = float(order["taker_fill_cost_dollars"]) / filled
        else:
            price = float(order["taker_fill_cost"]) / 100.0 / filled
    except (TypeError, ValueError, KeyError):
        price = None
    if price is None or not 0 < price <= limit + 1e-9:
        price = limit
        flags.append("fill_price_from_limit")
    try:
        if order.get("average_fee_paid") is not None:
            fee = round(float(order["average_fee_paid"]) * filled, 4)
        elif order.get("taker_fees_dollars") is not None:
            fee = float(order["taker_fees_dollars"])
        else:
            fee = float(order["taker_fees"]) / 100.0
    except (TypeError, ValueError, KeyError):
        fee = None
    if fee is None or not 0 <= fee <= filled * price:  # unit slip = bogus
        fee = taker_fee_usd(filled, price)
        flags.append("fee_estimated")
    return price, fee, ",".join(flags) or None


def _provisional(row: dict) -> set[str]:
    """The provisional-value flags a row still carries (see _executed)."""
    return {f for f in (row.get("last_error") or "").split(",")
            if f in ("fill_price_from_limit", "fee_estimated")}


def _resolve_adopted(order: dict, row: dict) -> dict:
    """Status / fill patch for an adopted order from its exchange record.
    Only a terminal record (executed or canceled) with a readable fill
    count resolves; anything else stays pending for the next pass."""
    if order.get("status") not in ("executed", "canceled"):
        return {}
    try:
        filled = int(float(order.get("fill_count",
                                     order.get("fill_count_fp"))))
    except (TypeError, ValueError):
        return {}
    if filled <= 0:
        return {"status": "unfilled", "contracts_filled": 0,
                "skip_reason": "ioc_unfilled"}
    frozen = float(row["frozen_quote"])
    ps = side_prob(row.get("model_prob"), row["side"])
    limit = (limit_price(float(row.get("live_ask") or frozen), ps) if ps is not None
             else round(float(row.get("live_ask") or frozen) + AGGRESSION, 2))
    price, fee, flag = _executed(order, row["side"], filled, limit)
    patch = {"status": "filled", "contracts_filled": filled,
             "filled_attempt": 2 if str(row.get("client_order_id") or "").endswith(
                 RECROSS_SUFFIX) else 1,
             "fill_price": price, "fee_usd": fee,
             "slippage": round(price - float(row["frozen_quote"]), 4)}
    if flag:
        patch["last_error"] = flag
    return patch


def _resolve_resting(supa, portfolio, rows: list[dict], now: datetime,
                     summary: dict) -> None:
    """Resting orders ('placed'): the exchange's order record settles each once it is
    terminal; one still resting past its expiry (plus a grace) is cancelled, so a bid
    never sits to the close if the exchange ignored the expiry."""
    for r in rows:
        if r["status"] != "placed" or not r.get("kalshi_order_id"):
            continue
        order = portfolio.get_order(r["kalshi_order_id"])
        if not order:
            continue
        if order.get("status") == "resting":
            if r.get("sent_at") and now >= _dt(r["sent_at"]) + timedelta(seconds=REST_S + 10):
                try:
                    portfolio.cancel_order(r["kalshi_order_id"])
                except Exception as exc:  # noqa: BLE001 -- retried next pass
                    summary["errors"].append(f"cancel {r['ticker']}: {exc}")
            continue
        if order.get("status") == "expired":  # an expiry reads as a cancel
            order = {**order, "status": "canceled"}
        patch = _resolve_adopted(order, r)
        if not patch:
            continue
        if patch["status"] == "unfilled":
            patch["skip_reason"] = "rest_unfilled"
            summary["unfilled"] += 1
        else:
            summary["filled"] += 1
            _alert(supa, target=r["target"], event="fill",
                   title=f"Kalshi live fill: {r['ticker']}",
                   body=(f"Resting bid filled: {patch['contracts_filled']} x {r['ticker']} "
                         f"({r['side']}) at {patch['fill_price']} against a signal "
                         f"{r['frozen_quote']}. Held to settlement. Real money account."),
                   evidence={"ticker": r["ticker"], "side": r["side"],
                             "filled": patch["contracts_filled"],
                             "fill_price": patch["fill_price"]})
        _update(supa, r, patch)
        r.update(patch)


def _reconcile(supa, portfolio, rows: list[dict], now: datetime,
               summary: dict) -> None:
    """Close out placed rows: adopt fill counts from the exchange's
    fills, settle rows whose window outcome has landed (live P&L net
    of the actual fee; the paper twin's P&L from the raw rule at the
    frozen quote, one contract), link the tracked decision row, and
    write off claims the exchange never took."""
    # Settled rows still carrying a provisional price or fee stay in
    # reconcile until the exchange fill corrects them (only a handful).
    open_rows = [r for r in rows
                 if r["status"] in ("pending", "placed", "filled")
                 or (r["status"] == "settled" and _provisional(r))]
    if not open_rows:
        return
    # Adoption: a claim whose create response was lost has no order id;
    # sweep the exchange's orders by client_order_id (resting, executed
    # and canceled views) and adopt what it holds before judging it.
    # Searched once per ticker: current orders, then historical ones for
    # claims not found there. Only a claim BOTH completed searches miss
    # is proven absent; a failed or incomplete search keeps it pending.
    absent: set[int] = set()
    by_ticker: dict[str, list[dict]] = {}
    for r in open_rows:
        if not r.get("kalshi_order_id"):
            by_ticker.setdefault(r["ticker"], []).append(r)
    for ticker, claims in by_ticker.items():
        try:
            found = {o.get("client_order_id"): o
                     for o in portfolio.get_orders(ticker=ticker)}
            if any(r.get("client_order_id") not in found for r in claims):
                for o in portfolio.get_historical_orders(ticker):
                    found.setdefault(o.get("client_order_id"), o)
        except Exception as exc:  # noqa: BLE001 -- adoption retries next pass
            summary["errors"].append(f"orders read {ticker}: {exc}")
            continue
        for r in claims:
            order = found.get(r.get("client_order_id"))
            if order and order.get("order_id"):
                patch = {"kalshi_order_id": order["order_id"],
                         **_resolve_adopted(order, r)}
                _update(supa, r, patch)
                r.update(patch)
            else:
                absent.add(id(r))
    _resolve_resting(supa, portfolio, open_rows, now, summary)
    fills = _fills_by_ticker(portfolio, open_rows, summary)
    settled_map = store.fetch_settlements(
        supa, [r["target"] for r in open_rows])
    for r in open_rows:
        patch: dict[str, Any] = {}
        closed = _dt(r["window_close"]) <= now
        if r["status"] == "pending" and closed and id(r) in absent:
            # A claim whose placement never landed and whose window has
            # closed: the exchange holds nothing under this key.
            if r.get("kalshi_order_id") is None:
                _update(supa, r, {"status": "failed",
                                  "skip_reason": "placement_interrupted"})
                r["status"] = "failed"
                summary["failed"] += 1
                _alert(supa, target=r["target"], event="placement_interrupted",
                       title=f"Kalshi live claim never placed: {r['ticker']}",
                       body=("The live lane claimed this decision but no "
                             "order reached the exchange before the window "
                             "closed, and no error was recorded. Nothing "
                             "was placed. Real money account."),
                       evidence={"ticker": r["ticker"], "side": r["side"]})
                continue
        if fills.get(r["ticker"]) is not None and r.get("kalshi_order_id"):
            agg = fills[r["ticker"]].get(r["kalshi_order_id"])
            if agg and _provisional(r) and agg["filled"] != int(
                    r.get("contracts_filled") or 0):
                agg = None  # incomplete fills never replace provisional values
            if agg:
                # The exchange's fills are authoritative: they correct a
                # provisional price or fee even when the count agrees.
                want: dict[str, Any] = {"contracts_filled": agg["filled"]}
                price = _side_price(agg["price"], r["side"])
                if price is not None:
                    want["fill_price"] = price
                    want["slippage"] = round(price - float(r["frozen_quote"]), 4)
                if agg["fee"] is not None:
                    want["fee_usd"] = agg["fee"]
                elif price is not None:
                    want["fee_usd"] = taker_fee_usd(agg["filled"], price)
                flags = _provisional(r)
                if flags:
                    if price is not None:
                        flags.discard("fill_price_from_limit")
                    if agg["fee"] is not None:
                        flags.discard("fee_estimated")
                    want["last_error"] = ",".join(sorted(flags)) or None
                patch.update({k: v for k, v in want.items() if r.get(k) != v})
                if (patch and r["status"] == "settled"
                        and r.get("outcome") is not None):
                    n = int(want["contracts_filled"])
                    p = float(want.get("fill_price") or r.get("fill_price"))
                    f = float(want.get("fee_usd", r.get("fee_usd")) or 0)
                    won = (int(r["outcome"]) == 1) == (r["side"] == "yes")
                    patch["pnl"] = round(n * ((1.0 if won else 0.0) - p) - f, 4)
                r.update(patch)
        filled = int(r.get("contracts_filled") or 0)
        if closed and filled > 0 and r["status"] != "settled":
            outcome = settled_map.get(r["target"])
            if outcome is None:
                if patch:
                    _update(supa, r, patch)
                continue
            price = float(r.get("fill_price") or r.get("live_ask")
                          or r["frozen_quote"])
            fee = float(r.get("fee_usd")
                        if r.get("fee_usd") is not None
                        else taker_fee_usd(filled, price))
            won = int(outcome) == 1 if r["side"] == "yes" else int(outcome) == 0
            pnl = round(filled * ((1.0 if won else 0.0) - price) - fee, 4)
            patch.update({
                "status": "settled", "outcome": int(outcome), "pnl": pnl,
                "fee_usd": fee,
                "paper_pnl": rule.pnl(r["side"], float(r["frozen_quote"]),
                                      int(outcome)),
                "settled_at": _iso(now),
            })
            if r.get("decision_id") is None:
                found = _select(supa, DECISIONS,
                                {"series": r["series"], "target": r["target"]},
                                limit=1)
                if found:
                    patch["decision_id"] = found[0]["id"]
            _update(supa, r, patch)
            r.update(patch)
            summary["settled"] += 1
        elif patch:
            _update(supa, r, patch)
            r.update(patch)


# -- the gates ------------------------------------------------------------------

def _per_contract_items(rows: list[dict]) -> list[tuple[tuple[str, str], float]]:
    """One (cluster, pnl-cents) item per filled contract of every
    settled row, clusters keyed by series + ET settlement day -- the
    house day-clustered estimator's input shape."""
    items: list[tuple[tuple[str, str], float]] = []
    for r in rows:
        filled = int(r.get("contracts_filled") or 0)
        if filled <= 0 or r.get("pnl") is None:
            continue
        day = _dt(r["window_close"]).astimezone(ET).date().isoformat()
        per = float(r["pnl"]) / filled * 100.0
        items.extend([((r["series"], day), per)] * filled)
    return items


def _gate_waits(rows: list[dict], summary: dict) -> bool:
    """A gate never judges provisional prices or fees: it waits a pass."""
    n = sum(1 for r in rows if _provisional(r))
    if n:
        summary["gate_waiting"] = f"provisional_rows={n}"
    return n > 0


def _evaluate_gates(supa, state: dict, rows: list[dict], now: datetime,
                    summary: dict) -> None:
    """The pilot's two automatic gates, evaluated each pass once their
    counts land. A tripped gate halts the lane; halts persist in the
    lane state and are never lifted automatically."""
    filled_rows = [r for r in rows if int(r.get("contracts_filled") or 0) > 0]
    sent = [r for r in rows if r["status"] in SENT_STATUSES]
    if ("gate1" not in state and len(filled_rows) >= GATE1_FILLS
            and not _gate_waits(filled_rows, summary)):
        slips = [(float(r.get("fill_price") or r.get("live_ask")
                        or r["frozen_quote"])
                  - float(r["frozen_quote"])) * 100.0
                 for r in filled_rows]
        mean_slip = sum(slips) / len(slips)
        fill_rate = len(filled_rows) / len(sent) if sent else None
        # Since the 2026-12-07 amendment the lane pays the moved price on
        # purpose, so slippage is reported here but no longer halts it.
        tripped = False
        values = {"gate1": {
            "result": "halt" if tripped else "pass",
            "mean_slippage_cents": round(mean_slip, 2),
            "fill_rate": None if fill_rate is None else round(fill_rate, 4),
            "fills": len(filled_rows), "at": _iso(now)}}
        if tripped:
            values["halt"] = _halt_value("execution_gate", now)
        _set_state(supa, state, values)
        _alert(supa, target="gate1", event="gate1_halt" if tripped else "gate1_pass",
               title=("Kalshi live pilot HALTED: execution gate"
                      if tripped else "Kalshi live pilot: execution gate passed"),
               body=(f"At {len(filled_rows)} live fills the mean fill price "
                     f"minus the frozen paper price is {mean_slip:+.2f}c "
                     f"(bar: +2.00c); fill rate "
                     f"{'n/a' if fill_rate is None else f'{fill_rate:.0%}'} "
                     f"over {len(sent)} orders sent. "
                     + ("The live lane is halted and stays halted until "
                        "Kevin re-enables it. Real money account."
                        if tripped else
                        "The pilot continues. Real money account.")),
               evidence={"mean_slippage_cents": round(mean_slip, 2),
                         "fill_rate": fill_rate, "fills": len(filled_rows)})
        summary["gate1"] = "halt" if tripped else "pass"

    settled = [r for r in rows if r["status"] == "settled"]
    if ("gate2" not in state and len(settled) >= GATE2_TRADES
            and not _gate_waits(settled, summary)):
        low = clustered_low95(_per_contract_items(settled))
        tripped = low is not None and low < 0
        values = {"gate2": {
            "result": "halt" if tripped else "pass",
            "low95_cents": None if low is None else round(low, 2),
            "settled": len(settled), "at": _iso(now)}}
        if tripped:
            values["halt"] = _halt_value("edge_gate", now)
        else:
            values["stage3"] = {"unlocked": True, "at": _iso(now)}
        _set_state(supa, state, values)
        _alert(supa, target="gate2", event="gate2_halt" if tripped else "gate2_pass",
               title=("Kalshi live pilot HALTED: edge gate"
                      if tripped else "Kalshi live pilot: edge gate passed"),
               body=(f"At {len(settled)} settled live trades the live net "
                     f"per contract (fee-netted, day-clustered) has low95 "
                     f"{'unmeasured' if low is None else f'{low:+.2f}c'} "
                     f"(bar: 0c). "
                     + ("The live lane is halted and stays halted until "
                        "Kevin re-enables it. Real money account."
                        if tripped else
                        "Stage-3 sizing is unlocked at a $45 balance. "
                        "Real money account.")),
               evidence={"low95_cents": low, "settled": len(settled)})
        summary["gate2"] = "halt" if tripped else "pass"


# -- the pass -------------------------------------------------------------------

def _stage_floor(supa, state: dict, balance: float, now: datetime, summary: dict) -> bool:
    """Stage 0 (docs/superpowers/specs/2026-12-11-live-lane-stage0.md): the first
    pass that can size by percent (stage 3 unlocked, balance at $45+) records the
    stage-start balance; from then on a balance under 80% of it halts the lane
    (sticky, Kevin re-enables). Measured from the stage start, not the peak: a
    peak stop trips most months even with a real edge. True when it halted."""
    stage = state.get("stage3") or {}
    if not stage.get("unlocked"):
        return False
    start = stage.get("start_usd")
    halt = state.get("halt") or {}
    if (stage.get("floor_hit_at") and halt.get("reason") == "resumed_by_kevin"
            and _dt(halt["at"]) > _dt(stage["floor_hit_at"])):
        # Kevin re-enabled after a stage-floor halt: a new stage starts here.
        stage = {k: v for k, v in stage.items()
                 if k not in ("start_usd", "start_at", "floor_hit_at")}
        _set_state(supa, state, {"stage3": stage})
        start = None
    if start is None:
        if balance >= STAGE3_BALANCE:
            _set_state(supa, state, {"stage3": {**stage, "start_usd": round(balance, 2),
                                                "start_at": _iso(now)}})
        return False
    line = STAGE_FLOOR_PCT * float(start)
    if balance >= line:
        return False
    _set_state(supa, state, {"halt": _halt_value("stage_floor", now),
                             "stage3": {**stage, "floor_hit_at": _iso(now)}})
    summary["halted"] = "stage_floor"
    _alert(supa, target="stage-floor", event="stage_floor_halt",
           title="Kalshi live pilot HALTED: stage floor",
           body=(f"The live balance read ${balance:.2f}, under "
                 f"{STAGE_FLOOR_PCT:.0%} of the ${float(start):.2f} balance "
                 "percent sizing started at. The live lane is halted and "
                 "stays halted until Kevin re-enables it. Real money account."),
           evidence={"balance": balance, "stage_start": start})
    return True


def run_once(supa, portfolio, now: datetime) -> dict[str, Any]:
    """One live-lane pass: reconcile, evaluate the gates, then trade
    fresh raw buys. `portfolio` is a KalshiLivePortfolio (or a test
    fake with the same surface)."""
    t0 = time.monotonic()
    summary: dict[str, Any] = {
        "candidates": 0, "placed": 0, "filled": 0, "unfilled": 0,
        "recrossed": 0, "recross_filled": 0,
        "skipped_cap": 0, "skipped_no_depth": 0, "failed": 0,
        "settled": 0, "prod_recorded": 0, "prod_settled": 0, "errors": [],
    }
    try:
        portfolio.assert_live_host()
    except NotLiveHostError as exc:
        summary["refused"] = str(exc)
        return summary

    try:
        state = _get_state(supa)
    except Exception as exc:  # noqa: BLE001 -- unread halt = halt this pass
        session = session_of(now).isoformat()
        summary["halted"] = "state_unreadable"
        summary["errors"].append(f"state read: {exc}")
        _alert(supa, target=f"state-read:{session}", event="state_unreadable",
               title="Kalshi live pilot paused: lane state unreadable",
               body=("The live lane could not read kalshi_live_state, so a "
                     "persisted halt or gate cannot be ruled out. Nothing "
                     "is placed while the read fails. Real money account."),
               evidence={"error": str(exc)[:300]})
        return summary
    rows = _select_all(supa, ORDERS)
    try:
        prod_keys = {(r["series"], r["target"], r.get("gate_version"))
                     for r in _select(supa, PROD_FILLS, {},
                                      order="created_at", desc=True,
                                      limit=1000)}
    except Exception as exc:  # noqa: BLE001
        summary["errors"].append(f"prod keys: {exc}")
        prod_keys = None
    # Orders first (2026-12-08, Kevin): settling a just-closed window's rows
    # takes seconds of exchange calls, and a fresh decision waited behind it
    # (6.4 s on the 16:35 ET pair). A settle landing this pass is seen next pass.
    try:
        return _place(supa, portfolio, now, state, rows, summary, prod_keys, t0)
    finally:
        _settle(supa, portfolio, state, rows, now, summary, prod_keys)


def _settle(supa, portfolio, state, rows, now, summary, prod_keys) -> None:
    """The pass's bookkeeping, run after the sends: reconcile live rows,
    evaluate the gates on them (a halt takes hold from the next pass),
    settle the production-book observers, observe the confirm shadow."""
    _reconcile(supa, portfolio, rows, now, summary)
    _evaluate_gates(supa, state, [r for r in rows if r.get("lane") == LANE],
                    now, summary)
    # The production-book settle is shared with the demo lane's
    # observer rows; fail-soft, observation never breaks the pass.
    try:
        from tradehub import kalshi_demo
        # The decisions for exactly the pending observations, any series.
        targets = sorted({r["target"]
                          for r in kalshi_demo._unsettled_would_fills(supa)})
        tracked: dict[str, dict] = {}
        for i in range(0, len(targets), 200):
            tracked.update({d["target"]: d for d in (
                supa.table(DECISIONS).select("*")
                .in_("target", targets[i:i + 200]).execute().data or [])})
        kalshi_demo._settle_prod_fills(supa, tracked, now, summary)
    except Exception as exc:  # noqa: BLE001
        summary["errors"].append(f"prod settle: {exc}")
    observe_confirm_shadow(supa, now, prod_keys, summary)


def _place(supa, portfolio, now, state, rows, summary, prod_keys, t0) -> dict[str, Any]:
    """The pass's sends: halt, balance, floor and daily-stop checks, then
    fresh fast decisions at the pilot's sizing."""
    halt = state.get("halt") or {}
    if halt.get("halted"):
        summary["halted"] = halt.get("reason")
        return summary

    read = _balance_usd(portfolio)
    if read is None:
        summary["errors"].append("balance unavailable; placements paused this pass")
        summary["balance_unavailable"] = True
        return summary
    balance, by_exchange, positions = read
    summary["balance"] = balance
    values = {"balance": {
        "usd": balance, "at": _iso(now), "positions_usd": positions,
        "by_exchange": {str(k): v for k, v in by_exchange.items()}}}
    if (hist := _value_history(state, balance + positions, now)) is not None:
        values["value_history"] = {"points": hist}
    _set_state(supa, state, values)
    if balance < FLOOR_USD:
        _halt(supa, state, "floor", now)
        summary["halted"] = "floor"
        _alert(supa, target="floor", event="floor_halt",
               title="Kalshi live pilot HALTED: balance floor",
               body=(f"The live balance read ${balance:.2f}, below the "
                     f"${FLOOR_USD:.2f} floor. The live lane is halted "
                     "and stays halted until Kevin re-enables it. "
                     "Real money account."),
               evidence={"balance": balance}, push=True)
        return summary
    if _stage_floor(supa, state, balance, now, summary):
        return summary
    if _rolling_stop(supa, state, rows, now, summary):
        return summary

    day_start = session_start(now)
    todays = [r for r in rows if _dt(r["created_at"]) >= day_start]
    session = session_of(now)
    spend_limit = daily_spend_limit(rows, session)
    settled_today = [r for r in rows if r["status"] == "settled"
                     and session_of(_dt(r.get("settled_at") or r["window_close"])) == session]
    # Net: the session's winners offset its losers (Kevin, 2026-12-08; it
    # had summed losing trades only, which stopped a day down 29c).
    session_loss = -sum(float(r.get("pnl") or 0) for r in settled_today)
    block = block_start(now)
    block_loss = -sum(float(r.get("pnl") or 0) for r in settled_today
                      if _dt(r["created_at"]) >= block)
    if session_loss >= DAY_CAP_USD:
        summary["daily_stop"] = round(session_loss, 2)
        session = session.isoformat()
        _alert(supa, target=f"daily-stop:{session}", event="daily_stop",
               title="Kalshi live pilot: daily cap reached",
               body=(f"Settled live losses this ET session reached "
                     f"${session_loss:.2f} (day cap: ${DAY_CAP_USD:.2f}). "
                     "No new orders for the rest of the session. "
                     "Real money account."),
               evidence={"session": session, "session_loss": round(session_loss, 2)}, push=True)
        return summary
    if block_loss >= DAILY_STOP_USD:
        summary["block_stop"] = round(block_loss, 2)
        _alert(supa, target=f"block-stop:{block.isoformat()}", event="block_stop",
               title="Kalshi live pilot: block stop reached",
               body=(f"Settled live losses on orders since {block:%H:%M} ET reached "
                     f"${block_loss:.2f} (stop: ${DAILY_STOP_USD:.2f}). No new orders "
                     f"until the next 6-hour block. Real money account."),
               evidence={"block": block.isoformat(), "block_loss": round(block_loss, 2),
                         "session_loss": round(session_loss, 2)}, push=True)
        return summary
    downshift = block_loss >= DOWNSHIFT_USD
    if downshift:
        summary["downshift"] = round(block_loss, 2)
        _alert(supa, target=f"downshift:{block.isoformat()}", event="downshift",
               title="Kalshi live pilot: 1-contract bets while down $2+",
               body=(f"Settled live losses on orders since {block:%H:%M} ET reached "
                     f"${block_loss:.2f} (downshift: ${DOWNSHIFT_USD:.2f}). Bets are 1 contract "
                     f"while this block's net loss stays at ${DOWNSHIFT_USD:.2f} or more; new "
                     f"orders stop at ${DAILY_STOP_USD:.2f} a block, ${DAY_CAP_USD:.2f} a day. "
                     "Real money account."),
               evidence={"block": block.isoformat(), "block_loss": round(block_loss, 2)})

    stage3 = bool((state.get("stage3") or {}).get("unlocked"))
    by_key = {(r["series"], r["target"]): r for r in rows}
    contracts_today, notional_today = spend_today(todays)
    open_by_window: dict[tuple, dict] = {}
    for r in rows:
        if r["status"] in ("pending", "placed", "filled"):
            agg = open_by_window.setdefault(window_key(r["series"], r["window_close"]),
                                            {"contracts": 0, "cost": 0.0})
            n = int(r.get("contracts_filled") or r.get("contracts_requested") or 0)
            agg["contracts"] += n
            agg["cost"] += n * worst_payable(r)

    decisions = [d for d in fast_open_decisions(supa, now)
                 if _dt(d["close_time"]) > now + CANCEL_BUFFER
                 and now - _dt(d["frozen_at"]) <= FRESHNESS
                 and (d["series"], d["target"]) not in by_key]
    summary["candidates"] = len(decisions)

    for d in decisions:
        base_row = {
            "series": d["series"], "target": d["target"], "lane": LANE,
            "ticker": d["ticker"], "side": d["side"],
            "model_prob": d.get("model_prob"),
            "frozen_quote": d["cost"], "frozen_at": d["frozen_at"],
            "window_close": d["close_time"],
            "client_order_id": f"kl-{d['ticker']}",
        }

        sizing_balance = balance  # the market's exchange cash once read

        def skip(status: str, reason: str, live_ask: float | None = None,
                 alert: bool = True) -> None:
            # The live ask is kept on skips too: without it the skipped decisions can't be compared
            # with the filled ones (how far the price had moved when the edge was gone).
            row = {**base_row, "contracts_requested": 0,
                   "contracts_filled": 0, "status": status,
                   "skip_reason": reason, "live_ask": live_ask,
                   "balance_at_sizing": sizing_balance}
            try:
                supa.table(ORDERS).insert(row).execute()
            except Exception:  # noqa: BLE001 -- a racing pass claimed it
                return
            by_key[(d["series"], d["target"])] = row
            summary["skipped_cap" if status == "skipped_cap"
                    else "skipped_no_depth"] += 1
            if not alert:
                return
            _alert(supa, target=d["target"], event=f"skip:{reason}",
                   title=f"Kalshi live skip: {d['ticker']} ({reason})",
                   body=(f"The live lane skipped {d['ticker']} "
                         f"({d['side']} @ frozen {d['cost']}): {reason}. "
                         "Nothing was placed. Real money account."),
                   evidence={"ticker": d["ticker"], "side": d["side"],
                             "reason": reason})

        # A fast decision was made on the recorder's live websocket book: its cost is the
        # ask at that instant, so the IOC goes at that price. Kalshi's REST market quote
        # lagged the book ~10 s on the first fast decision (Dec 8: 69c vs 87c).
        cross = ((float(d["cost"]), None) if d.get("fast")
                 else _live_cross_raw(portfolio, d["ticker"], d["side"], d.get("model_prob")))
        if cross is None:
            skip("skipped_no_depth",
                 "edge_unmeasured" if d.get("model_prob") is None
                 else "live_ask_unavailable")
            continue
        price, _ = cross
        if send_edge(side_prob(d["model_prob"], d["side"]), price) <= SEND_MIN_EDGE + 1e-9:
            skip("skipped_no_depth", "edge_below_bar_at_live_ask", price)
            continue
        move = d.get("hl_10s_bp")
        if MOVE_GATE_BP is not None and (move is None or float(move) < MOVE_GATE_BP - 1e-9):
            # No move our way in the last 10 s (or unmeasured): the no-edge trades. Logged, no alert.
            skip("skipped_no_depth", "no_hl_move_10s", price, alert=False)
            continue
        if d.get("fast") and (lagged := feed_lag_reason(_utcnow())):
            # The decision's ask is from a feed running behind: it is likely gone already.
            skip("skipped_no_depth", lagged, price, alert=False)
            continue

        sizing_balance = _exchange_balance(portfolio, d["ticker"],
                                           balance, by_exchange)
        if sizing_balance < EXCHANGE_FLOOR_USD:
            # Not the sticky floor halt: moving cash onto the exchange
            # fixes it, and the account-level floor above still halts.
            skip("skipped_cap", "exchange_balance_low", price, alert=False)
            day = now.astimezone(ET).date().isoformat()
            _alert(supa, target=f"exchange-balance:{day}",
                   event="exchange_balance_low",
                   title="Kalshi live pilot: oil exchange cash too low",
                   body=(f"{d['ticker']}'s exchange holds "
                         f"${sizing_balance:.2f} of the ${balance:.2f} "
                         f"balance (floor ${EXCHANGE_FLOOR_USD:.2f}). Orders there "
                         "are skipped until cash is moved onto that "
                         "exchange in Kalshi. Real money account."),
                   evidence={"ticker": d["ticker"],
                             "exchange_balance": sizing_balance,
                             "balance": balance})
            continue
        contracts = 1 if downshift else size_contracts(sizing_balance, price, stage3)
        contracts = min(contracts, max_per_order(),
                        max_contracts_per_day(spend_limit) - contracts_today)
        if contracts < 1:
            skip("skipped_cap", "daily_contract_cap")
            continue
        # Cost accounting reserves at the worst either send can pay --
        # frozen + the slippage cap -- not at the ask (CodeRabbit on PR
        # #620): the limit carries +1c over the ask, and the re-cross's
        # limit can reach the cap, so reserving at the ask could let a
        # fill land a hard ceiling a few cents over its line.
        reserve = max_price(side_prob(d["model_prob"], d["side"]))
        room = max_notional_per_day_usd(spend_limit) - notional_today
        if contracts * reserve > room:
            contracts = int(room // reserve) if reserve > 0 else 0
            if contracts < 1:
                skip("skipped_cap", "daily_notional_cap")
                continue
        window = open_by_window.setdefault(window_key(d["series"], d["close_time"]),
                                           {"contracts": 0, "cost": 0.0})
        if sizing_balance < STAGE3_BALANCE or not stage3:
            if window["contracts"] + contracts > WINDOW_CAP_CONTRACTS:
                contracts = WINDOW_CAP_CONTRACTS - window["contracts"]
                if contracts < 1:
                    skip("skipped_cap", "window_cap")
                    continue
        else:
            room_w = WINDOW_CAP_STAGE3_USD - window["cost"]
            if contracts * reserve > room_w:
                contracts = int(room_w // reserve) if reserve > 0 else 0
                if contracts < 1:
                    skip("skipped_cap", "window_cap")
                    continue

        _observe_prod_live(supa, d, base_row, contracts, prod_keys, summary)

        claim = {**base_row, "contracts_requested": contracts,
                 "contracts_filled": 0, "live_ask": price,
                 "balance_at_sizing": sizing_balance, "status": "pending"}
        try:
            data = supa.table(ORDERS).insert(claim).execute().data
            row = (data or [None])[0] or claim
        except Exception as exc:  # noqa: BLE001
            if "duplicate" in str(exc) or "unique" in str(exc).lower():
                continue  # a racing pass claimed it; never twice
            summary["errors"].append(f"claim {d['target']}: {exc}")
            continue
        by_key[(d["series"], d["target"])] = row
        # The clock is read again right before the send: the reads and
        # the claim take time, and an IOC carries no expiry.
        if _utcnow() >= _dt(d["close_time"]) - CANCEL_BUFFER:
            patch = {"status": "skipped_no_depth", "contracts_requested": 0,
                     "skip_reason": "close_buffer"}
            if row.get("id") is not None:
                _update(supa, row, patch)
            row.update(patch)
            summary["skipped_no_depth"] += 1
            continue
        # Reserve before the exchange write and keep it if create raises:
        # a response can be lost after acceptance.
        contracts_today += contracts
        notional_today += contracts * reserve
        window["contracts"] += contracts
        window["cost"] += contracts * reserve
        rest = bool(d.get("fast")) and not TAKE_ASK
        p_side = side_prob(d["model_prob"], d["side"])
        limit1 = (max(0.01, round(min(price - REST_IMPROVE, max_price(p_side)), 2)) if rest
                  else limit_price(price, p_side))
        expiry = min(_utcnow() + timedelta(seconds=REST_S), _dt(d["close_time"]) - CANCEL_BUFFER)
        sent_at = now + timedelta(seconds=time.monotonic() - t0)  # the send, not the pass start
        try:
            order = portfolio.create_order(
                ticker=d["ticker"], side=d["side"], count=contracts,
                limit_price_cents=int(round(limit1 * 100)),
                client_order_id=base_row["client_order_id"],
                expiration_ts=int((expiry if rest else _dt(d["close_time"])).timestamp()),
                time_in_force="good_till_canceled" if rest else "immediate_or_cancel")
        except Exception as exc:  # noqa: BLE001 -- reconcile owns the claim
            summary["errors"].append(f"place {d['target']}: {exc}")
            if row.get("id") is not None:
                _update(supa, row, {"last_error": str(exc)[:500],
                                    "sent_at": _iso(sent_at)})
            _alert(supa, target=d["target"], event="placement_error",
                   title=f"Kalshi live placement error: {d['ticker']}",
                   body=(f"The live lane's create call for {d['ticker']} "
                         f"({d['side']} x{contracts} @ {price}) raised: "
                         f"{exc}. That is either an exchange refusal or a "
                         "response lost after acceptance; the claim stays "
                         "pending and reconciliation settles which. "
                         "Real money account."),
                   evidence={"ticker": d["ticker"], "side": d["side"],
                             "contracts": contracts, "live_ask": price,
                             "error": str(exc)[:300]})
            continue
        filled = _fill_count(order)
        latency = (sent_at - _dt(d["frozen_at"])).total_seconds()
        patch = {"kalshi_order_id": order.get("order_id"),
                 "sent_at": _iso(sent_at), "latency_s": round(latency, 1),
                 "contracts_filled": filled, "attempts": 1,
                 "status": ("placed" if rest and filled < contracts
                            else "filled" if filled > 0 else "unfilled")}
        if filled > 0:
            patch["filled_attempt"] = 1
            fill_price, fee, flag = _executed(order, d["side"], filled, limit1)
            patch["fill_price"] = fill_price
            patch["fee_usd"] = fee
            patch["slippage"] = round(fill_price - float(d["cost"]), 4)
            if flag:
                patch["last_error"] = flag
        elif not rest:  # a resting order stays placed; _reconcile resolves it
            # One bounded re-cross (2026-11-25 amendment): the same
            # decision's contracts are already reserved above -- the
            # first IOC filled nothing, so the re-send is the same
            # exposure, never a second one, and never a third attempt.
            quote2 = None if d.get("fast") else _recross_quote(portfolio, d)  # no stale re-cross
            if quote2 is None:
                patch["skip_reason"] = "ioc_unfilled"
            else:
                price2, limit2 = quote2
                # The re-cross identity is persisted BEFORE the send
                # (CodeRabbit on PR #620): if the exchange accepts and
                # the response is lost, the row stays pending under the
                # -r1 identity and reconciliation settles which -- the
                # same treatment the first send's error path gets.
                identity = {"attempts": 2,
                            "client_order_id": base_row["client_order_id"] + RECROSS_SUFFIX,
                            "live_ask": price2}
                if row.get("id") is not None:
                    _update(supa, row, identity)
                row.update(identity)
                if _utcnow() >= _dt(d["close_time"]) - CANCEL_BUFFER:
                    # The identity write ran into the close buffer: send
                    # nothing and put the first attempt's identity back.
                    patch.update({"attempts": 1,
                                  "client_order_id": base_row["client_order_id"],
                                  "live_ask": price,
                                  "skip_reason": "ioc_unfilled"})
                    quote2 = None
            if quote2 is not None:
                summary["recrossed"] += 1
                try:
                    order2 = portfolio.create_order(
                        ticker=d["ticker"], side=d["side"], count=contracts,
                        limit_price_cents=int(round(limit2 * 100)),
                        client_order_id=identity["client_order_id"],
                        expiration_ts=int(_dt(d["close_time"]).timestamp()),
                        time_in_force="immediate_or_cancel")
                except Exception as exc:  # noqa: BLE001 -- reconcile owns the claim
                    summary["errors"].append(f"recross {d['target']}: {exc}")
                    if row.get("id") is not None:
                        _update(supa, row, {"last_error": f"recross: {exc}"[:500],
                                            "sent_at": patch["sent_at"],
                                            "latency_s": patch["latency_s"]})
                    _alert(supa, target=d["target"], event="recross_error",
                           title=f"Kalshi live re-cross error: {d['ticker']}",
                           body=(f"The live lane's re-cross for {d['ticker']} "
                                 f"({d['side']} x{contracts} @ {price2}) raised: "
                                 f"{exc}. That is either an exchange refusal or a "
                                 "response lost after acceptance; the claim stays "
                                 "pending under the re-cross identity and "
                                 "reconciliation settles which. "
                                 "Real money account."),
                           evidence={"ticker": d["ticker"], "side": d["side"],
                                     "contracts": contracts, "live_ask": price2,
                                     "error": str(exc)[:300]})
                    summary["placed"] += 1
                    continue
                patch.update(identity)
                filled2 = _fill_count(order2)
                patch["kalshi_order_id"] = order2.get("order_id")
                if filled2 > 0:
                    summary["recross_filled"] += 1
                    filled = filled2
                    patch["contracts_filled"] = filled2
                    patch["status"] = "filled"
                    patch["filled_attempt"] = 2
                    fill_price, fee, flag = _executed(order2, d["side"], filled2, limit2)
                    patch["fill_price"] = fill_price
                    patch["fee_usd"] = fee
                    patch["slippage"] = round(fill_price - float(d["cost"]), 4)
                    if flag:
                        patch["last_error"] = flag
                else:
                    patch["skip_reason"] = "ioc_unfilled"
        if row.get("id") is not None:
            _update(supa, row, patch)
        row.update(patch)
        summary["placed"] += 1
        if filled > 0:
            summary["filled"] += 1
            _alert(supa, target=d["target"], event="fill",
                   title=f"Kalshi live fill: {d['ticker']}",
                   body=(f"Bought {filled} x {d['ticker']} ({d['side']}) "
                         f"at {patch['fill_price']} against a frozen {d['cost']} "
                         f"(slippage {patch['slippage']:+.4f}), fee "
                         f"${patch['fee_usd']:.2f}."
                         f"{' Filled on the re-cross.' if patch.get('filled_attempt') == 2 else ''}"
                         " Held to settlement. "
                         "Real money account."),
                   evidence={"ticker": d["ticker"], "side": d["side"],
                             "filled": filled,
                             "fill_price": patch["fill_price"],
                             "frozen_quote": d["cost"],
                             "fee_usd": patch["fee_usd"]})
        elif not rest:
            summary["unfilled"] += 1
    return summary


# -- the scoreboard ---------------------------------------------------------------

# Skip-if-price-fell shadow (#625, prereg in
# docs/superpowers/specs/2026-11-23-kalshi-live-pilot-prereg.md): a sent fill
# the market priced at least this far below the frozen quote would have
# been skipped. Display only: the order path never reads it.
FELL_THRESHOLD = 0.05
FELL_DESCRIPTIVE = (0.03, 0.10)
FELL_PREREG_AT = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)


def fell_shadow(rows: list[dict]) -> dict:
    """The shadow's scoreboard over settled fills, split at prereg.
    live_ask is the ask the filled send crossed (a re-cross row stores
    its fresh ask there), so frozen - live_ask is the fall it saw."""
    def fell(r: dict) -> float:
        return float(r["frozen_quote"]) - float(r.get("live_ask") or r["frozen_quote"])

    def block(part: list[dict]) -> dict:
        live = sum(float(r.get("pnl") or 0) for r in part)
        out = {"settled_fills": len(part), "live_pnl": round(live, 2)}
        for t in (FELL_THRESHOLD, *FELL_DESCRIPTIVE):
            hit = [r for r in part if fell(r) >= t - 1e-9]
            pnl = sum(float(r.get("pnl") or 0) for r in hit)
            key = "" if t == FELL_THRESHOLD else f"_{round(t * 100)}c"
            out[f"flagged{key}"] = len(hit)
            out[f"flagged_pnl{key}"] = round(pnl, 2)
            if not key:
                out["flagged_wins"] = sum(1 for r in hit if float(r.get("pnl") or 0) > 0)
                out["shadow_pnl"] = round(live - pnl, 2)
        return out

    fills = [r for r in rows if r["status"] == "settled"
             and int(r.get("contracts_filled") or 0) > 0
             and r.get("frozen_quote") is not None]
    forward, in_sample = [], []
    for r in fills:  # split on the decision's freeze time, as the prereg says
        (forward if _dt(r.get("frozen_at") or r["created_at"]) >= FELL_PREREG_AT
         else in_sample).append(r)
    # What skipping the flagged fills would have saved, per contract: a band
    # above zero means they lose, so skipping helps; under zero, it hurts.
    from tradehub import edge_stats
    saved = [(_dt(r.get("frozen_at") or r["created_at"]).astimezone(ET).date().isoformat(),
              -float(r.get("pnl") or 0) / int(r["contracts_filled"]))
             for r in forward if fell(r) >= FELL_THRESHOLD - 1e-9]
    got, _at = edge_stats.first_verdict(saved, min_edge=0.0)
    lo, hi = _band_cents(saved)
    return {"threshold": FELL_THRESHOLD, "prereg_at": _iso(FELL_PREREG_AT),
            "forward": block(forward), "in_sample": block(in_sample),
            "saved_lo_cents": lo, "saved_hi_cents": hi,
            "verdict": {"promote": "propose", "drop": "kill"}.get(got, "recording")}


# Before value_history (2026-12-08) the only balance record is the cash each order
# sized on; from PR 679 that became the oil shard's cash, so only earlier rows count.
VALUE_BACKFILL_UNTIL = datetime(2026, 12, 8, 17, 29, tzinfo=timezone.utc)


def value_curve(rows: list[dict], state: dict) -> list[dict]:
    """The live account's value over time, oldest first: cash at each order
    before the recorded history began (cash only, no open positions), then
    the recorded cash + open-positions points."""
    hist = (state.get("value_history") or {}).get("points") or []
    start = _dt(hist[0]["at"]) if hist else VALUE_BACKFILL_UNTIL
    back = sorted(((_dt(r["created_at"]), float(r["balance_at_sizing"])) for r in rows
                   if r.get("balance_at_sizing") is not None and r.get("created_at")
                   and _dt(r["created_at"]) < min(start, VALUE_BACKFILL_UNTIL)))
    pts = [{"t": _iso(t), "usd": round(v, 2)} for t, v in back]
    return pts + [{"t": p["at"], "usd": p["usd"]} for p in hist]


def build_scoreboard(supa, now: datetime) -> dict:
    """The live lane's scoreboard block for the Kalshi page: balance
    and P&L, fill rate and mean slippage against the frozen paper
    price, live net per contract with its day-clustered low95 beside
    the paper twin's on the same windows, latency, gate and halt
    states. Read-only and fail-soft: an unapplied table or a missing
    key reads as the lane's state, never an error. No exchange call:
    the balance is the one the last pass stored. Admin-only: the
    route serves it to Kevin's session alone."""
    from tradehub.core.kalshi_live_portfolio import live_enabled
    try:
        state = _get_state(supa)
    except Exception:  # noqa: BLE001 -- the board shows it, never breaks
        state = {"halt": {"halted": True, "reason": "state_unreadable"}}
    try:
        rows = _select_all(supa, ORDERS)
    except Exception:  # noqa: BLE001 -- table not applied yet
        rows = []
    halt = state.get("halt") or {}
    balance = (state.get("balance") or {}).get("usd")
    all_rows, rows = rows, [r for r in rows if r.get("lane") == LANE]

    sent = [r for r in rows if r["status"] in SENT_STATUSES]
    filled_rows = [r for r in rows if int(r.get("contracts_filled") or 0) > 0]
    settled = [r for r in rows if r["status"] == "settled"]
    slips = [(float(r.get("fill_price") or r.get("live_ask")
                    or r["frozen_quote"])
              - float(r["frozen_quote"])) * 100.0 for r in filled_rows]
    live_items = _per_contract_items(settled)
    live_low = clustered_low95(live_items) if live_items else None
    filled_total = sum(int(r.get("contracts_filled") or 0) for r in settled)
    paper_items = [((r["series"], _dt(r["window_close"]).astimezone(ET)
                     .date().isoformat()),
                    float(r["paper_pnl"]) * 100.0)
                   for r in settled if r.get("paper_pnl") is not None]
    paper_low = clustered_low95(paper_items) if paper_items else None
    latencies = sorted(float(r["latency_s"]) for r in rows
                       if r.get("latency_s") is not None)
    gate1 = state.get("gate1") or {}
    gate2 = state.get("gate2") or {}
    board = {
        "state": ("halted" if halt.get("halted")
                  else "live" if live_enabled() else "not_enabled"),
        "real_money": True,
        "rule": RULE,
        "enabled": live_enabled(),
        "halted": bool(halt.get("halted")),
        "halt_reason": halt.get("reason"),
        "balance": balance,
        # Money is money: P&L since start covers every rule the lane has run.
        "pnl_since_start": round(sum(float(r.get("pnl") or 0) for r in all_rows
                                     if r["status"] == "settled"), 2),
        "pnl_this_rule": round(sum(float(r.get("pnl") or 0)
                                   for r in settled), 2),
        "decisions": len(sent),
        "fills": len(filled_rows),
        "fill_rate": (round(len(filled_rows) / len(sent), 4)
                      if sent else None),
        # The 2026-11-25 execution amendment's ledger: second sends and
        # the fills they rescued (rows from before the amendment carry
        # attempts 0 / null and count as neither).
        "recrossed": sum(1 for r in rows if (r.get("attempts") or 0) >= 2),
        "recross_filled": sum(1 for r in rows
                              if r.get("filled_attempt") == 2),
        "mean_slippage_cents": (round(sum(slips) / len(slips), 2)
                                if slips else None),
        "settled": len(settled),
        "live_net_per_contract": (
            round(sum(float(r["pnl"]) for r in settled) / filled_total, 4)
            if filled_total else None),
        "live_low95_cents": (None if live_low is None
                             else round(live_low, 2)),
        "paper_net_per_contract": (
            round(sum(float(r["paper_pnl"]) for r in settled
                      if r.get("paper_pnl") is not None)
                  / len([r for r in settled
                         if r.get("paper_pnl") is not None]), 4)
            if any(r.get("paper_pnl") is not None for r in settled)
            else None),
        "paper_low95_cents": (None if paper_low is None
                              else round(paper_low, 2)),
        "latency_median_s": (latencies[len(latencies) // 2]
                             if latencies else None),
        "gates": {
            "execution": {"state": gate1.get("result", "pending"),
                          "fills": len(filled_rows), "bar": GATE1_FILLS,
                          "mean_slippage_cents":
                              gate1.get("mean_slippage_cents")},
            "edge": {"state": gate2.get("result", "pending"),
                     "settled": len(settled), "bar": GATE2_TRADES,
                     "low95_cents": gate2.get("low95_cents"),
                     "stage3_unlocked":
                         bool((state.get("stage3") or {}).get("unlocked"))},
        },
        "daily_stop_usd": DAILY_STOP_USD,
        "day_cap_usd": DAY_CAP_USD,
        # The daily spend ceiling as the lane counts it; resets 18:00 ET.
        "spend_limit_usd": max_notional_per_day_usd(
            daily_spend_limit(all_rows, session_of(now))),
        "spend_today_usd": round(spend_today(
            [r for r in all_rows if _dt(r["created_at"]) >= session_start(now)])[1], 2),
        "floor_usd": FLOOR_USD,
        "orders": [{
            "id": r.get("id"), "created_at": r.get("created_at"),
            "lane": r.get("lane"),
            "series": r["series"], "ticker": r["ticker"],
            "side": r["side"], "status": r["status"],
            "skip_reason": r.get("skip_reason"),
            "contracts_requested": r.get("contracts_requested"),
            "contracts_filled": r.get("contracts_filled") or 0,
            "frozen_quote": r.get("frozen_quote"),
            "live_ask": r.get("live_ask"),
            "fill_price": r.get("fill_price"),
            "fee_usd": r.get("fee_usd"), "outcome": r.get("outcome"),
            "pnl": r.get("pnl"), "paper_pnl": r.get("paper_pnl"),
            "window_close": r.get("window_close"),
            # Execution: decision-to-send seconds and sends (2 = re-crossed).
            "latency_s": r.get("latency_s"), "attempts": r.get("attempts"),
            # The exchange's refusal, for the Didn't-fill card's reasons.
            "last_error": (r.get("last_error") or None) and str(r["last_error"])[:200],
        # Every fill, plus the newest 2000 orders of any kind, newest
        # first: the book lists all trades and their P&L. ponytail: the
        # 2000 cap trims only unfilled/skipped rows; page it if needed.
        } for i, r in enumerate(all_rows)
          if i < 2000 or int(r.get("contracts_filled") or 0) > 0],
    }
    board["balance_at"] = (state.get("balance") or {}).get("at")
    board["positions_usd"] = (state.get("balance") or {}).get("positions_usd")
    board["value_curve"] = value_curve(all_rows, state)
    try:  # display only: a bad row never blanks the live scoreboard
        board["fell_shadow"] = fell_shadow(all_rows)
    except Exception:  # noqa: BLE001
        board["fell_shadow"] = None
    try:
        board["confirm_shadow"] = confirm_shadow(_select_all(
            supa, PROD_FILLS, filters={"gate_version": CONFIRM_VERSION}))
    except Exception:  # noqa: BLE001
        board["confirm_shadow"] = None
    return board
