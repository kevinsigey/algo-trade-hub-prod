"""The idea-test contract shared by the AI draft, Kevin's edited form and the engine (Trading HQ step 2)."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
CASH = "CASH"


def _ticker(value: str) -> str:
    value = value.strip().upper()
    if not TICKER.match(value):
        raise ValueError(f"not a ticker: {value!r}")
    return value


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Literal["fred", "price", "analyst", "spread", "news", "dune"]
    series: str = Field(min_length=1, max_length=200)  # spread: "A+B/C+D", the log ratio of two equal-weight baskets
    measure: Literal["level", "change", "pct_change", "vs_sma", "sma_cross", "rsi", "macd", "vs_high", "vs_low",
                     "volatility", "vs_vwap", "net_upgrades", "target_upside", "zscore", "percentile", "revision"]
    lookback_days: int = Field(63, ge=1, le=756)
    slow_days: int | None = Field(None, ge=2, le=756)  # sma_cross only: the slow average; lookback_days is the fast one
    op: Literal[">", "<"]
    threshold: float

    @field_validator("series")
    @classmethod
    def _series(cls, v: str) -> str:
        v = v.strip().upper().replace(" ", "")
        if "/" in v or "+" in v:
            sides = v.split("/")
            if len(sides) != 2 or not all(sides):
                raise ValueError(f"a spread is LONG+LEGS/SHORT+LEGS, e.g. RL+WSM/LULU+NKE: {v!r}")
            for side in sides:
                legs = side.split("+")
                if not 1 <= len(legs) <= 10 or not all(TICKER.match(t) for t in legs):
                    raise ValueError(f"not a spread of tickers: {v!r}")
            return v
        if not re.match(r"^[A-Z0-9][A-Z0-9.\-_]{0,29}$", v):
            raise ValueError(f"not a series id: {v!r}")
        return v

    @model_validator(mode="after")
    def _fits(self) -> Condition:
        if (self.source == "spread") != ("/" in self.series):
            raise ValueError("a spread condition needs a spread series (A+B/C+D), and only a spread condition takes one")
        if self.measure not in MEASURES[self.source]:
            raise ValueError(f"{self.measure} can't be measured on a {self.source} series")
        if self.measure == "sma_cross" and (self.slow_days is None or self.slow_days <= self.lookback_days):
            raise ValueError("sma_cross needs slow_days longer than lookback_days")
        return self


MEASURES = {
    # "revision" (phase-2 §5.2, FRED only): how far the series' freshest print has been
    # revised from its first print, in the series' own units -- read from ALFRED
    # vintages under "<id>@revision" (workshop/data.py), not from the latest series.
    "fred": {"level", "change", "pct_change", "vs_sma", "volatility", "zscore", "percentile", "revision"},
    "price": {"level", "change", "pct_change", "vs_sma", "sma_cross", "rsi", "macd", "vs_high", "vs_low",
              "volatility", "vs_vwap", "zscore", "percentile"},
    "spread": {"level", "change", "vs_sma", "volatility", "zscore", "percentile"},
    "analyst": {"net_upgrades", "target_upside"},
    # News tone (workshop/news.py): the basket's daily mean GDELT tone. Level is the
    # tone itself (-100..+100), change its N-day move, zscore its distance from its
    # N-day mean -- the three reads phase-2 §5.1 names.
    "news": {"level", "change", "zscore"},
    # Dune (workshop/dune.py): a cached on-chain series from Dune Analytics,
    # read from the dune_series table -- the same reads as a spread series.
    "dune": {"level", "change", "pct_change", "vs_sma", "volatility", "zscore", "percentile"},
}


class Group(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["all", "any"] = "all"
    conditions: list[Condition] = Field(min_length=1, max_length=5)


class Rules(BaseModel):
    """Step 6: in when `enter` holds; with an `exit` group, stay in until `exit` holds (exit wins a tie).
    Without one, in only while `enter` holds."""
    model_config = ConfigDict(extra="forbid")

    enter: Group
    exit: Group | None = None


class Execution(BaseModel):
    """How the paper orders go in (step 4). `close` fills a day after the decision, and the engine lags it to match."""
    model_config = ConfigDict(extra="forbid")

    order_type: Literal["market", "limit"] = "market"
    timing: Literal["open", "close", "day"] = "open"
    limit_offset_bps: float = Field(0, ge=0, le=500)


class Exits(BaseModel):
    """Step 5: when an idea gets out regardless of its rule. None = off. Measured on the idea's whole sleeve
    (close mode) or, for a single-leg idea, by real stop orders during the day (intraday mode)."""
    model_config = ConfigDict(extra="forbid")

    stop_loss_pct: float | None = Field(None, gt=0, le=90)
    trailing_pct: float | None = Field(None, gt=0, le=90)
    take_profit_pct: float | None = Field(None, gt=0, le=1000)
    max_days: int | None = Field(None, ge=1, le=756)
    mode: Literal["close", "intraday"] = "close"

    def any(self) -> bool:
        return any(v is not None for v in (self.stop_loss_pct, self.trailing_pct, self.take_profit_pct, self.max_days))


class OptionLeg(BaseModel):
    """One option leg (options design 2026-10-31, phase-2 §2.3). The strike is set at entry
    as `strike_pct` of that day's close (95 = 5% below). The leg rides the idea's rules: in
    when the enter group holds, out on the exit group or expiry, whichever first; re-entry
    opens a fresh contract at that day's price. `roll_days_left` > 0 rolls into a fresh
    contract instead of expiring. Priced with Black-Scholes model prices, never real
    history -- every verdict on a spec with legs says so."""
    model_config = ConfigDict(extra="forbid")

    underlying: str
    kind: Literal["call", "put"]
    side: Literal["buy", "sell"]
    strike_pct: float = Field(100, gt=0, le=300)
    days_to_expiry: int = Field(30, ge=7, le=120)
    roll_days_left: int = Field(0, ge=0, le=119)
    qty_per_share: float = Field(1, gt=0, le=10)  # contracts per 100 shares of exposure; 1 = one per 100

    @field_validator("underlying")
    @classmethod
    def _underlying(cls, v: str) -> str:
        return _ticker(v)

    @model_validator(mode="after")
    def _roll_fits(self) -> OptionLeg:
        if self.roll_days_left >= self.days_to_expiry:
            raise ValueError("roll_days_left must be under days_to_expiry (or 0: hold to expiry)")
        return self


class Portfolio(BaseModel):
    """Test the idea inside a portfolio (Kevin, 2026-10-31): each day `idea_share` of the money follows the idea and
    the rest sits in `core` (equal weight), rebalanced daily. The blend is what gets judged and traded."""
    model_config = ConfigDict(extra="forbid")

    core: list[str] = Field(default_factory=lambda: ["SPY"], min_length=1, max_length=5)
    idea_share: float = Field(0.5, ge=0.1, le=0.9)

    @field_validator("core")
    @classmethod
    def _core(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(_ticker(t) for t in v))


class IdeaSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=120)
    hold: list[str] = Field(default_factory=list, max_length=25)
    short: list[str] = Field(default_factory=list, max_length=25)
    rules: Rules | None = None
    otherwise: str = CASH
    claim: Literal["beats_benchmark", "beats_benchmark_when", "ballast", "smoother_ride"]
    # Which gate battery judges the claim (spec 2026-11-08, claim-typed gates). `timing`
    # is the original gate and the default for every existing idea; `basket` grades an
    # always-in allocation relatively; `overlay` grades a ballast/smoother_ride sleeve
    # on the combined portfolio. `event` is refused on this path: event studies are
    # declared with an EventSpec and run on the event-study endpoint, where the event
    # battery rides in the result.
    claim_type: Literal["timing", "basket", "event", "overlay"] = "timing"
    benchmark: str = "SPY"
    cost_bps: float = Field(10, ge=0, le=200)  # commission per switch
    slippage_bps: float = Field(0, ge=0, le=200)  # extra fill cost per switch, on top of cost_bps
    borrow_bps_yr: float = Field(25, ge=0, le=5000)  # yearly fee to borrow a short leg, charged each day it is held
    start: date = date(2006, 1, 3)
    unseen_fraction: float = Field(0.3, ge=0.1, le=0.5)
    assumptions: list[str] = []
    execution: Execution = Field(default_factory=Execution)
    exits: Exits = Field(default_factory=Exits)
    portfolio: Portfolio | None = None
    options: list[OptionLeg] = Field(default_factory=list, max_length=2)  # 2-leg cap (Kevin, 2026-10-31)
    # Per-holding sizes for a long-only idea (Kevin, 2026-12-08: thesis buckets hold unequal sizes). Relative
    # numbers, normalised to sum to 1, one per held ticker; None = equal weight. Rebalanced daily in the test.
    weights: dict[str, float] | None = None

    @field_validator("hold", "short")
    @classmethod
    def _hold(cls, v: list[str]) -> list[str]:
        return [_ticker(t) for t in v]

    @field_validator("otherwise", "benchmark")
    @classmethod
    def _one(cls, v: str) -> str:
        return CASH if v.strip().upper() == CASH else _ticker(v)

    @field_validator("start")
    @classmethod
    def _start(cls, v: date) -> date:
        if not date(1995, 1, 1) <= v < date.today():
            raise ValueError("start must be between 1995-01-01 and yesterday")
        return v

    @model_validator(mode="before")
    @classmethod
    def _legacy_when(cls, data):
        # Steps 2-5 stored one `when` condition; it is a one-condition buy rule with no sell rule.
        if isinstance(data, dict) and "when" in data:
            data = dict(data)
            when = data.pop("when")
            if when is not None:
                if data.get("rules") is not None:
                    raise ValueError("give either 'when' or 'rules', not both")
                data["rules"] = {"enter": {"mode": "all", "conditions": [when]}}
        return data

    @model_validator(mode="after")
    def _weights_cover_hold(self) -> IdeaSpec:
        if self.weights is None:
            return self
        w = {_ticker(k): float(v) for k, v in self.weights.items()}
        if self.short or self.options:
            raise ValueError("weights are for long-only ideas (no short or option legs)")
        if set(w) != set(self.hold):
            raise ValueError("weights need exactly one entry per held ticker")
        if any(not (v > 0) for v in w.values()):
            raise ValueError("every weight must be positive")
        total = sum(w.values())
        self.weights = {t: w[t] / total for t in self.hold}
        return self

    def hold_weights(self) -> dict[str, float]:
        """Each held ticker's share of the idea's long side: the weights, else equal."""
        if self.weights:
            return dict(self.weights)
        return {t: 1 / len(self.hold) for t in self.hold} if self.hold else {}

    @model_validator(mode="after")
    def _claim_needs_condition(self) -> IdeaSpec:
        if not self.hold and not self.short and not self.options:
            raise ValueError("the idea needs a position: a held or shorted ticker, or an option leg")
        if set(self.hold) & set(self.short):
            raise ValueError("a ticker can't be both held and shorted")
        for leg in self.options:
            if leg.underlying in self.short:
                raise ValueError(f"option legs don't ride a shorted underlying ({leg.underlying}); "
                                 "buy the put outright instead")
            if leg.side == "sell" and leg.underlying not in self.hold:
                cover = next((b for b in self.options
                              if b.side == "buy" and b.underlying == leg.underlying and b.kind == leg.kind
                              and (b.strike_pct >= leg.strike_pct if leg.kind == "put"
                                   else b.strike_pct <= leg.strike_pct)), None)
                if cover is None:
                    raise ValueError(f"selling a {leg.kind} on {leg.underlying} needs cover: the shares held, "
                                     "or a bought leg that covers it (no naked option selling)")
        if self.options and self.exits.mode == "intraday":
            raise ValueError("intraday stops price the stock during the day; option legs are priced at the "
                             "close -- use close-mode exits with option legs")
        if self.exits.mode == "intraday" and len(self.hold) + len(self.short) != 1:
            raise ValueError("intraday stops are for an idea with exactly one ticker (one hold or one short)")
        if self.exits.mode == "intraday" and self.portfolio is not None:
            raise ValueError("intraday stops are not for portfolio ideas (a stop would also sell the core's shares)")
        if self.exits.mode == "intraday":
            e = self.exits
            if e.trailing_pct and (e.stop_loss_pct or e.take_profit_pct):
                raise ValueError("intraday: a trailing stop can't sit beside another exit (Alpaca holds the shares "
                                 "for one resting exit); a stop and a take-profit can, as one-cancels-other")
            if not (e.stop_loss_pct or e.trailing_pct or e.take_profit_pct):
                raise ValueError("intraday mode needs a price exit (stop-loss, trailing or take-profit)")
        if self.claim == "beats_benchmark_when" and self.rules is None:
            raise ValueError("beats_benchmark_when needs a buy rule")
        if self.claim_type == "basket":
            # The allocation itself is the claim (spec 2026-11-08): an enter/exit rule is a
            # timing claim in allocation clothes, and option legs are model-priced timing
            # claims in this pass. Declaring basket with either is gate-shopping.
            if self.claim != "beats_benchmark":
                raise ValueError("a basket idea's claim is beats_benchmark: the allocation against its benchmark")
            if self.rules is not None:
                raise ValueError("a basket idea has no enter/exit rule: the allocation is the claim "
                                 "(a rule makes it a timing idea)")
            if self.options:
                raise ValueError("a basket idea holds no option legs in this pass: legs are model-priced "
                                 "timing claims, judged by the timing gate")
        if self.claim_type == "overlay" and self.claim not in ("ballast", "smoother_ride"):
            # The overlay battery judges the combined portfolio, never standalone return
            # (spec 2026-11-08): only the two host-relative claims belong to it.
            raise ValueError("an overlay idea's claim is ballast or smoother_ride: the sleeve is judged "
                             "on the combined portfolio, never on standalone return")
        if self.benchmark == CASH:
            raise ValueError("the benchmark must be a ticker")
        return self


def blank_spec() -> dict:
    """The hand-fill template: what the form starts from when the AI cannot draft."""
    return {"title": "", "hold": [], "short": [], "rules": None, "otherwise": CASH, "claim": "beats_benchmark",
            "claim_type": "timing", "benchmark": "SPY",
            "cost_bps": 10, "start": "2006-01-03", "unseen_fraction": 0.3, "assumptions": []}
