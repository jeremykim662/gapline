"""Tests for Gapline's made-up market. No network, no waiting: time moves only when step() is called."""

import numpy as np
import pandas as pd

from quantdesk.terminal.simulator import LADDER_LEVELS, SYMBOLS, TICK_SIZE, Simulator, bar_label
from quantdesk.track_a.model import depth_q, fit_window, log_move_bp


def all_bars(sim):
    """Every finished bar of every symbol as plain tuples, so two simulators can be compared."""
    rows = []
    for symbol in SYMBOLS:
        for bar in sim.closed_bars(symbol):
            rows.append((symbol, bar.index, bar.open, bar.high, bar.low, bar.close))
    return rows


def history_moves(sim):
    """The NQ, ES and ZN moves of the finished bars, with the empty first row dropped."""
    columns = [log_move_bp(pd.Series(sim.closes(symbol))).to_numpy()[1:] for symbol in SYMBOLS]
    return columns


def test_the_same_seed_gives_the_same_bars():
    first = Simulator(seed=11, history_bars=120)
    second = Simulator(seed=11, history_bars=120)
    first.step()
    second.step()

    assert all_bars(first) == all_bars(second)
    assert first.depth_history().tolist() == second.depth_history().tolist()


def test_a_different_seed_gives_different_bars():
    assert all_bars(Simulator(seed=11, history_bars=50)) != all_bars(Simulator(seed=12, history_bars=50))


def test_it_starts_with_enough_history_to_fill_the_663_bar_window():
    sim = Simulator()

    assert len(sim.closed_bars("NQ")) >= 700
    assert len(sim.closed_bars("ES")) == len(sim.closed_bars("NQ")) == len(sim.closed_bars("ZN"))


def test_fitted_b1_on_the_history_is_near_the_1_3_it_was_built_with():
    sim = Simulator(seed=7)
    nq, es, zn = history_moves(sim)

    fit = fit_window(nq, es, zn)

    assert 1.2 < fit.b1 < 1.4
    assert fit.b2 < 0
    assert 2.0 < fit.threshold < 8.0  # a few basis points, like the video's 4.45


def test_every_bar_is_a_valid_candle_on_the_tick_grid():
    sim = Simulator(seed=3, history_bars=200)

    for symbol in SYMBOLS:
        previous_close = None
        for bar in sim.closed_bars(symbol):
            assert bar.low <= min(bar.open, bar.close)
            assert bar.high >= max(bar.open, bar.close)
            assert (bar.close / TICK_SIZE[symbol]) == round(bar.close / TICK_SIZE[symbol])
            if previous_close is not None:
                assert bar.open == previous_close
            previous_close = bar.close


def test_step_adds_exactly_one_bar():
    sim = Simulator(seed=3, history_bars=50)
    forming_index = sim.forming_bar("NQ").index

    sim.step()

    assert len(sim.closed_bars("NQ")) == 51
    assert sim.closed_bars("NQ")[-1].index == forming_index
    assert sim.forming_bar("NQ").index == forming_index + 1


def test_the_forming_bar_moves_with_progress_and_ends_where_the_closed_bar_does():
    sim = Simulator(seed=5, history_bars=50)
    prices_seen = set()
    for fraction in np.linspace(0, 1, 30):
        sim.set_progress(fraction)
        prices_seen.add(sim.price("NQ"))
    last_forming = sim.forming_bar("NQ")

    sim.step()

    assert len(prices_seen) > 5  # the price really does move inside the bar
    assert sim.closed_bars("NQ")[-1] == last_forming


def test_looking_at_the_forming_bar_does_not_change_the_bars_that_come_next():
    watched = Simulator(seed=9, history_bars=50)
    unwatched = Simulator(seed=9, history_bars=50)
    for fraction in (0.1, 0.5, 0.9):
        watched.set_progress(fraction)
        watched.ladder("NQ")
        watched.forming_bar("ES")
    watched.step()
    unwatched.step()

    assert all_bars(watched) == all_bars(unwatched)


def test_depth_is_near_a_thousand_contracts_a_side():
    sim = Simulator(seed=7)
    depths = sim.depth_history()

    assert depths.shape == (len(sim.closed_bars("NQ")), 2)
    assert 700 < np.median(depths[:, 0]) < 1400
    assert 700 < np.median(depths[:, 1]) < 1400


def test_the_ladder_has_bids_below_asks_and_adds_up_to_the_depth():
    sim = Simulator(seed=7, history_bars=50)
    ladder = sim.ladder("NQ")

    assert len(ladder["bids"]) == LADDER_LEVELS and len(ladder["asks"]) == LADDER_LEVELS
    assert ladder["bids"][0][0] < ladder["asks"][0][0]
    assert ladder["bids"][0][0] > ladder["bids"][-1][0]
    assert ladder["asks"][0][0] < ladder["asks"][-1][0]
    bid_total = sum(size for _, size in ladder["bids"])
    ask_total = sum(size for _, size in ladder["asks"])
    assert sim.depth_now() == (bid_total, ask_total)


def test_with_depth_switched_off_there_is_no_order_book_but_the_same_prices():
    with_depth = Simulator(seed=4, history_bars=80)
    without = Simulator(seed=4, history_bars=80, with_depth=False)

    assert without.ladder("NQ") is None
    assert without.depth_now() is None
    assert without.depth_history() is None
    assert all_bars(without) == all_bars(with_depth)


def test_bar_labels_are_five_minutes_apart_and_wrap_at_midnight():
    assert bar_label(0) == "00:00"
    assert bar_label(1) == "00:05"
    assert bar_label(13) == "01:05"
    assert bar_label(288) == "00:00"


def test_depth_only_leans_a_little_so_q_is_usually_below_zero_but_not_always():
    sim = Simulator(seed=7, history_bars=3000)
    depths = sim.depth_history()

    qs = depth_q(depths[:, 0], depths[:, 1])
    share_above_zero = float((qs > 0).mean())

    assert 0.03 < share_above_zero < 0.30  # sells need Q above zero, so it must happen, but not often
