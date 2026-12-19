"""Numbers that sum up a list of trades: averages, how sure we are of the average, and the worst fall."""

import math

import numpy as np
import pandas as pd


def top5_share(net: pd.Series) -> float:
    """Share of the total profit that came from the best 5% of trades. nan if there was no profit."""
    total = float(net.sum())
    if total <= 0:
        return math.nan
    how_many = math.ceil(0.05 * len(net))
    best = net.sort_values(ascending=False).head(how_many)
    return float(best.sum()) / total


def trade_stats(net: pd.Series) -> dict:
    """Sum up per-trade profit after costs: count, mean, median, total, win rate, top-5% share."""
    net = pd.Series(net, dtype=float)
    n = len(net)
    if n == 0:
        return {
            "n": 0,
            "mean": math.nan,
            "median": math.nan,
            "total": 0.0,
            "win_rate": math.nan,
            "top5_share": math.nan,
        }
    winners = int((net > 0).sum())
    return {
        "n": n,
        "mean": float(net.mean()),
        "median": float(net.median()),
        "total": float(net.sum()),
        "win_rate": winners / n,
        "top5_share": top5_share(net),
    }


def bootstrap_mean_ci(values, n_boot: int = 10_000, ci: float = 0.95, seed: int = 0) -> tuple[float, float]:
    """Give a low and a high number that the true average trade probably sits between.

    How: draw the same number of trades at random from the list (a trade can be drawn more
    than once), take their average, and repeat n_boot times. The answer is the range that
    holds the middle `ci` share of those averages. The same seed always gives the same answer.
    """
    values = np.asarray(values, dtype=float)
    if len(values) == 0:
        return (math.nan, math.nan)
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    for i in range(n_boot):
        sample = rng.choice(values, size=len(values), replace=True)
        means[i] = sample.mean()
    tail = (1.0 - ci) / 2.0
    low = np.quantile(means, tail)
    high = np.quantile(means, 1.0 - tail)
    return (float(low), float(high))


def max_drawdown(equity: pd.Series) -> float:
    """The largest fall in dollars from a high point to a later low point, as a positive number."""
    equity = pd.Series(equity, dtype=float)
    if len(equity) == 0:
        return 0.0
    highest_so_far = equity.cummax()
    falls = highest_so_far - equity
    return float(falls.max())
