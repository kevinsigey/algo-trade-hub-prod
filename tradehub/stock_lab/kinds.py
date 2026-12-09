"""What kind of test a Workshop idea is, from its stored spec: an option
structure, a timed in/out rule, or a plain hold (static or wrap)."""

from __future__ import annotations

from typing import Literal

Kind = Literal["hold", "timed", "option"]


def kind_of(spec: dict) -> Kind:
    if spec.get("options"):
        return "option"
    rules = spec.get("rules") or {}
    if rules.get("enter") or rules.get("exit"):  # a rule can take it out of the market
        return "timed"
    return "hold"
