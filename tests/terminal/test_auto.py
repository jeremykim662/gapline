"""Tests for automatic paper trading: the desk enters by itself when the checks pass and exits one bar later.

Everything is simulated and paper-only. Time moves only when the test steps the desk.
"""

import pytest

from quantdesk.terminal.analysis import (
    check_big_enough,
    check_same_direction,
    check_smaller_error,
    entry_side,
)
from quantdesk.terminal.simulator import Simulator, bar_label
from quantdesk.terminal.state import Desk, OrderError

BARS = 300


def run_and_record(desk, bars=BARS):
    """Step the desk bar by bar and keep each finished bar's analysis, by bar index."""
    seen = {}
    for _ in range(bars):
        desk.step()
        analysis = desk.history[-1]
        seen[analysis.index] = analysis
    return seen


def all_trades(desk):
    """Every finished trade plus the open position (dressed as a trade), oldest first."""
    trades = list(desk.book.trades)
    if desk.book.position is not None:
        trades.append(desk.book.open_trade())
    return trades


def passes_by_hand(analysis, with_depth=True):
    """The entry rule written out separately here: no check that has data may fail."""
    statuses = [check.status for check in analysis.checks]
    if with_depth:
        return statuses == ["pass", "pass", "pass"]
    return statuses[0] == "pass"


def plain(trades):
    """Trades as plain tuples so two runs can be compared."""
    rows = []
    for trade in trades:
        legs = [(leg.symbol, leg.contracts, leg.entry_price, leg.exit_price) for leg in trade.legs]
        rows.append((trade.entry_time, trade.exit_time, trade.exit_reason, trade.meta["source"], legs))
    return rows


# ---- the rule itself ----


def test_the_rule_enters_only_when_all_three_checks_pass():
    passing = [check_big_enough(-5, 4.45), check_same_direction(-5, -0.024), check_smaller_error(3, 5)]
    small = [check_big_enough(-1, 4.45), check_same_direction(-1, -0.024), check_smaller_error(0.5, 1)]
    wrong_way = [check_big_enough(-5, 4.45), check_same_direction(-5, 0.024), check_smaller_error(3, 5)]
    no_help = [check_big_enough(-5, 4.45), check_same_direction(-5, -0.024), check_smaller_error(6, 5)]

    assert entry_side(passing, -5) == "buy"
    assert entry_side(small, -1) is None
    assert entry_side(wrong_way, -5) is None
    assert entry_side(no_help, -5) is None


def test_the_rule_buys_below_zero_and_sells_above():
    below = [check_big_enough(-5, 4.45), check_same_direction(-5, -0.024), check_smaller_error(3, 5)]
    above = [check_big_enough(5, 4.45), check_same_direction(5, 0.024), check_smaller_error(3, 5)]

    assert entry_side(below, -5) == "buy"
    assert entry_side(above, 5) == "sell"


def test_without_depth_the_rule_uses_check_1_alone():
    big = [check_big_enough(5, 4.45), check_same_direction(5, None), check_smaller_error(None, None)]
    small = [check_big_enough(1, 4.45), check_same_direction(1, None), check_smaller_error(None, None)]

    assert entry_side(big, 5) == "sell"
    assert entry_side(small, 1) is None


# ---- off by default ----


def test_auto_is_off_by_default_and_then_places_no_trades():
    desk = Desk(Simulator(seed=5))

    seen = run_and_record(desk)

    assert desk.auto is False
    assert any(analysis.signal for analysis in seen.values())  # there were signals to take
    assert all_trades(desk) == []
    assert desk.snapshot()["auto"]["on"] is False


# ---- on: trades exactly where the checks pass ----


def test_auto_trades_on_exactly_the_bars_where_the_checks_pass():
    desk = Desk(Simulator(seed=5), auto=True)

    seen = run_and_record(desk)

    passing_bars = [index for index, analysis in seen.items() if passes_by_hand(analysis)]
    entry_bars = [trade.meta["entry_bar"] for trade in all_trades(desk)]
    assert len(passing_bars) >= 5  # the run really did contain signals
    assert entry_bars == passing_bars
    assert len(passing_bars) < BARS / 2  # and plenty of bars with none


def test_auto_direction_follows_the_sign_of_the_gap():
    desk = Desk(Simulator(seed=5), auto=True)

    seen = run_and_record(desk)

    sides = set()
    for trade in all_trades(desk):
        gap = seen[trade.meta["entry_bar"]].gap
        expected = "buy" if gap < 0 else "sell"
        nq_leg, es_leg = trade.legs
        assert trade.meta["side"] == expected
        assert (nq_leg.contracts > 0) == (gap < 0)  # gap below zero: long NQ
        assert (es_leg.contracts < 0) == (gap < 0)  # ...and short ES
        sides.add(expected)
    assert sides == {"buy", "sell"}  # both directions were exercised


def test_auto_enters_at_the_signal_bars_close_and_exits_exactly_one_bar_later():
    desk = Desk(Simulator(seed=5), auto=True)

    run_and_record(desk)

    assert len(desk.book.trades) >= 5
    for trade in desk.book.trades:
        entry_bar = trade.meta["entry_bar"]
        nq_leg, es_leg = trade.legs
        assert trade.meta["exit_bar"] == entry_bar + 1
        assert nq_leg.entry_price == desk.sim.closed_bars("NQ")[entry_bar].close
        assert es_leg.entry_price == desk.sim.closed_bars("ES")[entry_bar].close
        assert nq_leg.exit_price == desk.sim.closed_bars("NQ")[entry_bar + 1].close
        assert es_leg.exit_price == desk.sim.closed_bars("ES")[entry_bar + 1].close
        assert trade.entry_time == bar_label(entry_bar)
        assert trade.exit_time == bar_label(entry_bar + 1)
        assert trade.exit_reason == "one full bar"
        assert trade.meta["source"] == "auto"


def test_auto_uses_the_hedge_quantity_shown_for_the_signal_bar():
    desk = Desk(Simulator(seed=5), auto=True)
    hedge_at = {}
    for _ in range(BARS):
        desk.step()
        hedge_at[desk.history[-1].index] = desk.snapshot()["hedge"]["smallest_rounded"]

    for trade in desk.book.trades:
        nq_leg, es_leg = trade.legs
        assert abs(nq_leg.contracts) == 1
        assert abs(es_leg.contracts) == hedge_at[trade.meta["entry_bar"]]


def test_auto_never_holds_two_positions_and_waits_while_one_is_open():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.order("buy", auto_exit=False)  # a manual position held by hand

    seen = run_and_record(desk, 150)

    signals = sum(passes_by_hand(analysis) for analysis in seen.values())
    assert signals > 0
    assert desk.book.trades == []  # nothing was opened on top of it
    assert desk.book.position.source == "manual"
    assert desk.snapshot()["auto"]["skipped"] == signals

    desk.order("flatten")
    run_and_record(desk, 150)
    assert any(trade.meta["source"] == "auto" for trade in desk.book.trades)


def test_a_manual_order_is_still_allowed_with_auto_on_and_obeys_one_position():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.order("sell")  # flat, so a manual order is fine
    assert desk.book.position.source == "manual"

    with pytest.raises(OrderError):
        desk.order("buy")

    # Step until auto opens a position of its own, then try to trade over it.
    for _ in range(BARS):
        desk.step()
        if desk.book.position is not None and desk.book.position.source == "auto":
            break
    assert desk.book.position.source == "auto"
    with pytest.raises(OrderError):
        desk.order("buy")
    assert desk.book.trades[0].meta["source"] == "manual"


def test_auto_uses_the_selected_size():
    desk = Desk(Simulator(seed=5), auto=True, size="micro", start_balance=1_000_000.0)

    run_and_record(desk)

    assert len(desk.book.trades) >= 5
    for trade in desk.book.trades:
        assert [leg.symbol for leg in trade.legs] == ["MNQ", "MES"]
        assert abs(trade.legs[0].contracts) == 10
        assert trade.meta["size"] == "micro"


# ---- stepping many bars at once ----


def test_stepping_many_bars_in_one_call_gives_the_same_trades_as_one_at_a_time():
    one_at_a_time = Desk(Simulator(seed=5), auto=True)
    all_at_once = Desk(Simulator(seed=5), auto=True)

    for _ in range(BARS):
        one_at_a_time.step()
    all_at_once.step_many(BARS)

    assert len(one_at_a_time.book.trades) >= 5
    assert plain(all_at_once.book.trades) == plain(one_at_a_time.book.trades)


def test_bars_that_close_together_after_a_pause_are_each_checked():
    by_clock = Desk(Simulator(seed=5), auto=True, seconds_per_bar=1.0)
    by_hand = Desk(Simulator(seed=5), auto=True)

    by_clock.advance(0.0)
    now = 0.0
    while len(by_clock.sim.closed_bars("NQ")) < len(by_hand.sim.closed_bars("NQ")) + BARS:
        now += 3.0  # three bars fall due at once, every time
        by_clock.advance(now)
    by_hand.step_many(BARS)

    assert plain(by_clock.book.trades) == plain(by_hand.book.trades)


# ---- no depth data ----


def test_without_depth_auto_trades_on_check_1_alone():
    desk = Desk(Simulator(seed=5, with_depth=False), auto=True)

    seen = run_and_record(desk)

    big_bars = [index for index, a in seen.items() if abs(a.gap) >= a.fit.threshold]
    entry_bars = [trade.meta["entry_bar"] for trade in all_trades(desk)]
    assert len(big_bars) >= 10
    assert entry_bars == big_bars
    assert "check 1 alone" in desk.snapshot()["auto"]["rule"]


# ---- switching it on and off ----


def test_auto_can_be_switched_on_and_off_while_running():
    desk = Desk(Simulator(seed=5))
    run_and_record(desk, 100)
    assert all_trades(desk) == []

    desk.set_auto(True)
    run_and_record(desk, 150)
    count_while_on = len(all_trades(desk))
    assert count_while_on > 0

    desk.set_auto(False)
    run_and_record(desk, 150)

    # A position opened while auto was on still exits after its one bar; nothing new is opened.
    assert desk.book.position is None
    assert len(desk.book.trades) == count_while_on


def test_set_auto_can_change_the_size_and_refuses_a_size_it_does_not_know():
    desk = Desk(Simulator(seed=5))

    desk.set_auto(True, size="micro")
    assert (desk.auto, desk.size) == (True, "micro")
    desk.set_auto(False)
    assert (desk.auto, desk.size) == (False, "micro")  # leaving size out keeps it
    with pytest.raises(ValueError):
        desk.set_auto(True, size="huge")
    assert (desk.auto, desk.size) == (False, "micro")
    with pytest.raises(ValueError):
        Desk(Simulator(seed=5), size="huge")


# ---- what the screen is told ----


def test_the_state_shows_auto_and_its_counts():
    desk = Desk(Simulator(seed=5), auto=True)
    seen = run_and_record(desk)
    signals = sum(passes_by_hand(analysis) for analysis in seen.values())

    auto = desk.snapshot()["auto"]

    assert auto["on"] is True
    assert auto["size"] == "smallest"
    assert auto["signals"] == signals
    assert auto["auto_trades"] == len(desk.book.trades)
    assert auto["manual_trades"] == 0
    assert auto["skipped"] == 0
    assert "PAPER" in auto["badge"] and "AUTO" in auto["badge"]
    assert "all three checks" in auto["rule"]


def test_the_closed_trades_list_marks_each_trade_auto_or_manual():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.order("buy")
    run_and_record(desk, 120)

    sources = [row["source"] for row in desk.snapshot()["trades"]]
    everything = {trade.meta["source"] for trade in desk.book.trades}

    assert set(sources) <= {"auto", "manual"}
    assert everything == {"auto", "manual"}
    assert desk.snapshot()["auto"]["manual_trades"] == 1


def test_the_closed_trades_list_holds_the_newest_twenty_newest_first():
    desk = Desk(Simulator(seed=5), auto=True)
    desk.step_many(900)
    assert len(desk.book.trades) > 20

    rows = desk.snapshot()["trades"]

    assert len(rows) == 20
    assert [row["exit"] for row in rows] == [trade.exit_time for trade in reversed(desk.book.trades[-20:])]


def test_the_auto_status_line_counts_in_plain_words():
    desk = Desk(Simulator(seed=5))
    assert desk.snapshot()["auto"]["status"] == "Off: 0 signals seen"

    desk.set_auto(True)
    while desk.signals_seen == 0:
        desk.step()

    assert desk.snapshot()["auto"]["status"] == "On: 0 closed, 1 signal seen"


def test_an_open_auto_position_says_so_on_the_ticket():
    desk = Desk(Simulator(seed=5), auto=True)
    for _ in range(BARS):
        desk.step()
        if desk.book.position is not None:
            break

    text = desk.snapshot()["pnl"]["text"]

    assert "auto" in text.lower()
    assert "exits at the close of bar" in text
