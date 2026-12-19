"""Tests for the five kill criteria. Every ledger here is made up."""

import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.trades import ledger
from quantdesk.track_a.kill import evaluate

NAMES = [
    "1_average_net_profit_above_zero",
    "2_bootstrap_interval_excludes_zero",
    "3_at_least_100_trades",
    "4_profit_survives_2x_costs",
    "5_best_5pct_at_most_half_of_profit",
]


def made_up_ledger(net: list[float]) -> pd.DataFrame:
    """A ledger with only the column the kill criteria read: profit after costs."""
    return pd.DataFrame({"net": pd.Series(net, dtype=float)})


def healthy_net(shift: float = 0.0) -> list[float]:
    """120 trades that all make between 100 and 219 dollars, moved by `shift`."""
    return [100.0 + i + shift for i in range(120)]


def test_gives_a_rule_a_number_and_a_verdict_for_each_of_the_five():
    result = evaluate(made_up_ledger(healthy_net()), made_up_ledger(healthy_net(-50)))

    assert list(result) == NAMES
    for name in NAMES:
        assert set(result[name]) == {"rule", "value", "passed"}


def test_healthy_ledger_passes_all_five():
    result = evaluate(made_up_ledger(healthy_net()), made_up_ledger(healthy_net(-50)))

    for name in NAMES:
        assert result[name]["passed"] is True


def test_criterion_1_fails_when_the_average_trade_loses_money():
    losing = made_up_ledger(healthy_net(-300))

    result = evaluate(losing, losing)

    assert result[NAMES[0]]["passed"] is False
    assert result[NAMES[0]]["value"] == losing["net"].mean()


def test_criterion_2_fails_when_the_interval_includes_zero():
    mixed = made_up_ledger([100.0, -90.0] * 60 + [5.0])

    result = evaluate(mixed, mixed)

    low, high = result[NAMES[1]]["value"]
    assert low < 0 < high
    assert result[NAMES[1]]["passed"] is False


def test_criterion_3_fails_under_100_trades_and_reports_the_count():
    few = made_up_ledger(healthy_net()[:99])

    result = evaluate(few, few)

    assert result[NAMES[2]]["value"] == 99
    assert result[NAMES[2]]["passed"] is False


def test_criterion_4_fails_when_profit_is_gone_at_twice_the_costs():
    result = evaluate(made_up_ledger(healthy_net()), made_up_ledger(healthy_net(-300)))

    assert result[NAMES[3]]["passed"] is False
    assert result[NAMES[3]]["value"] == sum(healthy_net(-300))
    assert result[NAMES[0]]["passed"] is True


def test_criterion_5_flags_one_trade_holding_most_of_the_profit():
    one_big_winner = made_up_ledger([1.0] * 119 + [10_000.0])

    result = evaluate(one_big_winner, one_big_winner)

    assert result[NAMES[4]]["value"] > 0.5
    assert result[NAMES[4]]["passed"] is False


def test_criterion_5_cannot_be_judged_when_there_is_no_profit():
    losing = made_up_ledger(healthy_net(-300))

    result = evaluate(losing, losing)

    assert result[NAMES[4]]["value"] is None
    assert result[NAMES[4]]["passed"] is None


def test_empty_ledger_does_not_crash():
    empty = ledger([], CostModel())

    result = evaluate(empty, empty)

    assert result[NAMES[0]]["passed"] is None
    assert result[NAMES[1]]["passed"] is None
    assert result[NAMES[2]] == {"rule": result[NAMES[2]]["rule"], "value": 0, "passed": False}
    assert result[NAMES[4]]["passed"] is None


def test_one_trade_ledger_does_not_crash():
    single = made_up_ledger([25.0])

    result = evaluate(single, single)

    assert result[NAMES[0]]["passed"] is True
    assert result[NAMES[2]]["passed"] is False


def test_criterion_3_passes_with_exactly_100_trades():
    exactly_100 = made_up_ledger(healthy_net()[:100])

    result = evaluate(exactly_100, exactly_100)

    assert result[NAMES[2]]["passed"] is True


def test_criterion_1_fails_when_the_average_is_exactly_zero():
    flat = made_up_ledger([50.0, -50.0] * 60)

    result = evaluate(flat, flat)

    assert result[NAMES[0]]["value"] == 0.0
    assert result[NAMES[0]]["passed"] is False


def test_criterion_2_does_not_pass_when_the_whole_interval_is_below_zero():
    # Every trade loses, so the interval sits wholly below zero. Zero is not "inside" it,
    # but a strategy that surely loses must not show a pass here.
    losing = made_up_ledger(healthy_net(-300))

    result = evaluate(losing, losing)

    low, high = result[NAMES[1]]["value"]
    assert high < 0
    assert result[NAMES[1]]["passed"] is False


def test_criterion_2_passes_only_when_the_whole_interval_is_above_zero():
    winning = made_up_ledger(healthy_net())

    result = evaluate(winning, winning)

    low, high = result[NAMES[1]]["value"]
    assert low > 0
    assert result[NAMES[1]]["passed"] is True
