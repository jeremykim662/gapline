"""Tests for the per-bar analysis and the three entry checks. Hand-set numbers, some from the video."""

import numpy as np
import pandas as pd
import pytest

from quantdesk.terminal.analysis import (
    WINDOW,
    analyse_bar,
    check_big_enough,
    check_same_direction,
    check_smaller_error,
    move_between,
    moves_table,
    entry_side,
)
from quantdesk.terminal.simulator import Simulator
from quantdesk.track_a.model import depth_q, rolling_signals


@pytest.fixture(scope="module")
def tables():
    """Moves and depths from one simulated history, shared by the tests below (they do not change it)."""
    sim = Simulator(seed=7, history_bars=700)
    moves = moves_table(sim.closes("NQ"), sim.closes("ES"), sim.closes("ZN"))
    return moves, sim.depth_history()


# ---- check 1: big enough ----


def test_check_1_passes_on_the_video_numbers():
    check = check_big_enough(-5.00, 4.45)

    assert check.status == "pass"
    assert "5.00" in check.numbers and "4.45" in check.numbers


def test_check_1_fails_when_the_gap_is_inside_the_threshold():
    assert check_big_enough(3.0, 4.45).status == "fail"
    assert check_big_enough(-4.44, 4.45).status == "fail"


def test_check_1_passes_when_the_gap_is_exactly_the_threshold():
    assert check_big_enough(4.45, 4.45).status == "pass"


def test_check_1_never_prints_a_comparison_that_looks_like_a_tie():
    check = check_big_enough(4.526, 4.534)  # both would print as 4.53 with two decimals

    assert check.status == "fail"
    assert "4.526 < 4.534" in check.numbers


# ---- check 2: same direction ----


def test_check_2_passes_on_the_video_numbers():
    q = depth_q(963, 1177)

    check = check_same_direction(-5.00, q)

    assert round(q, 3) == -0.024
    assert check.status == "pass"


def test_check_2_fails_when_gap_and_q_point_opposite_ways():
    assert check_same_direction(5.00, -0.024).status == "fail"
    assert check_same_direction(-5.00, 0.010).status == "fail"


def test_check_2_fails_when_q_is_exactly_zero():
    assert check_same_direction(5.00, 0.0).status == "fail"


def test_check_2_prints_the_signs_it_compared_and_never_a_tiny_q_as_zero():
    same = check_same_direction(5.10, 0.00004)
    opposite = check_same_direction(-5.10, 0.0123)

    assert same.status == "pass"
    assert "0.00004" in same.numbers and "same sign" in same.numbers
    assert opposite.status == "fail"
    assert "opposite signs" in opposite.numbers


def test_check_2_says_no_depth_data_without_a_q():
    check = check_same_direction(-5.00, None)

    assert check.status == "no_data"
    assert check.numbers == "no depth data"


# ---- check 3: smaller error ----


def test_check_3_passes_when_the_error_with_depth_is_smaller():
    assert check_smaller_error(3.1, 5.0).status == "pass"


def test_check_3_fails_when_the_error_with_depth_is_bigger_or_equal():
    assert check_smaller_error(5.2, 5.0).status == "fail"
    assert check_smaller_error(5.0, 5.0).status == "fail"


def test_check_3_never_prints_a_comparison_that_looks_like_a_tie():
    check = check_smaller_error(4.0121, 4.0149)  # both would print as 4.01 with two decimals

    assert check.status == "pass"
    assert "4.012 < 4.015" in check.numbers


def test_check_3_says_no_depth_data_without_errors():
    check = check_smaller_error(None, None)

    assert check.status == "no_data"
    assert check.numbers == "no depth data"


# ---- from checks to a signal ----


def test_a_signal_needs_all_three_checks():
    passing = [check_big_enough(-5, 4.45), check_same_direction(-5, -0.024), check_smaller_error(3, 5)]
    one_failing = [check_big_enough(-5, 4.45), check_same_direction(-5, 0.024), check_smaller_error(3, 5)]

    assert entry_side(passing, -5) == "buy"
    assert entry_side(one_failing, -5) is None


def test_without_depth_only_check_1_decides():
    big = [check_big_enough(-5, 4.45), check_same_direction(-5, None), check_smaller_error(None, None)]
    small = [check_big_enough(-1, 4.45), check_same_direction(-1, None), check_smaller_error(None, None)]

    assert entry_side(big, -5) == "buy"
    assert entry_side(small, -1) is None


def test_a_gap_below_zero_means_buy_and_above_zero_means_sell():
    below = [check_big_enough(-5, 4.45), check_same_direction(-5, None), check_smaller_error(None, None)]
    above = [check_big_enough(5, 4.45), check_same_direction(5, None), check_smaller_error(None, None)]

    assert entry_side(below, -5.0) == "buy"
    assert entry_side(above, 5.0) == "sell"


# ---- moves ----


def test_move_between_two_prices_is_in_basis_points():
    assert round(move_between(100.0, 101.0), 2) == 99.50


def test_moves_table_has_a_row_per_bar_and_an_empty_first_row():
    moves = moves_table([100.0, 101.0, 100.0], [50.0, 50.0, 51.0], [10.0, 10.1, 10.1])

    assert moves.shape == (3, 3)
    assert np.isnan(moves[0]).all()
    assert moves[1, 0] > 0 and moves[2, 0] < 0


# ---- analyse_bar ----


def test_analyse_bar_matches_the_track_a_rolling_signals(tables):
    moves, depths = tables
    frame = pd.DataFrame(moves, columns=["nq", "es", "zn"])
    reference = rolling_signals(frame, window=WINDOW, pct=90)
    t = len(moves) - 1

    analysis = analyse_bar(moves, depths, t)

    assert analysis.gap == pytest.approx(reference["gap"].iloc[t])
    assert analysis.fit.threshold == pytest.approx(reference["threshold"].iloc[t])
    assert analysis.fit.b1 == pytest.approx(reference["b1"].iloc[t])
    assert analysis.checks[0].status == ("pass" if reference["signal"].iloc[t] else "fail")


def test_the_fit_for_a_bar_never_uses_that_bar(tables):
    moves, depths = tables
    t = len(moves) - 1
    changed = moves.copy()
    changed[t] = [500.0, -300.0, 80.0]  # a wild move on bar t itself

    before = analyse_bar(moves, depths, t)
    after = analyse_bar(changed, depths, t)

    assert after.fit.b1 == before.fit.b1
    assert after.fit.threshold == before.fit.threshold
    assert after.gap != before.gap


def test_the_fit_uses_exactly_663_bars_and_predicted_plus_gap_is_the_actual_move(tables):
    moves, depths = tables
    analysis = analyse_bar(moves, depths, len(moves) - 1)

    assert len(analysis.fit.residuals) == 663
    assert analysis.predicted + analysis.gap == pytest.approx(analysis.nq_move)


def test_depth_q_for_the_bar_comes_from_that_bars_depth(tables):
    moves, depths = tables
    t = len(moves) - 1

    analysis = analyse_bar(moves, depths, t)

    assert analysis.q == pytest.approx(depth_q(depths[t, 0], depths[t, 1]))
    assert (analysis.bid_depth, analysis.ask_depth) == (depths[t, 0], depths[t, 1])
    assert analysis.error_without == pytest.approx(abs(analysis.gap))


def test_check_3_judges_the_bar_against_a_line_fitted_on_the_bars_before_it(tables):
    moves, depths = tables
    t = len(moves) - 1
    analysis = analyse_bar(moves, depths, t)
    # The same line worked out separately here: the window's gaps against the window's Qs, bar t left out.
    past_qs = depth_q(depths[t - WINDOW : t, 0], depths[t - WINDOW : t, 1])
    slope, constant = np.polyfit(past_qs, analysis.fit.residuals, 1)
    fitted = constant + slope * analysis.q

    assert analysis.error_with == pytest.approx(abs(analysis.gap - fitted))


def test_changing_bar_t_depth_moves_its_q_but_not_the_line_it_is_judged_against(tables):
    moves, depths = tables
    t = len(moves) - 1
    changed = depths.copy()
    changed[t] = [5000.0, 100.0]  # a wildly lopsided book on bar t itself
    past_qs = depth_q(depths[t - WINDOW : t, 0], depths[t - WINDOW : t, 1])

    analysis = analyse_bar(moves, changed, t)

    slope, constant = np.polyfit(past_qs, analysis.fit.residuals, 1)
    assert analysis.q == pytest.approx(depth_q(5000.0, 100.0))
    assert analysis.error_with == pytest.approx(abs(analysis.gap - (constant + slope * analysis.q)))


def test_without_depth_the_bar_has_no_q_and_checks_2_and_3_say_so(tables):
    moves, _ = tables

    analysis = analyse_bar(moves, None, len(moves) - 1)

    assert analysis.q is None and analysis.error_with is None and analysis.error_without is None
    assert [check.status for check in analysis.checks[1:]] == ["no_data", "no_data"]
    assert analysis.signal == (analysis.checks[0].status == "pass")
