"""The paper account: a pretend sum of money that the paper trades add to and take from.

It is bookkeeping and nothing else. No broker, no bank and no network is involved:
the "money" is a number held in this program's memory.

The words used here:
- balance: the starting money plus what every FINISHED trade made after costs.
- money generated: the balance minus the starting money (below zero means money lost).
- equity: the balance plus what the open trade would add if it were closed right now.
- high: the highest the balance has been.
- drawdown: how far the balance has fallen from a high. The largest such fall is kept.
"""

import math

START_BALANCE = 1000.0


def checked_balance(value) -> float:
    """Return a starting balance as a plain number, or raise ValueError saying what is allowed.

    It must be a real, finite number above zero. Text, true/false, "not a number",
    infinity, zero and negative amounts are all refused.
    """
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if not is_number or not math.isfinite(value) or value <= 0:
        raise ValueError(f"Starting balance must be a number above zero, not {value}.")
    return float(value)


class Account:
    """A paper account. Each finished trade is recorded once, and the totals follow from that."""

    def __init__(self, start_balance: float = START_BALANCE):
        """Open the account with its starting money. Raises ValueError for an unusable amount."""
        self.start_balance = checked_balance(start_balance)
        self._open_the_books()

    def _open_the_books(self) -> None:
        """Start a clean page: the balance is the starting money and nothing has been traded."""
        self.balance = self.start_balance
        self.high = self.start_balance  # the highest balance reached so far
        self.max_drawdown = 0.0  # the largest fall from a high, in dollars
        self.max_drawdown_percent = 0.0  # that same fall as a percent of the high it fell from
        self.wins = 0  # trades that made money after costs
        self.losses = 0  # trades that lost money after costs
        self.history = []  # the balance after each finished trade, oldest first

    def record(self, net: float) -> None:
        """Bank one finished trade. `net` is what it made after costs, in dollars (negative for a loss)."""
        self.balance = round(self.balance + net, 2)
        self.history.append(self.balance)
        if net > 0:
            self.wins += 1
        if net < 0:
            self.losses += 1
        self.high = max(self.high, self.balance)
        fall = self.high - self.balance
        if fall > self.max_drawdown:
            self.max_drawdown = fall
            self.max_drawdown_percent = 100 * fall / self.high

    def reset(self, start_balance: float | None = None) -> None:
        """Put the starting money back and forget every trade. A new starting amount is optional."""
        if start_balance is not None:
            self.start_balance = checked_balance(start_balance)
        self._open_the_books()

    @property
    def trades(self) -> int:
        """How many finished trades have been banked."""
        return len(self.history)

    @property
    def money_generated(self) -> float:
        """Dollars made (or, below zero, lost) since the account started."""
        return self.balance - self.start_balance

    @property
    def money_generated_percent(self) -> float:
        """The money generated as a percent of the starting balance."""
        return 100 * self.money_generated / self.start_balance

    @property
    def is_empty(self) -> bool:
        """True when there is nothing left: the balance is zero or below."""
        return self.balance <= 0

    def equity(self, open_pnl: float | None) -> float:
        """The balance plus the open trade's profit or loss after costs (None when nothing is open)."""
        return self.balance + (open_pnl or 0.0)
