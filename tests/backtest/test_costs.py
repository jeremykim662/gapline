import pytest

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.trades import Leg, Trade


def spread_trade():
    """A 10 MNQ long / 19 MES short trade, the example in the plan."""
    legs = [
        Leg("MNQ", 10, 20000.0, 20010.0, 2.0),
        Leg("MES", -19, 5000.0, 5001.0, 5.0),
    ]
    return Trade("2020-01-02", "2020-01-03", legs, "target", {})


def test_spread_trade_cost_at_one_times():
    # 2 sides * 10 contracts * ($1.00 + $0.50) + 2 sides * 19 contracts * ($1.00 + $1.25)
    assert CostModel().trade_cost(spread_trade()) == pytest.approx(115.50)


def test_spread_trade_cost_at_two_times():
    assert CostModel(multiple=2.0).trade_cost(spread_trade()) == pytest.approx(231.00)


def test_short_and_long_legs_cost_the_same():
    long_trade = Trade("a", "b", [Leg("MES", 3, 5000.0, 5001.0, 5.0)], "target", {})
    short_trade = Trade("a", "b", [Leg("MES", -3, 5000.0, 5001.0, 5.0)], "target", {})
    model = CostModel()
    assert model.trade_cost(long_trade) == model.trade_cost(short_trade) == pytest.approx(13.50)


def test_custom_commission_and_slippage():
    trade = Trade("a", "b", [Leg("MNQ", 1, 20000.0, 20001.0, 2.0)], "target", {})
    model = CostModel(commission_per_side=0.25, slippage_ticks=2.0)
    # 2 sides * 1 contract * ($0.25 + 2 ticks * $0.50)
    assert model.trade_cost(trade) == pytest.approx(2.50)


def test_trade_with_no_legs_costs_nothing():
    assert CostModel().trade_cost(Trade("a", "b", [], "target", {})) == 0.0


def test_unknown_symbol_raises_an_error_naming_it():
    trade = Trade("a", "b", [Leg("SPY", 1, 400.0, 401.0, 1.0)], "target", {})
    with pytest.raises(ValueError, match="SPY"):
        CostModel().trade_cost(trade)
