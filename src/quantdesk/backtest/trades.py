"""The record of a trade: what was bought and sold, at what prices, and what it made."""

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from quantdesk.backtest.costs import CostModel

# The columns every ledger has, in this order. Extra columns come from each trade's meta.
LEDGER_COLUMNS = ["entry_time", "exit_time", "exit_reason", "gross", "cost", "net"]


@dataclass
class Leg:
    """One instrument inside a trade. contracts is positive for a long and negative for a short."""

    symbol: str
    contracts: int
    entry_price: float
    exit_price: float
    multiplier: float

    @property
    def pnl(self) -> float:
        """Dollars this leg made (or lost, if negative), before costs."""
        price_change = self.exit_price - self.entry_price
        return self.contracts * price_change * self.multiplier


@dataclass
class Trade:
    """One round trip: every leg is opened at entry_time and closed at exit_time."""

    entry_time: Any
    exit_time: Any
    legs: list[Leg]
    exit_reason: str
    meta: dict = field(default_factory=dict)

    @property
    def gross(self) -> float:
        """Dollars the whole trade made before costs: the legs added together."""
        total = 0.0
        for leg in self.legs:
            total += leg.pnl
        return total


def ledger_row(trade: Trade, cost_model: CostModel) -> dict:
    """Turn one trade into one ledger row: times, reason, gross, cost, net, then its meta values."""
    gross = trade.gross
    cost = cost_model.trade_cost(trade)
    row = {
        "entry_time": trade.entry_time,
        "exit_time": trade.exit_time,
        "exit_reason": trade.exit_reason,
        "gross": gross,
        "cost": cost,
        "net": gross - cost,
    }
    for key, value in trade.meta.items():
        if key in LEDGER_COLUMNS:
            raise ValueError(f"A trade's meta key '{key}' has the same name as a ledger column.")
        row[key] = value
    return row


def ledger(trades: list[Trade], cost_model: CostModel) -> pd.DataFrame:
    """Make a table with one row per trade. With no trades the table is empty but keeps its columns."""
    if len(trades) == 0:
        return pd.DataFrame(columns=LEDGER_COLUMNS)
    rows = []
    for trade in trades:
        rows.append(ledger_row(trade, cost_model))
    return pd.DataFrame(rows)
