"""A check that the trade toolkit adds up: buy SPY on the first day, sell on the last, compare.

If Leg and Trade are right, the return of that one trade must equal
last close / first close - 1. Development-period prices only.

Run it with:  .venv/bin/python -m quantdesk.backtest.validate_spy
"""

from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # Draw straight to a file; no window is opened.
import matplotlib.pyplot as plt
import pandas as pd

from quantdesk.backtest.trades import Leg, Trade
from quantdesk.config import DEV_END, LOG_PATH, REPORTS_DIR
from quantdesk.research_log import append_entry

CHART_PATH = REPORTS_DIR / "toolkit" / "spy_buy_hold.png"
TOLERANCE = 1e-9


def buy_and_hold_trade(close: pd.Series) -> Trade:
    """Build one trade: buy 1 share of SPY at the first closing price, sell at the last."""
    if len(close) < 2:
        raise ValueError("Buy-and-hold needs at least two prices: one to buy at and one to sell at.")
    leg = Leg("SPY", 1, float(close.iloc[0]), float(close.iloc[-1]), 1.0)
    return Trade(close.index[0], close.index[-1], [leg], "end of data", {})


def trade_return(trade: Trade) -> float:
    """The trade's profit divided by the dollars put in at entry (0.05 means +5%)."""
    money_in = 0.0
    for leg in trade.legs:
        money_in += abs(leg.contracts) * leg.entry_price * leg.multiplier
    return trade.gross / money_in


def buy_and_hold_return(close: pd.Series) -> float:
    """Return of the buy-and-hold trade, after checking it matches last close / first close - 1."""
    from_trade = trade_return(buy_and_hold_trade(close))
    from_prices = float(close.iloc[-1]) / float(close.iloc[0]) - 1.0
    difference = abs(from_trade - from_prices)
    assert difference < TOLERANCE, f"Toolkit return {from_trade} differs from price return {from_prices}."
    return from_trade


def refuse_holdout_dates(close: pd.Series) -> None:
    """Stop with an error if any price is dated after the development period."""
    last_day = pd.to_datetime(close.index).max()
    if last_day.tz_localize(None) > pd.Timestamp(DEV_END):
        raise ValueError(f"Prices run to {last_day.date()}, inside the locked holdout period (after {DEV_END}).")


def log_result(close: pd.Series, result: float, log_path: Path, today: date | None) -> None:
    """Add the outcome of the check to the research log."""
    first_day = pd.Timestamp(close.index[0]).date()
    last_day = pd.Timestamp(close.index[-1]).date()
    append_entry(
        title="Toolkit check: buy-and-hold SPY",
        hypothesis="Not a trading idea. Leg and Trade should give the same return as the prices do.",
        rule="Buy 1 share of SPY at the first close, sell at the last close. No costs.",
        data=f"SPY daily closes, development period only, {first_day} to {last_day}, {len(close)} days.",
        result=(
            f"Trade return {result * 100:+.2f}%, equal to last close / first close - 1 "
            f"to within {TOLERANCE}. The toolkit adds up."
        ),
        skeptic="not needed (a toolkit check, not a backtest result)",
        log_path=log_path,
        today=today,
    )


def save_chart(close: pd.Series, result: float, chart_path: Path) -> None:
    """Save a picture of the SPY closing price over the period, with the return in the title."""
    chart_path.parent.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(figsize=(9, 4.5))
    axes.plot(close.index, close.values, color="#257de0", linewidth=2)
    axes.set_title(f"SPY buy and hold, development period: {result * 100:+.1f}%", loc="left")
    axes.set_ylabel("Closing price, dollars")
    axes.grid(True, color="#e6e6e6", linewidth=0.8)
    axes.set_axisbelow(True)
    for side in ["top", "right"]:
        axes.spines[side].set_visible(False)
    figure.tight_layout()
    figure.savefig(chart_path, dpi=150)
    plt.close(figure)


def run_check(
    close: pd.Series,
    log_path: Path = LOG_PATH,
    chart_path: Path = CHART_PATH,
    today: date | None = None,
) -> float:
    """Do the whole check on a series of closing prices: verify, write the log entry, then draw."""
    refuse_holdout_dates(close)
    result = buy_and_hold_return(close)
    log_result(close, result, log_path, today)
    save_chart(close, result, chart_path)
    return result


def main() -> None:
    """Load development-period SPY prices, run the check, and say where the results went."""
    from quantdesk.data.prices import load_daily  # Imported here so the tests need no price loader.

    prices = load_daily("SPY", period="dev")
    result = run_check(prices["close"])
    print(f"Buy-and-hold SPY return: {result * 100:+.2f}%. Check passed.")
    print(f"Logged to {LOG_PATH}")
    print(f"Chart saved to {CHART_PATH}")


if __name__ == "__main__":
    main()
