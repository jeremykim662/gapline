"""Gapline's paper account: pretend orders, one pretend position, and what it made.

Nothing here talks to a broker or to anything outside this program. A "fill" is
just the simulator's latest price written down.

A position is always the pair: one side in NQ and the opposite side in ES.
"buy" means buy NQ and short ES; "sell" means the reverse.

The book also keeps the paper account (account.py): every trade that closes is
banked there after costs, and an account with nothing left takes no new orders.
"""

from dataclasses import dataclass

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.trades import Leg, Trade
from quantdesk.config import CONTRACTS
from quantdesk.terminal.account import START_BALANCE, Account
from quantdesk.track_a.model import hedge_ratio

# The three ways the ticket can build the pair, smallest first.
# "smallest" is 1 MNQ ($2 a point): a tenth of the other two, and the default
# because the paper account starts at $1,000.
# "micro" and "full" carry the SAME exposure as each other: 10 MNQ x $2 a point =
# 1 NQ x $20 a point. Between those two what changes is the hedge, which can be
# finer (19 MES instead of 2 ES), and the costs, which are higher for more contracts.
SIZES = {
    "smallest": {"nq_symbol": "MNQ", "es_symbol": "MES", "nq_contracts": 1},
    "micro": {"nq_symbol": "MNQ", "es_symbol": "MES", "nq_contracts": 10},
    "full": {"nq_symbol": "NQ", "es_symbol": "ES", "nq_contracts": 1},
}
DEFAULT_SIZE = "smallest"
SIZE_NAMES = "smallest, micro or full"

EMPTY_ACCOUNT = "Order refused: the paper account is empty; reset it to continue."


class OrderError(Exception):
    """An order that cannot be taken, with a plain reason the screen can show."""


@dataclass
class Position:
    """The open pair: which way it faces, its two legs, and when it was opened."""

    side: str  # "buy" or "sell"
    size: str  # "smallest", "micro" or "full"
    legs: list[Leg]  # NQ first, then ES. exit_price holds the latest price while open.
    entry_label: str
    exit_bar: int | None  # close by itself at the close of the bar with this index; None = held until flattened
    entry_bar: int | None = None  # index of the bar it was opened in (or at whose close, for an auto trade)
    source: str = "manual"  # "manual" for the order ticket, "auto" for the automatic rule


def hedge_quantity(size: str, b1: float, nq_price: float, es_price: float) -> tuple[float, int]:
    """How many ES-side contracts offset the NQ side for this contract size.

    Returns (exact answer, whole contracts). You cannot trade part of a contract,
    so the second number is rounded to the nearest whole one and is never below 1.
    """
    spec = SIZES[size]
    nq_mult = CONTRACTS[spec["nq_symbol"]]["multiplier"]
    es_mult = CONTRACTS[spec["es_symbol"]]["multiplier"]
    per_nq = hedge_ratio(b1, nq_price, nq_mult, es_price, es_mult)
    exact = spec["nq_contracts"] * per_nq
    return exact, max(1, round(exact))


class PaperBook:
    """Holds at most one open position and the list of finished trades."""

    def __init__(self, cost_model: CostModel | None = None, start_balance: float = START_BALANCE):
        """Start flat with no trades and a paper account holding `start_balance` dollars.

        The cost model defaults to the project's standard one.
        """
        self.cost_model = cost_model or CostModel()
        self.account = Account(start_balance)
        self.position: Position | None = None
        self.trades: list[Trade] = []

    def open(self, side: str, size: str, es_contracts: int, nq_price: float, es_price: float,
             label: str, exit_bar: int | None = None, entry_bar: int | None = None,
             source: str = "manual") -> Position:
        """Open the pair at the given prices. `side` is "buy" (long NQ, short ES) or "sell" (the reverse).

        `exit_bar` is the index of the bar at whose close the pair exits by itself.
        Leave it out to hold the pair until it is flattened by hand. `source` says
        who placed it: "manual" (the order ticket) or "auto" (the automatic rule).
        Refused when the paper account has nothing left.
        """
        if side not in ("buy", "sell"):
            raise OrderError(f"Unknown side '{side}'. Use buy, sell or flatten.")
        if size not in SIZES:
            raise OrderError(f"Unknown size '{size}'. Use {SIZE_NAMES}.")
        if self.position is not None:
            raise OrderError("A position is already open. Flatten it first.")
        if self.account.is_empty:
            raise OrderError(EMPTY_ACCOUNT)

        spec = SIZES[size]
        direction = 1 if side == "buy" else -1
        nq_leg = Leg(spec["nq_symbol"], direction * spec["nq_contracts"], nq_price, nq_price,
                     CONTRACTS[spec["nq_symbol"]]["multiplier"])
        es_leg = Leg(spec["es_symbol"], -direction * es_contracts, es_price, es_price,
                     CONTRACTS[spec["es_symbol"]]["multiplier"])
        self.position = Position(side, size, [nq_leg, es_leg], label, exit_bar, entry_bar, source)
        return self.position

    def mark(self, nq_price: float, es_price: float) -> None:
        """Write the latest prices onto the open position so its profit so far can be read."""
        if self.position is None:
            return
        self.position.legs[0].exit_price = nq_price
        self.position.legs[1].exit_price = es_price

    def close(self, nq_price: float, es_price: float, label: str, reason: str,
              exit_bar: int | None = None) -> Trade | None:
        """Close both legs at the given prices, file the finished trade and bank it. Does nothing when flat.

        The trade keeps a note of who placed it ("auto" or "manual"), of the bars it
        ran between, and of the account balance once its result (after costs) was added.
        """
        if self.position is None:
            return None
        self.mark(nq_price, es_price)
        trade = Trade(self.position.entry_label, label, self.position.legs, reason, meta=self._notes(exit_bar))
        self.account.record(trade.gross - self.costs(trade)[0])
        trade.meta["balance_after"] = self.account.balance
        self.trades.append(trade)
        self.position = None
        return trade

    def reset(self, start_balance: float | None = None) -> None:
        """Put the account back to its starting money and forget every finished trade.

        Refused (OrderError) while a position is open. A new starting balance is
        optional; an unusable one raises ValueError and nothing is changed.
        """
        if self.position is not None:
            raise OrderError("A position is open. Flatten it before resetting the account.")
        self.account.reset(start_balance)
        self.trades = []

    def _notes(self, exit_bar: int | None) -> dict:
        """The facts about the open position that travel with its trade record."""
        position = self.position
        return {
            "side": position.side,
            "size": position.size,
            "source": position.source,
            "entry_bar": position.entry_bar,
            "exit_bar": exit_bar,
        }

    # ---- reading the results ----

    def costs(self, trade: Trade) -> tuple[float, float]:
        """Dollars to get in and out of this trade: at the normal cost, and at twice that."""
        normal = self.cost_model.trade_cost(trade)
        return normal, 2 * normal

    def open_trade(self) -> Trade | None:
        """The open position dressed up as a trade, so it can be priced like a finished one."""
        if self.position is None:
            return None
        return Trade(self.position.entry_label, None, self.position.legs, "open", meta=self._notes(None))

    def session_totals(self) -> dict:
        """Add up every finished trade: how many, and dollars before costs, in costs, and after."""
        gross = 0.0
        cost = 0.0
        for trade in self.trades:
            gross += trade.gross
            cost += self.costs(trade)[0]
        return {"trades": len(self.trades), "gross": gross, "cost": cost, "net": gross - cost}
