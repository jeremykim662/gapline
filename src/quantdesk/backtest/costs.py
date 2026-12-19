"""What it costs to trade: the broker's commission plus slippage (a slightly worse price than hoped)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from quantdesk.config import CONTRACTS

if TYPE_CHECKING:  # Only for type hints. trades.py imports this file, so we cannot import it back.
    from quantdesk.backtest.trades import Leg, Trade

# Every trade is paid for twice: once getting in and once getting out.
SIDES = 2


def tick_value(symbol: str) -> float:
    """Dollars that one smallest price step is worth for this contract, from config.CONTRACTS."""
    if symbol not in CONTRACTS:
        known = ", ".join(CONTRACTS)
        raise ValueError(f"No tick value for symbol '{symbol}'. Known symbols: {known}.")
    return CONTRACTS[symbol]["tick_value"]


@dataclass
class CostModel:
    """The cost assumptions. multiple scales everything, so multiple=2.0 means twice the cost."""

    commission_per_side: float = 1.00
    slippage_ticks: float = 1.0
    multiple: float = 1.0

    def leg_cost(self, leg: Leg) -> float:
        """Dollars to get in and out of one leg, before the multiple is applied."""
        slippage = self.slippage_ticks * tick_value(leg.symbol)
        cost_per_contract_per_side = self.commission_per_side + slippage
        return SIDES * abs(leg.contracts) * cost_per_contract_per_side

    def trade_cost(self, trade: Trade) -> float:
        """Dollars to get in and out of the whole trade: every leg's cost, times the multiple."""
        total = 0.0
        for leg in trade.legs:
            total += self.leg_cost(leg)
        return self.multiple * total
