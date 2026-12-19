"""The five kill criteria from spec section 5.7, each as a number and a pass or fail.

The spec judges Track A on the holdout. On development data the same five
tests are reported but decide nothing. This file only does the arithmetic; it
does not know which period it was given.

Each criterion comes back as {"rule": ..., "value": ..., "passed": ...}.
"passed" is True, False, or None when the number cannot be worked out
(for example the average of no trades).
"""

import math

import pandas as pd

from quantdesk.backtest.metrics import bootstrap_mean_ci, top5_share

MIN_TRADES = 100
MAX_TOP5_SHARE = 0.5


def net_of(ledger: pd.DataFrame) -> pd.Series:
    """The ledger's profit-after-costs column as plain numbers (works on an empty ledger too)."""
    return pd.Series(ledger["net"]).astype(float)


def criterion(rule: str, value, passed) -> dict:
    """Bundle one criterion's wording, its number and its verdict."""
    return {"rule": rule, "value": value, "passed": passed}


def check_average(net: pd.Series) -> dict:
    """Criterion 1: the average trade must make money after costs."""
    rule = "Dead if average net profit per trade (1x costs) is zero or negative."
    if len(net) == 0:
        return criterion(rule, None, None)
    mean = float(net.mean())
    return criterion(rule, mean, mean > 0)


def check_interval(net: pd.Series) -> dict:
    """Criterion 2: the whole bootstrap 95% interval for the average trade must be above zero.

    The spec says "dead if the interval includes zero". An interval that sits
    wholly below zero does not include zero, but it is a sure loser, so it
    must not read as a pass either: only a low end above zero passes.
    """
    rule = (
        "Dead if the bootstrap 95% interval for average net profit per trade (1x costs) "
        "includes zero or lies below it."
    )
    low, high = bootstrap_mean_ci(net.to_numpy())
    if math.isnan(low) or math.isnan(high):
        return criterion(rule, None, None)
    whole_interval_above_zero = low > 0
    return criterion(rule, [low, high], whole_interval_above_zero)


def check_count(net: pd.Series) -> dict:
    """Criterion 3: there must be at least 100 trades."""
    rule = f"Dead if there are fewer than {MIN_TRADES} trades across development and holdout."
    count = int(len(net))
    return criterion(rule, count, count >= MIN_TRADES)


def check_double_costs(net_2x: pd.Series) -> dict:
    """Criterion 4: there must still be a profit when costs are doubled."""
    rule = "Dead if total net profit is gone (zero or negative) at 2x costs."
    total = float(net_2x.sum())
    return criterion(rule, total, total > 0)


def check_top5(net: pd.Series) -> dict:
    """Criterion 5: the best 5% of trades must not hold more than half of the total profit."""
    rule = "Dead if more than half of total net profit (1x costs) comes from the best 5% of trades."
    share = top5_share(net)
    if math.isnan(share):  # there is no total profit to take a share of
        return criterion(rule, None, None)
    return criterion(rule, share, share <= MAX_TOP5_SHARE)


def evaluate(ledger_1x: pd.DataFrame, ledger_2x: pd.DataFrame) -> dict:
    """Work out all five criteria from the ledgers at 1x and 2x costs."""
    net_1x = net_of(ledger_1x)
    net_2x = net_of(ledger_2x)
    return {
        "1_average_net_profit_above_zero": check_average(net_1x),
        "2_bootstrap_interval_excludes_zero": check_interval(net_1x),
        "3_at_least_100_trades": check_count(net_1x),
        "4_profit_survives_2x_costs": check_double_costs(net_2x),
        "5_best_5pct_at_most_half_of_profit": check_top5(net_1x),
    }
