"""The one trading rule of the How Far tab, as written in RESEARCH_LOG.md on 2026-12-18 before it was run.

The model says how far price may go, not which way. So the direction comes from a separate guess:
after a big hour, follow it. Whether that guess is any good is what the test is for.
"""

from dataclasses import dataclass

from quantdesk.backtest.trades import Leg, Trade
from quantdesk.config import CONTRACTS

SYMBOL = "MES"  # the micro S&P 500 contract, $5 a point
BIG_MOVE = 1.0  # the last hour must have moved at least this many normal moves
WIDE_HOUR = 1.0  # the next hour must be expected to be at least this many times as wide as normal


@dataclass(frozen=True)
class Plan:
    """A trade the rule wants: which way, where it starts, and where it gives up or takes profit."""

    side: str  # "buy" or "sell"
    entry: float
    target: float
    stop: float


def plan_trade(forecast: dict) -> Plan | None:
    """Apply the rule to one forecast. None means no trade."""
    if abs(forecast["m"]) < BIG_MOVE or forecast["w"] < WIDE_HOUR:
        return None
    up, down = forecast["up"]["level"], forecast["down"]["level"]
    if forecast["m"] > 0:
        return Plan("buy", forecast["price"], target=up, stop=down)
    return Plan("sell", forecast["price"], target=down, stop=up)


def how_it_ended(plan: Plan, bar: dict) -> tuple[float, str]:
    """The price and reason the trade closed, given the hour that followed.

    An hourly bar does not say which end was reached first. If it reached both, we assume the worse one.
    """
    high, low = bar["high"], bar["low"]
    stopped = low <= plan.stop if plan.side == "buy" else high >= plan.stop
    reached = high >= plan.target if plan.side == "buy" else low <= plan.target
    if stopped:
        return plan.stop, "stop"
    if reached:
        return plan.target, "target"
    return bar["close"], "hour end"


def finish_trade(plan: Plan, forecast: dict, bar: dict) -> Trade:
    """The finished trade as the desk's usual trade record, so it is costed like every other one."""
    price, reason = how_it_ended(plan, bar)
    contracts = 1 if plan.side == "buy" else -1
    leg = Leg(SYMBOL, contracts, plan.entry, price, CONTRACTS[SYMBOL]["multiplier"])
    day = forecast["session"]
    meta = {"session": day, "hour": forecast["next_hour"], "side": plan.side, "entry": plan.entry, "exit": price,
            "m": forecast["m"], "w": forecast["w"]}
    return Trade(f"{day} {forecast['next_hour']}", f"{day} {forecast['next_hour']}", [leg], reason, meta)
