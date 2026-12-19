"""Tests for the desk: time, paper orders and the state the screen draws. Nothing here waits or reads a clock."""

import json
import math
import re
from fractions import Fraction

import pytest

from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import BANNER, Desk, OrderError


@pytest.fixture
def desk():
    """A fresh desk on a seeded simulator with depth data."""
    return Desk(Simulator(seed=7))


@pytest.fixture
def desk_without_depth():
    """A fresh desk on a simulator with the order book switched off."""
    return Desk(Simulator(seed=7, with_depth=False))


def bar_count(desk):
    """How many bars have finished so far."""
    return len(desk.sim.closed_bars("NQ"))


# ---- the numbers on the screen ----


def test_the_fit_has_sane_numbers(desk):
    state = desk.snapshot()

    assert 1.2 < state["fit"]["b1"] < 1.4
    assert 2.0 < state["fit"]["threshold"] < 8.0
    assert 1.7 < state["hedge"]["raw"] < 2.1
    assert state["hedge"]["rounded"] == 2
    assert state["params"] == {"window": 663, "percentile": 90, "bar_minutes": 5}


def test_the_snapshot_is_plain_json(desk):
    text = json.dumps(desk.snapshot())

    assert BANNER in json.loads(text)["banner"]


def test_the_decision_numbers_describe_the_latest_finished_bar(desk):
    latest = desk.history[-1]
    state = desk.snapshot()

    assert latest.index == bar_count(desk) - 1
    assert state["bar"]["gap"] == round(latest.gap, 2)
    assert state["histogram"]["gap"] == round(latest.gap, 2)
    assert state["scatter"]["latest"] == [round(latest.predicted, 2), round(latest.nq_move, 2)]
    assert state["scatter"]["expected"] == [round(latest.predicted, 2), round(latest.predicted, 2)]
    assert len(state["scatter"]["points"]) == 663
    assert sum(state["histogram"]["counts"]) == 663


def test_the_three_checks_are_listed_with_their_numbers(desk):
    checks = desk.snapshot()["checks"]

    assert [check["key"] for check in checks] == ["big_enough", "same_direction", "smaller_error"]
    for check in checks:
        assert check["status"] in ("pass", "fail")
        assert any(character.isdigit() for character in check["numbers"])


def test_signal_markers_on_the_chart_match_the_bars_that_fired(desk):
    state = desk.snapshot()
    fired = {analysis.index for analysis in desk.history if analysis.signal}
    shown = desk.sim.closed_bars("NQ")[-60:]

    candles = state["charts"]["NQ"]["candles"]

    assert len(candles) == 61  # 60 finished bars and the forming one
    for bar, drawn in zip(shown, candles):
        assert (drawn["marker"] is not None) == (bar.index in fired)
    assert candles[-1]["marker"] is None
    assert len(fired) > 0  # this seed does fire signals, so the markers are really exercised


def test_the_math_readout_puts_live_numbers_into_each_formula(desk):
    state = desk.snapshot()
    titles = [block["title"] for block in state["math"]]

    assert titles == ["Move", "Fitted rule", "Predicted NQ move", "Gap", "Threshold", "Depth Q",
                      "Entry checks", "Hedge", "P&L"]
    everything = " ".join(line for block in state["math"] for line in block["lines"])
    fit = desk.history[-1].fit
    assert f"b1 = {fit.b1:.6f}" in everything
    assert f"{fit.threshold:.2f} bp" in everything


# ---- time ----


def test_step_closes_one_bar_and_refreshes_the_analysis(desk):
    before = bar_count(desk)

    desk.step()

    assert bar_count(desk) == before + 1
    assert desk.history[-1].index == before
    assert len(desk.history) <= 90


def test_advance_closes_a_bar_every_seconds_per_bar(desk):
    before = bar_count(desk)
    desk.advance(100.0)  # the first call starts the clock
    desk.advance(104.0)
    assert bar_count(desk) == before
    assert desk.snapshot()["clock"]["fraction"] == 0.4

    desk.advance(111.0)

    assert bar_count(desk) == before + 1
    assert desk.snapshot()["clock"]["fraction"] == 0.1


def test_the_countdown_runs_from_five_minutes_to_zero_and_starts_again(desk):
    desk.advance(0.0)
    assert desk.snapshot()["clock"]["countdown"] == "5:00"

    desk.advance(7.5)
    clock = desk.snapshot()["clock"]
    assert clock["countdown"] == "1:15"
    assert clock["sim_seconds_left"] == 75
    assert clock["real_seconds_left"] == 2.5

    desk.advance(9.999)
    clock = desk.snapshot()["clock"]
    assert clock["countdown"] == "0:00"
    assert clock["sim_seconds_left"] == 0

    desk.advance(10.0)  # the bar closes and the next one starts counting down
    assert desk.snapshot()["clock"]["countdown"] == "5:00"


def test_the_forming_bar_moves_between_polls(desk):
    desk.advance(0.0)
    prices = set()
    for second in range(10):
        desk.advance(float(second))
        prices.add(desk.snapshot()["charts"]["NQ"]["last"])

    assert len(prices) > 3


def test_a_long_pause_closes_only_a_few_bars(desk):
    before = bar_count(desk)
    desk.advance(0.0)

    desk.advance(10_000.0)

    assert bar_count(desk) == before + 3


def test_changing_speed_keeps_the_forming_bars_place(desk):
    before = bar_count(desk)
    desk.advance(0.0)
    desk.advance(5.0)  # half-way through a 10-second bar

    desk.set_speed(2.0, now=5.0)
    desk.advance(5.5)
    assert bar_count(desk) == before
    assert desk.snapshot()["clock"]["fraction"] == 0.75

    desk.advance(6.1)
    assert bar_count(desk) == before + 1


@pytest.mark.parametrize("bad_speed", [0.0, -5.0, 10_000.0, float("nan"), float("inf"), "fast", None])
def test_a_speed_that_cannot_work_is_refused_with_a_clear_message(desk, bad_speed):
    with pytest.raises(ValueError, match="Seconds per bar must be"):
        desk.set_speed(bad_speed)
    assert desk.seconds_per_bar == 10.0


@pytest.mark.parametrize("bad_speed", [0.0, -5.0, float("nan"), float("inf")])
def test_a_desk_cannot_be_started_with_a_speed_that_cannot_work(bad_speed):
    with pytest.raises(ValueError, match="Seconds per bar must be"):
        Desk(Simulator(seed=7), seconds_per_bar=bad_speed)


# ---- paper orders ----


def test_buy_is_held_for_one_full_bar_then_exits_itself_with_the_formula_pnl(desk):
    desk.order("buy", size="full")
    nq_entry = desk.sim.price("NQ")
    es_entry = desk.sim.price("ES")
    es_contracts = desk.snapshot()["hedge"]["rounded"]
    legs = desk.book.position.legs
    assert [(leg.symbol, leg.contracts) for leg in legs] == [("NQ", 1), ("ES", -es_contracts)]

    desk.step()  # the bar the order was placed in closes: still open
    assert desk.book.position is not None
    desk.step()  # one full bar later: out

    nq_exit = desk.sim.closed_bars("NQ")[-1].close
    es_exit = desk.sim.closed_bars("ES")[-1].close
    expected = 1 * (nq_exit - nq_entry) * 20 + (-es_contracts) * (es_exit - es_entry) * 50
    state = desk.snapshot()
    assert desk.book.position is None
    assert state["pnl"]["status"] == "closed"
    assert state["pnl"]["gross"] == pytest.approx(expected)
    assert state["pnl"]["cost"] == 66.0  # 2 sides x (1 NQ x $6 + 2 ES x $13.50)
    assert state["pnl"]["net"] == pytest.approx(expected - 66.0)
    assert state["pnl"]["net_double_cost"] == pytest.approx(expected - 132.0)
    assert state["session"]["trades"] == 1
    assert len(state["trades"]) == 1
    assert state["trades"][0]["reason"] == "one full bar"
    assert state["trades"][0]["net"] == state["pnl"]["net"]


def test_an_order_late_in_a_bar_is_still_held_for_a_whole_bar(desk):
    desk.advance(0.0)
    desk.advance(9.9)  # 99% of the way through a 10-second bar
    desk.order("sell")
    order_bar = desk.sim.forming_bar("NQ").index
    assert "exits at the close of bar" in desk.snapshot()["pnl"]["text"]

    desk.advance(10.1)  # that bar has closed
    assert desk.sim.closed_bars("NQ")[-1].index == order_bar
    assert desk.book.position is not None
    assert desk.snapshot()["pnl"]["status"] == "open"

    desk.advance(20.1)  # the next bar has closed too

    assert desk.book.position is None
    trade = desk.book.trades[-1]
    assert trade.exit_reason == "one full bar"
    assert trade.legs[0].exit_price == desk.sim.closed_bars("NQ")[order_bar + 1].close
    assert trade.legs[1].exit_price == desk.sim.closed_bars("ES")[order_bar + 1].close


def test_an_unknown_size_is_refused(desk):
    with pytest.raises(OrderError):
        desk.order("buy", size="huge")
    assert desk.book.position is None


def test_sell_is_the_mirror_image_of_buy(desk):
    desk.order("sell")

    legs = desk.book.position.legs

    assert legs[0].contracts == -1
    assert legs[1].contracts == desk.snapshot()["hedge"]["rounded"]


def test_an_open_position_is_marked_to_the_moving_price(desk):
    desk.advance(0.0)
    desk.order("buy", size="full")
    desk.advance(9.0)

    state = desk.snapshot()

    nq_leg, es_leg = state["pnl"]["legs"]
    assert state["pnl"]["status"] == "open"
    assert nq_leg["last"] == desk.sim.price("NQ")
    assert nq_leg["pnl"] == pytest.approx((nq_leg["last"] - nq_leg["entry"]) * 20)
    assert es_leg["pnl"] == pytest.approx(es_leg["contracts"] * (es_leg["last"] - es_leg["entry"]) * 50)
    assert state["pnl"]["gross"] == pytest.approx(nq_leg["pnl"] + es_leg["pnl"])


def test_flatten_closes_the_position_right_away(desk):
    desk.advance(0.0)
    desk.order("sell")
    desk.advance(5.0)

    desk.order("flatten")

    assert desk.book.position is None
    assert desk.book.trades[-1].exit_reason == "flatten"


def test_flatten_when_flat_is_harmless(desk):
    assert desk.order("flatten") == "Already flat"
    assert desk.book.trades == []


def test_a_held_position_stays_open_past_the_bar_close(desk):
    desk.order("buy", auto_exit=False)

    desk.step()
    desk.step()

    assert desk.book.position is not None
    desk.order("flatten")
    assert desk.book.position is None


def test_micro_orders_trade_ten_mnq_against_the_rounded_mes(desk):
    desk.order("buy", size="micro")

    legs = desk.book.position.legs

    assert (legs[0].symbol, legs[0].contracts) == ("MNQ", 10)
    assert (legs[1].symbol, legs[1].contracts) == ("MES", -desk.snapshot()["hedge"]["micro_rounded"])


def test_orders_the_desk_does_not_know_are_refused(desk):
    with pytest.raises(OrderError):
        desk.order("hold")
    desk.order("buy")
    with pytest.raises(OrderError):
        desk.order("buy")


# ---- no depth data ----


def test_without_depth_the_screen_says_so_everywhere(desk_without_depth):
    state = desk_without_depth.snapshot()

    assert state["depth_available"] is False
    assert "check 1 alone" in state["notice"]
    assert state["ladders"] == {"NQ": None, "ES": None, "ZN": None}
    assert state["strips"]["q"] is None
    assert state["strips"]["error_with"] is None and state["strips"]["error_without"] is None
    assert [check["status"] for check in state["checks"]] [1:] == ["no_data", "no_data"]
    assert [check["numbers"] for check in state["checks"]][1:] == ["no depth data", "no depth data"]
    assert "check 1 alone" in state["signal"]["basis"]
    assert "no depth data" in " ".join(line for block in state["math"] for line in block["lines"])
    assert BANNER == state["banner"]


def test_without_depth_only_check_1_decides_the_signal(desk_without_depth):
    for _ in range(40):
        desk_without_depth.step()

    for analysis in desk_without_depth.history:
        big_enough = abs(analysis.gap) >= analysis.fit.threshold
        assert analysis.signal == big_enough
    assert any(analysis.signal for analysis in desk_without_depth.history)
    assert not all(analysis.signal for analysis in desk_without_depth.history)


def test_with_depth_the_notice_is_empty_and_the_ladders_are_filled(desk):
    state = desk.snapshot()

    assert state["depth_available"] is True
    assert state["notice"] == ""
    assert len(state["ladders"]["NQ"]["bids"]) == 5
    assert len(state["strips"]["q"]) == len(state["strips"]["gap"])


def test_too_little_history_is_refused():
    with pytest.raises(ValueError):
        Desk(Simulator(seed=1, history_bars=100))


# ---- the depth numbers behind Q, and the notes ----


def test_the_depth_that_went_into_q_is_shown_and_labelled_as_the_closed_bars(desk):
    desk.advance(0.0)
    desk.advance(6.0)  # part-way through the forming bar, so the live ladder has moved on
    latest = desk.history[-1]

    state = desk.snapshot()
    inputs = state["q_inputs"]

    assert inputs["bid_depth"] == latest.bid_depth
    assert inputs["ask_depth"] == latest.ask_depth
    assert inputs["q"] == round(latest.q, 4)
    assert inputs["bar_label"] == state["signal"]["bar_label"]
    assert f"bar {inputs['bar_label']} close" in inputs["text"]
    assert f"{latest.bid_depth:,.0f}" in inputs["text"] and f"{latest.ask_depth:,.0f}" in inputs["text"]


def test_without_depth_there_are_no_q_inputs(desk_without_depth):
    assert desk_without_depth.snapshot()["q_inputs"] is None


def test_the_screen_warns_that_simulated_depth_is_invented(desk, desk_without_depth):
    note = desk.snapshot()["depth_note"]

    assert "invented" in note and "real markets" in note
    assert desk_without_depth.snapshot()["depth_note"] == ""


def test_the_micro_choice_says_it_is_the_same_exposure_not_a_smaller_trade(desk):
    ticket = desk.snapshot()["ticket"]

    assert "Not smaller" in ticket["micro"]["note"]
    assert "10 MNQ" in ticket["micro"]["note"] and "$20 a point" in ticket["micro"]["note"]
    assert "higher costs" in ticket["micro"]["note"]
    assert ticket["full"]["note"] != ticket["micro"]["note"]


# ---- the printed arithmetic adds up ----

MINUS = "\u2212"


def as_fraction(text: str) -> Fraction:
    """A printed number such as '−$1,234.50' as an exact fraction."""
    return Fraction(text.replace(MINUS, "-").replace(",", "").replace("$", ""))


def decimals_shown(text: str) -> int:
    """How many digits a printed number has after its decimal point."""
    return len(text.split(".")[1]) if "." in text else 0


def assert_line_adds_up(line: str) -> None:
    """Work out the left side of a printed 'sum = answer' line from the numbers as printed.

    The answer must match to the last digit shown (half a unit of that digit is the leeway).
    """
    body = line.split(": ", 1)[1] if re.match(r"^[A-Z]+: ", line) else line
    left, right = body.rsplit(" = ", 1)
    answer_text = right.split(" ")[0]
    answer = as_fraction(answer_text)

    sum_text = left.replace("total ", "").replace("costs ", "")
    sum_text = sum_text.replace(MINUS, "-").replace("\u00d7", "*").replace("\u00f7", "/")
    sum_text = sum_text.replace(",", "").replace("$", "")
    sum_text = re.sub(r"\d+(?:\.\d+)?", lambda found: f'F("{found.group(0)}")', sum_text)
    names = {"F": Fraction, "ln": lambda value: Fraction(math.log(value))}
    worked_out = eval(sum_text, {"__builtins__": {}}, names)  # only ever our own printed lines

    leeway = Fraction(1, 2 * 10 ** decimals_shown(answer_text)) + Fraction(1, 10**9)
    assert abs(worked_out - answer) <= leeway, f"does not add up: {line}"


def assert_check_text_agrees(check: dict) -> None:
    """The numbers printed for a check must show the same result as its pass or fail."""
    numbers = [as_fraction(found) for found in re.findall(MINUS + r"?\d[\d,]*(?:\.\d+)?", check["numbers"])]
    passed = check["status"] == "pass"
    if check["key"] == "big_enough":
        gap, size, threshold = numbers[:3]
        assert abs(gap) == size
        assert (size >= threshold) == passed
        assert ("\u2265" in check["numbers"]) == passed
    elif check["key"] == "same_direction":
        gap, q = numbers[:2]
        assert gap != 0 and q != 0  # neither may be printed as a bare zero
        assert ((gap > 0) == (q > 0)) == passed
        assert ("same sign" in check["numbers"]) == passed
    else:
        error_with, error_without = numbers[:2]
        assert (error_with < error_without) == passed


def lines_of(state: dict, title: str) -> list[str]:
    """The printed lines of one block of the math readout."""
    return next(block["lines"] for block in state["math"] if block["title"] == title)


def test_every_printed_line_of_arithmetic_adds_up_over_a_few_hundred_bars():
    desk = Desk(Simulator(seed=21), start_balance=1_000_000.0)  # enough that the large sizes never empty it
    sides = ["buy", "sell"]
    sizes = ["micro", "full", "smallest"]
    for bar in range(300):
        desk.step()
        if bar % 7 == 0 and desk.book.position is None:
            desk.order(sides[bar % 2], size=sizes[bar % 3])
        state = desk.snapshot()

        for title in ("Move", "Predicted NQ move", "Gap", "Depth Q"):
            for line in lines_of(state, title):
                assert_line_adds_up(line)
        assert_line_adds_up(state["hedge"]["numbers"])
        if state["pnl"]["status"] != "none":
            for line in lines_of(state, "P&L"):
                assert_line_adds_up(line)
        for check in state["checks"]:
            assert_check_text_agrees(check)

        # The gap the math band ends on is the gap the rest of the screen shows.
        printed_gap = as_fraction(lines_of(state, "Gap")[0].rsplit(" = ", 1)[1].split(" ")[0])
        assert abs(float(printed_gap) - state["bar"]["gap"]) <= 0.011


def test_the_hedge_lines_follow_from_the_printed_ratio(desk):
    hedge = desk.snapshot()["hedge"]
    ratio = as_fraction(hedge["numbers"].rsplit(" = ", 1)[1].split(" ")[0])

    whole, from_text = re.search(r"against (\d+) ES \(rounded from ([\d.]+)\)", hedge["result"]).groups()
    micro_whole, micro_from = re.search(r"against (\d+) MES \(rounded from ([\d.]+)\)", hedge["micro_result"]).groups()

    assert as_fraction(from_text) == ratio
    assert int(whole) == round(ratio)
    assert as_fraction(micro_from) == 10 * ratio
    assert int(micro_whole) == round(10 * ratio)
