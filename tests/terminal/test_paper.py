"""Tests for the paper account: pretend positions and their P&L. Every price here is made up."""

import pytest

from quantdesk.backtest.costs import CostModel
from quantdesk.terminal.paper import OrderError, PaperBook, hedge_quantity


def test_hedge_quantity_on_the_video_numbers():
    # $500,613 / $20 and $345,344 / $50 are the video's contract values turned back into prices.
    exact, whole = hedge_quantity("full", 1.306, 500_613 / 20, 345_344 / 50)

    assert round(exact, 2) == 1.89
    assert whole == 2


def test_micro_hedge_is_ten_times_finer():
    exact, whole = hedge_quantity("micro", 1.306, 500_613 / 20, 345_344 / 50)

    assert round(exact, 1) == 18.9
    assert whole == 19


def test_hedge_quantity_is_never_below_one_contract():
    assert hedge_quantity("full", 0.1, 25_000.0, 7_000.0)[1] == 1


def test_buy_is_long_nq_and_short_es():
    book = PaperBook()

    position = book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")

    assert [(leg.symbol, leg.contracts) for leg in position.legs] == [("NQ", 1), ("ES", -2)]


def test_sell_is_short_nq_and_long_es():
    book = PaperBook()

    position = book.open("sell", "full", 2, 25_000.0, 6_900.0, "09:30")

    assert [(leg.symbol, leg.contracts) for leg in position.legs] == [("NQ", -1), ("ES", 2)]


def test_micro_orders_use_the_micro_contracts():
    book = PaperBook()

    position = book.open("buy", "micro", 19, 25_000.0, 6_900.0, "09:30")

    assert [(leg.symbol, leg.contracts, leg.multiplier) for leg in position.legs] == [
        ("MNQ", 10, 2.0),
        ("MES", -19, 5.0),
    ]


def test_pnl_is_contracts_times_price_change_times_multiplier():
    book = PaperBook()
    book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")

    trade = book.close(25_010.0, 6_901.0, "09:35", "bar close")

    assert trade.legs[0].pnl == 1 * 10.0 * 20  # NQ: +$200
    assert trade.legs[1].pnl == -2 * 1.0 * 50  # ES: -$100
    assert trade.gross == 100.0
    assert book.position is None
    assert book.trades == [trade]


def test_costs_come_from_the_cost_model():
    book = PaperBook(CostModel())
    book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")
    trade = book.close(25_010.0, 6_901.0, "09:35", "bar close")

    normal, double = book.costs(trade)

    # Two sides x (1 NQ x ($1 + $5 tick) + 2 ES x ($1 + $12.50 tick)) = 2 x (6 + 27) = $66.
    assert normal == 66.0
    assert double == 132.0
    assert book.session_totals() == {"trades": 1, "gross": 100.0, "cost": 66.0, "net": 34.0}


def test_marking_an_open_position_updates_its_pnl_without_closing_it():
    book = PaperBook()
    book.open("sell", "full", 2, 25_000.0, 6_900.0, "09:30")

    book.mark(24_990.0, 6_899.0)

    assert book.position is not None
    assert book.open_trade().gross == (-1 * -10.0 * 20) + (2 * -1.0 * 50)


def test_a_second_order_while_a_position_is_open_is_refused():
    book = PaperBook()
    book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")

    with pytest.raises(OrderError):
        book.open("sell", "full", 2, 25_000.0, 6_900.0, "09:30")


def test_unknown_sides_and_sizes_are_refused():
    book = PaperBook()

    with pytest.raises(OrderError):
        book.open("hold", "full", 2, 25_000.0, 6_900.0, "09:30")
    with pytest.raises(OrderError):
        book.open("buy", "huge", 2, 25_000.0, 6_900.0, "09:30")


def test_ten_micros_carry_the_same_exposure_as_one_full_contract():
    full = PaperBook()
    micro = PaperBook()
    full.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")
    micro.open("buy", "micro", 19, 25_000.0, 6_900.0, "09:30")

    full.mark(25_010.0, 6_900.0)
    micro.mark(25_010.0, 6_900.0)

    assert full.open_trade().legs[0].pnl == micro.open_trade().legs[0].pnl == 200.0


def test_a_position_remembers_the_bar_it_should_exit_after():
    book = PaperBook()

    one_bar = book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30", exit_bar=41)
    assert one_bar.exit_bar == 41
    book.close(25_000.0, 6_900.0, "09:40", "one full bar")

    held = book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:45")
    assert held.exit_bar is None


def test_every_trade_records_whether_it_was_auto_or_manual():
    book = PaperBook()

    book.open("buy", "full", 2, 25_000.0, 6_900.0, "09:30")
    by_hand = book.close(25_001.0, 6_900.0, "09:35", "flatten")
    book.open("sell", "full", 2, 25_000.0, 6_900.0, "09:40", exit_bar=9, entry_bar=8, source="auto")
    by_rule = book.close(25_001.0, 6_900.0, "09:45", "one full bar", exit_bar=9)

    assert by_hand.meta["source"] == "manual"
    assert by_rule.meta["source"] == "auto"
    assert (by_rule.meta["entry_bar"], by_rule.meta["exit_bar"]) == (8, 9)


def test_closing_when_flat_does_nothing():
    book = PaperBook()

    assert book.close(25_000.0, 6_900.0, "09:35", "flatten") is None
    assert book.trades == []
