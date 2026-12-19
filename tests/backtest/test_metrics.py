import math

import pandas as pd
import pytest

from quantdesk.backtest.metrics import bootstrap_mean_ci, max_drawdown, trade_stats


def test_trade_stats_on_a_small_winning_set():
    stats = trade_stats(pd.Series([100.0, -50.0, 30.0, 20.0]))
    assert stats["n"] == 4
    assert stats["mean"] == pytest.approx(25.0)
    assert stats["median"] == pytest.approx(25.0)
    assert stats["total"] == pytest.approx(100.0)
    assert stats["win_rate"] == pytest.approx(0.75)
    # ceil(0.05 * 4) = 1 trade, the best one (100), out of a total of 100.
    assert stats["top5_share"] == pytest.approx(1.0)


def test_trade_stats_has_exactly_the_agreed_keys():
    stats = trade_stats(pd.Series([1.0, 2.0]))
    assert set(stats) == {"n", "mean", "median", "total", "win_rate", "top5_share"}


def test_top5_share_uses_the_best_five_percent_of_trades():
    # 40 trades of $10: the best ceil(0.05 * 40) = 2 trades are $20 of the $400 total.
    stats = trade_stats(pd.Series([10.0] * 40))
    assert stats["top5_share"] == pytest.approx(0.05)


def test_top5_share_is_nan_on_a_losing_set():
    stats = trade_stats(pd.Series([-10.0, 5.0, -20.0]))
    assert stats["total"] == pytest.approx(-25.0)
    assert math.isnan(stats["top5_share"])


def test_top5_share_is_nan_when_the_total_is_exactly_zero():
    assert math.isnan(trade_stats(pd.Series([10.0, -10.0]))["top5_share"])


def test_a_trade_of_exactly_zero_is_not_a_win():
    assert trade_stats(pd.Series([0.0, 10.0]))["win_rate"] == pytest.approx(0.5)


def test_trade_stats_with_no_trades():
    stats = trade_stats(pd.Series([], dtype=float))
    assert stats["n"] == 0
    assert stats["total"] == 0.0
    for key in ["mean", "median", "win_rate", "top5_share"]:
        assert math.isnan(stats[key])


def test_bootstrap_of_identical_values_returns_that_value_twice():
    low, high = bootstrap_mean_ci([12.5] * 200, n_boot=500)
    assert low == pytest.approx(12.5)
    assert high == pytest.approx(12.5)


def test_bootstrap_is_repeatable_with_the_same_seed():
    values = [100.0, -50.0, 30.0, 20.0, -5.0, 60.0, -80.0, 15.0]
    first = bootstrap_mean_ci(values, n_boot=500, seed=7)
    second = bootstrap_mean_ci(values, n_boot=500, seed=7)
    assert first == second


def test_bootstrap_changes_with_a_different_seed():
    values = [100.0, -50.0, 30.0, 20.0, -5.0, 60.0, -80.0, 15.0]
    assert bootstrap_mean_ci(values, n_boot=500, seed=1) != bootstrap_mean_ci(values, n_boot=500, seed=2)


def test_bootstrap_interval_surrounds_the_mean_and_low_is_below_high():
    values = [100.0, -50.0, 30.0, 20.0, -5.0, 60.0, -80.0, 15.0]
    mean = sum(values) / len(values)
    low, high = bootstrap_mean_ci(values, n_boot=2000)
    assert low < mean < high


def test_a_narrower_interval_sits_inside_a_wider_one():
    values = [100.0, -50.0, 30.0, 20.0, -5.0, 60.0, -80.0, 15.0]
    wide_low, wide_high = bootstrap_mean_ci(values, n_boot=2000, ci=0.95)
    narrow_low, narrow_high = bootstrap_mean_ci(values, n_boot=2000, ci=0.50)
    assert wide_low < narrow_low < narrow_high < wide_high


def test_bootstrap_accepts_a_pandas_series():
    low, high = bootstrap_mean_ci(pd.Series([1.0, 2.0, 3.0]), n_boot=200)
    assert 1.0 <= low <= high <= 3.0


def test_bootstrap_with_no_values_gives_nan():
    low, high = bootstrap_mean_ci([], n_boot=100)
    assert math.isnan(low) and math.isnan(high)


def test_drawdown_of_the_plan_example_is_30():
    assert max_drawdown(pd.Series([100.0, 120.0, 90.0, 130.0])) == pytest.approx(30.0)


def test_drawdown_is_zero_when_equity_only_rises():
    assert max_drawdown(pd.Series([1.0, 2.0, 3.0])) == 0.0


def test_drawdown_measures_from_the_highest_peak_so_far():
    # Peak 150, later low 60: a fall of 90, bigger than the first dip of 20.
    assert max_drawdown(pd.Series([100.0, 80.0, 150.0, 100.0, 60.0, 70.0])) == pytest.approx(90.0)


def test_drawdown_of_an_empty_series_is_zero():
    assert max_drawdown(pd.Series([], dtype=float)) == 0.0
