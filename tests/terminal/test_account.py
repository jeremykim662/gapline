"""Tests for the $1,000 paper account: the bookkeeping, the smallest trade size, and what happens at zero.

Every price here is made up, and time moves only when a test steps the desk.
"""

import pytest

from quantdesk.terminal.account import START_BALANCE, Account, checked_balance
from quantdesk.terminal.paper import EMPTY_ACCOUNT, OrderError, PaperBook, hedge_quantity
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk


def net_of(desk, trade):
    """Dollars a finished trade made after normal costs."""
    return trade.gross - desk.book.costs(trade)[0]


def run_until_empty(desk, most=3000):
    """Step the desk until the account is empty. Fails the test if that never happens."""
    for _ in range(most):
        if desk.account.is_empty:
            return
        desk.step()
    raise AssertionError("the account never emptied")


# ---- the account by itself ----


def test_a_new_account_starts_with_1000_dollars_and_nothing_else():
    account = Account()

    assert START_BALANCE == 1000.0
    assert account.start_balance == 1000.0
    assert account.balance == 1000.0
    assert account.money_generated == 0.0
    assert account.money_generated_percent == 0.0
    assert account.high == 1000.0
    assert (account.max_drawdown, account.max_drawdown_percent) == (0.0, 0.0)
    assert (account.trades, account.wins, account.losses) == (0, 0, 0)
    assert account.history == []
    assert account.is_empty is False


def test_the_balance_is_the_start_plus_every_closed_trades_net():
    account = Account()

    for net in (25.0, -40.5, 8.0, -12.0):
        account.record(net)

    assert account.balance == pytest.approx(1000 + 25 - 40.5 + 8 - 12)
    assert account.history == pytest.approx([1025.0, 984.5, 992.5, 980.5])
    assert (account.trades, account.wins, account.losses) == (4, 2, 2)


def test_money_generated_in_dollars_and_as_a_percent_of_the_start():
    winning = Account(2000.0)
    winning.record(150.0)
    losing = Account(1000.0)
    losing.record(-42.5)

    assert winning.money_generated == pytest.approx(150.0)
    assert winning.money_generated_percent == pytest.approx(7.5)
    assert losing.money_generated == pytest.approx(-42.5)
    assert losing.money_generated_percent == pytest.approx(-4.25)


def test_the_highest_balance_and_the_largest_fall_from_a_high():
    account = Account(1000.0)

    # balance: 1100 (new high), 880 (down 220 from 1100), 930, 1230 (new high), 1130 (down 100)
    for net in (100.0, -220.0, 50.0, 300.0, -100.0):
        account.record(net)

    assert account.high == pytest.approx(1230.0)
    assert account.max_drawdown == pytest.approx(220.0)  # the 1100 -> 880 fall, not the later smaller one
    assert account.max_drawdown_percent == pytest.approx(20.0)  # 220 is 20% of the 1100 it fell from


def test_a_fall_that_deepens_keeps_being_measured_from_the_same_high():
    account = Account(1000.0)

    for net in (-100.0, 50.0, -200.0):  # 900, 950, 750: the high is still the 1000 it started with
        account.record(net)

    assert account.high == 1000.0
    assert account.max_drawdown == pytest.approx(250.0)
    assert account.max_drawdown_percent == pytest.approx(25.0)


def test_equity_is_the_balance_plus_the_open_trade():
    account = Account(1000.0)
    account.record(-20.0)

    assert account.equity(open_pnl=15.0) == pytest.approx(995.0)
    assert account.equity(open_pnl=None) == pytest.approx(980.0)  # nothing open
    assert account.balance == pytest.approx(980.0)  # looking at equity changes nothing


@pytest.mark.parametrize("last_trade, empty", [(-99.0, False), (-100.0, True), (-140.0, True)])
def test_the_account_is_empty_at_zero_or_below(last_trade, empty):
    account = Account(100.0)

    account.record(last_trade)

    assert account.is_empty is empty


def test_reset_puts_everything_back():
    account = Account(1000.0)
    for net in (100.0, -300.0):
        account.record(net)

    account.reset()

    assert (account.balance, account.high, account.history) == (1000.0, 1000.0, [])
    assert (account.max_drawdown, account.max_drawdown_percent) == (0.0, 0.0)
    assert (account.trades, account.wins, account.losses) == (0, 0, 0)

    account.reset(250.0)
    assert (account.start_balance, account.balance, account.high) == (250.0, 250.0, 250.0)


@pytest.mark.parametrize("bad", [0, -5, float("nan"), float("inf"), float("-inf"), "lots", None, True])
def test_a_starting_balance_must_be_a_finite_number_above_zero(bad):
    with pytest.raises(ValueError, match="above zero"):
        checked_balance(bad)
    with pytest.raises(ValueError):
        Account(bad)

    account = Account(1000.0)
    account.record(-10.0)
    if bad is not None:  # for reset, "no amount given" means "keep the one it has"
        with pytest.raises(ValueError):
            account.reset(bad)
        assert (account.start_balance, account.balance, account.trades) == (1000.0, 990.0, 1)  # nothing changed


# ---- the smallest size ----


def test_the_smallest_size_is_one_mnq_against_the_rounded_hedge():
    exact, whole = hedge_quantity("smallest", 1.306, 500_613 / 20, 345_344 / 50)
    book = PaperBook()

    position = book.open("buy", "smallest", whole, 25_000.0, 6_900.0, "09:30")

    assert round(exact, 2) == 1.89  # the same ratio as 1 NQ against ES: both sides are a tenth the size
    assert whole == 2
    assert [(leg.symbol, leg.contracts, leg.multiplier) for leg in position.legs] == [
        ("MNQ", 1, 2.0),
        ("MES", -2, 5.0),
    ]


def test_the_smallest_hedge_is_never_below_one_contract():
    assert hedge_quantity("smallest", 0.1, 25_000.0, 7_000.0)[1] == 1


def test_one_mnq_against_two_mes_costs_12_dollars_in_and_out():
    book = PaperBook()
    book.open("sell", "smallest", 2, 25_000.0, 6_900.0, "09:30")

    trade = book.close(25_000.0, 6_900.0, "09:35", "flatten")

    # 2 sides x (1 MNQ x ($1 + $0.50) + 2 MES x ($1 + $1.25)) = 2 x (1.50 + 4.50)
    assert book.costs(trade) == (12.0, 24.0)


# ---- the account inside the paper book ----


def test_the_book_banks_each_closed_trade_after_costs():
    book = PaperBook()

    book.open("buy", "smallest", 2, 25_000.0, 6_900.0, "09:30")
    book.close(25_020.0, 6_901.0, "09:35", "flatten")  # MNQ +20 x $2 = +40; MES -2 x 1 x $5 = -10; costs 12
    book.open("sell", "smallest", 2, 25_020.0, 6_901.0, "09:40")
    book.close(25_030.0, 6_901.0, "09:45", "flatten")  # MNQ -1 x 10 x $2 = -20; costs 12

    assert book.account.history == pytest.approx([1018.0, 986.0])
    assert book.account.balance == pytest.approx(986.0)
    assert (book.account.wins, book.account.losses) == (1, 1)
    assert [trade.meta["balance_after"] for trade in book.trades] == pytest.approx([1018.0, 986.0])


def test_an_open_trade_is_not_in_the_balance_until_it_closes():
    book = PaperBook()
    book.open("buy", "smallest", 2, 25_000.0, 6_900.0, "09:30")

    book.mark(25_100.0, 6_900.0)  # +$200 on paper so far

    assert book.open_trade().gross == pytest.approx(200.0)
    assert book.account.balance == 1000.0
    assert book.account.trades == 0

    book.close(25_100.0, 6_900.0, "09:35", "flatten")
    assert book.account.balance == pytest.approx(1188.0)


def test_the_book_can_start_with_another_balance():
    assert PaperBook(start_balance=250.0).account.balance == 250.0


def test_an_empty_account_takes_no_new_orders():
    book = PaperBook(start_balance=12.0)
    book.open("buy", "smallest", 2, 25_000.0, 6_900.0, "09:30")
    book.close(25_000.0, 6_900.0, "09:35", "flatten")  # no price change, $12 of costs: exactly zero left
    assert book.account.balance == 0.0

    with pytest.raises(OrderError, match="the paper account is empty; reset it to continue"):
        book.open("buy", "smallest", 2, 25_000.0, 6_900.0, "09:40")
    assert book.position is None
    assert "the paper account is empty; reset it to continue" in EMPTY_ACCOUNT


def test_resetting_the_book_clears_the_trades_and_is_refused_with_a_position_open():
    book = PaperBook()
    book.open("buy", "smallest", 2, 25_000.0, 6_900.0, "09:30")
    book.close(25_010.0, 6_900.0, "09:35", "flatten")
    book.open("sell", "smallest", 2, 25_010.0, 6_900.0, "09:40")

    with pytest.raises(OrderError, match="[Ff]latten"):
        book.reset()
    assert len(book.trades) == 1 and book.account.balance == pytest.approx(1008.0)  # untouched

    book.close(25_010.0, 6_900.0, "09:45", "flatten")
    book.reset()
    assert book.trades == []
    assert (book.account.balance, book.account.trades) == (1000.0, 0)


# ---- the desk ----


def test_the_desk_starts_with_1000_dollars_and_the_smallest_size():
    desk = Desk(Simulator(seed=5))

    account = desk.snapshot()["account"]

    assert desk.size == "smallest"
    assert (account["start"], account["balance"], account["generated"]) == (1000.0, 1000.0, 0.0)
    assert account["generated_percent"] == 0.0
    assert account["open_pnl"] is None
    assert account["equity"] == 1000.0
    assert account["history"] == [1000.0]  # the chart starts at the starting balance
    assert account["empty"] is False
    assert "Margin is ignored" in account["note"]
    assert account["note"] == ("Paper account on simulated prices. Margin is ignored: a real broker would need "
                               "far more than $1,000 to hold these positions.")


def test_an_order_with_no_size_given_is_the_smallest():
    desk = Desk(Simulator(seed=5))

    desk.order("buy")

    legs = desk.book.position.legs
    assert (legs[0].symbol, legs[0].contracts) == ("MNQ", 1)
    assert (legs[1].symbol, legs[1].contracts) == ("MES", -desk.snapshot()["hedge"]["smallest_rounded"])
    assert desk.snapshot()["hedge"]["smallest_rounded"] == desk.snapshot()["hedge"]["rounded"]


def test_a_manual_trade_moves_the_balance_by_its_net_only_when_it_closes():
    desk = Desk(Simulator(seed=5))
    desk.order("buy")
    desk.advance(0.0)
    desk.advance(5.0)  # half a bar later the position has a paper profit or loss

    while_open = desk.snapshot()["account"]
    open_trade = desk.book.open_trade()
    assert while_open["balance"] == 1000.0  # not counted yet
    open_net = open_trade.gross - desk.book.costs(open_trade)[0]  # after the costs of getting in and out
    assert open_trade.gross != 0
    assert while_open["open_pnl"] == pytest.approx(open_net, abs=0.005)
    assert while_open["equity"] == pytest.approx(1000.0 + open_net, abs=0.005)

    desk.step()
    desk.step()
    after = desk.snapshot()["account"]
    trade = desk.book.trades[0]
    assert after["balance"] == pytest.approx(1000.0 + net_of(desk, trade))
    assert after["generated"] == pytest.approx(net_of(desk, trade))
    assert after["generated_percent"] == pytest.approx(net_of(desk, trade) / 10, abs=0.005)
    assert after["open_pnl"] is None
    assert after["history"] == pytest.approx([1000.0, 1000.0 + net_of(desk, trade)])
    assert after["trades"] == 1 and after["wins"] + after["losses"] == 1


def test_auto_trades_run_the_account_by_themselves():
    desk = Desk(Simulator(seed=5), auto=True)

    desk.step_many(300)

    nets = [net_of(desk, trade) for trade in desk.book.trades]
    account = desk.snapshot()["account"]
    assert len(nets) >= 5
    assert account["balance"] == pytest.approx(1000.0 + sum(nets))
    assert account["trades"] == len(nets)
    assert account["wins"] == sum(net > 0 for net in nets)
    assert account["losses"] == sum(net < 0 for net in nets)
    assert len(account["history"]) == len(nets) + 1
    assert account["history"][-1] == account["balance"]
    assert account["max_drawdown"] == pytest.approx(desk.account.max_drawdown)
    assert account["max_drawdown"] > 0
    assert {leg.symbol for trade in desk.book.trades for leg in trade.legs} == {"MNQ", "MES"}


def test_the_panel_words_say_the_numbers():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.step_many(300)

    account = desk.snapshot()["account"]

    assert account["start_text"] == "$1,000.00"
    assert account["balance_text"].startswith("$")
    assert "%" in account["generated_text"] and "$" in account["generated_text"]
    assert "%" in account["drawdown_text"]
    assert f"{account['wins']} won" in account["trades_text"] and f"{account['losses']} lost" in account["trades_text"]
    assert "by itself" in account["status"]


def test_the_ticket_offers_three_sizes_and_says_how_large_each_is_next_to_the_account():
    desk = Desk(Simulator(seed=5))

    ticket = desk.snapshot()["ticket"]

    assert list(ticket) == ["smallest", "micro", "full"]
    assert desk.snapshot()["hedge"]["smallest_rounded"] == 2
    assert ticket["smallest"]["buy_label"] == "Buy 1 MNQ, sell 2 MES"
    assert ticket["smallest"]["cost_text"] == "Costs in and out: $12.00"
    assert ticket["full"]["cost_text"] == "Costs in and out: $66.00"
    for size in ticket:
        assert "times the $1,000 account" in ticket[size]["note"]
    smallest_times = int(ticket["smallest"]["note"].split(" times the")[0].split()[-1].replace(",", ""))
    full_times = int(ticket["full"]["note"].split(" times the")[0].split()[-1].replace(",", ""))
    assert 40 < smallest_times < 70  # one MNQ is about $50,000 of NQ
    assert full_times == pytest.approx(10 * smallest_times, abs=6)


# ---- when the account is empty ----


def test_when_the_account_empties_auto_switches_itself_off_and_orders_are_refused():
    desk = Desk(Simulator(seed=5), auto=True, start_balance=20.0)

    run_until_empty(desk)

    assert desk.account.balance <= 0
    assert desk.auto is False
    assert desk.book.position is None
    with pytest.raises(OrderError, match="the paper account is empty; reset it to continue"):
        desk.order("buy")
    with pytest.raises(OrderError, match="the paper account is empty; reset it to continue"):
        desk.set_auto(True)
    assert desk.auto is False

    trades_when_emptied = len(desk.book.trades)
    desk.step_many(200)  # signals keep coming; nothing more is traded
    assert len(desk.book.trades) == trades_when_emptied
    assert desk.book.position is None


def test_the_panel_says_why_auto_stopped():
    desk = Desk(Simulator(seed=5), auto=True, start_balance=20.0)
    run_until_empty(desk)

    state = desk.snapshot()

    assert state["account"]["empty"] is True
    assert "empty" in state["account"]["status"].lower()
    assert "auto-trade switched itself off" in state["account"]["status"]
    assert "Reset" in state["account"]["status"]
    assert state["auto"]["on"] is False


def test_flatten_still_works_on_an_empty_account_and_harms_nothing():
    desk = Desk(Simulator(seed=5), auto=True, start_balance=20.0)
    run_until_empty(desk)

    assert desk.order("flatten") == "Already flat"


def test_a_manual_trade_can_empty_the_account_too():
    desk = Desk(Simulator(seed=5), start_balance=1.0)  # auto is off; one $12 round trip is enough

    while not desk.account.is_empty:
        desk.order("buy")
        desk.order("flatten")

    with pytest.raises(OrderError, match="the paper account is empty"):
        desk.order("sell")
    status = desk.snapshot()["account"]["status"]
    assert "empty" in status.lower()
    assert "switched itself off" not in status  # auto was never on, so the panel does not claim it was


# ---- reset ----


def test_reset_restores_the_account_clears_the_history_and_turns_auto_back_on():
    desk = Desk(Simulator(seed=5), auto=True, start_balance=20.0)
    run_until_empty(desk)

    desk.reset_account()

    account = desk.snapshot()["account"]
    assert desk.auto is True  # it was on before the account emptied
    assert (account["balance"], account["start"], account["trades"]) == (20.0, 20.0, 0)
    assert (account["max_drawdown"], account["wins"], account["losses"]) == (0.0, 0, 0)
    assert account["history"] == [20.0]
    assert account["empty"] is False
    assert desk.book.trades == []
    assert desk.snapshot()["trades"] == []
    assert (desk.signals_seen, desk.signals_skipped) == (0, 0)

    desk.step_many(300)  # and it trades again by itself
    assert len(desk.book.trades) > 0


def test_reset_does_not_turn_auto_on_if_it_was_off_before():
    desk = Desk(Simulator(seed=5), start_balance=1.0)
    while not desk.account.is_empty:
        desk.order("buy")
        desk.order("flatten")

    desk.reset_account()

    assert desk.auto is False
    assert desk.account.balance == 1.0


def test_reset_leaves_auto_as_it_is_when_the_account_was_not_empty():
    on = Desk(Simulator(seed=5), auto=True)
    off = Desk(Simulator(seed=5))
    on.step_many(100)

    on.reset_account()
    off.reset_account()

    assert (on.auto, off.auto) == (True, False)
    assert on.account.balance == 1000.0 and on.book.trades == []


def test_reset_can_set_a_new_starting_balance():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.step_many(100)

    desk.reset_account(2500.0)

    account = desk.snapshot()["account"]
    assert (account["start"], account["balance"]) == (2500.0, 2500.0)
    assert "times the $2,500 account" in desk.snapshot()["ticket"]["smallest"]["note"]
    assert "$2,500" in account["note"]


def test_reset_is_refused_while_a_position_is_open():
    desk = Desk(Simulator(seed=5))
    desk.order("buy", auto_exit=False)

    with pytest.raises(OrderError, match="[Ff]latten"):
        desk.reset_account()

    assert desk.book.position is not None


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), "lots"])
def test_reset_refuses_a_starting_balance_that_cannot_work(bad):
    desk = Desk(Simulator(seed=5), auto=True)
    desk.step_many(100)
    trades = len(desk.book.trades)

    with pytest.raises(ValueError, match="above zero"):
        desk.reset_account(bad)

    assert len(desk.book.trades) == trades  # nothing was cleared
    assert desk.account.start_balance == 1000.0


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf")])
def test_a_desk_cannot_start_with_a_balance_that_cannot_work(bad):
    with pytest.raises(ValueError, match="above zero"):
        Desk(Simulator(seed=5), start_balance=bad)
