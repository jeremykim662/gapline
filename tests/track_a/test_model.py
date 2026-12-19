"""Tests for the Track A math. No network, no real prices: every number here is made up or from the video."""

import numpy as np
import pandas as pd
import pytest

from quantdesk.track_a.model import (
    FitResult,
    depth_check,
    depth_q,
    fit_window,
    gap,
    hedge_contracts,
    hedge_ratio,
    log_move_bp,
    rolling_signals,
)


def make_moves(rows=60, seed=0):
    """Made-up moves where nq mostly follows es and zn, plus some noise."""
    rng = np.random.default_rng(seed)
    es = rng.normal(0, 100, rows)
    zn = rng.normal(0, 30, rows)
    nq = 1 + 1.3 * es - 0.085 * zn + rng.normal(0, 20, rows)
    return pd.DataFrame({"nq": nq, "es": es, "zn": zn})


# ---- log_move_bp ----


def test_a_price_doubling_is_a_move_of_6931_basis_points():
    moves = log_move_bp(pd.Series([100.0, 200.0]))

    assert np.isnan(moves.iloc[0])
    assert round(moves.iloc[1], 2) == 6931.47


def test_log_move_keeps_the_dates_of_the_prices():
    prices = pd.Series([100.0, 101.0, 100.0], index=pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06"]))

    moves = log_move_bp(prices)

    assert list(moves.index) == list(prices.index)
    assert moves.iloc[1] > 0
    assert moves.iloc[2] < 0


# ---- fit_window ----


def test_fit_window_recovers_the_numbers_the_data_was_built_with():
    rng = np.random.default_rng(1)
    es = rng.normal(0, 100, 50)
    zn = rng.normal(0, 30, 50)
    nq = 1 + 1.3 * es - 0.085 * zn

    fit = fit_window(nq, es, zn)

    assert isinstance(fit, FitResult)
    assert fit.a == pytest.approx(1.0)
    assert fit.b1 == pytest.approx(1.3)
    assert fit.b2 == pytest.approx(-0.085)
    assert fit.threshold == pytest.approx(0.0, abs=1e-9)
    assert len(fit.residuals) == 50


def test_threshold_is_the_90th_percentile_of_the_absolute_residuals():
    # es and zn are flat at zero, so the fit is just the average of nq (which is 0)
    # and each residual equals the nq value itself: -10, -9, ... 9, 10.
    nq = np.arange(-10.0, 11.0)
    flat = np.zeros(21)

    fit = fit_window(nq, flat, flat)

    assert fit.a == pytest.approx(0.0)
    assert fit.residuals == pytest.approx(nq)
    assert fit.threshold == pytest.approx(np.percentile(np.abs(nq), 90))
    assert fit.threshold == pytest.approx(9.0)


def test_threshold_follows_the_percentile_asked_for():
    nq = np.arange(-10.0, 11.0)
    flat = np.zeros(21)

    fit = fit_window(nq, flat, flat, pct=50)

    assert fit.threshold == pytest.approx(5.0)


def test_fit_window_accepts_pandas_series():
    moves = make_moves(40)

    from_series = fit_window(moves["nq"], moves["es"], moves["zn"])
    from_arrays = fit_window(moves["nq"].to_numpy(), moves["es"].to_numpy(), moves["zn"].to_numpy())

    assert from_series.b1 == pytest.approx(from_arrays.b1)


# ---- gap ----


def test_gap_is_actual_minus_predicted():
    fit = FitResult(a=1.0, b1=1.3, b2=-0.085, residuals=np.array([]), threshold=4.0)

    # predicted = 1 + 1.3*10 - 0.085*20 = 12.3
    assert gap(fit, nq_move=7.3, es_move=10.0, zn_move=20.0) == pytest.approx(-5.0)
    assert gap(fit, nq_move=14.3, es_move=10.0, zn_move=20.0) == pytest.approx(2.0)


# ---- rolling_signals ----


def test_rolling_signals_has_the_expected_columns_and_index():
    moves = make_moves(30)
    moves.index = pd.date_range("2020-01-01", periods=30, freq="B")

    out = rolling_signals(moves, window=10)

    assert list(out.columns) == ["a", "b1", "b2", "gap", "threshold", "signal"]
    assert list(out.index) == list(moves.index)
    assert out["signal"].dtype == bool


def test_first_window_rows_are_empty_and_never_signal():
    out = rolling_signals(make_moves(30), window=10)

    number_columns = ["a", "b1", "b2", "gap", "threshold"]
    assert out[number_columns].iloc[:10].isna().all().all()
    assert not out["signal"].iloc[:10].any()
    assert out[number_columns].iloc[10:].notna().all().all()


def test_row_t_matches_a_fit_done_by_hand_on_the_rows_before_it():
    moves = make_moves(30)
    t = 17

    out = rolling_signals(moves, window=10)

    past = moves.iloc[t - 10 : t]
    fit = fit_window(past["nq"], past["es"], past["zn"])
    today = moves.iloc[t]
    expected_gap = gap(fit, today["nq"], today["es"], today["zn"])
    assert out["a"].iloc[t] == pytest.approx(fit.a)
    assert out["b1"].iloc[t] == pytest.approx(fit.b1)
    assert out["b2"].iloc[t] == pytest.approx(fit.b2)
    assert out["threshold"].iloc[t] == pytest.approx(fit.threshold)
    assert out["gap"].iloc[t] == pytest.approx(expected_gap)


def test_signal_is_true_exactly_when_the_gap_is_at_least_the_threshold():
    out = rolling_signals(make_moves(200), window=20).iloc[20:]

    expected = out["gap"].abs() >= out["threshold"]

    assert (out["signal"] == expected).all()
    assert out["signal"].any()
    assert not out["signal"].all()


def test_no_look_ahead_changing_later_rows_leaves_earlier_output_identical():
    moves = make_moves(60)
    window = 10

    for t in [window, 25, 40, 58]:
        changed = moves.copy()
        rows_after = len(moves) - (t + 1)
        changed.iloc[t + 1 :] = np.random.default_rng(99).normal(0, 500, (rows_after, 3))

        before = rolling_signals(moves, window=window).iloc[: t + 1]
        after = rolling_signals(changed, window=window).iloc[: t + 1]

        pd.testing.assert_frame_equal(before, after, check_exact=True)


def test_no_look_ahead_row_t_own_move_does_not_change_its_own_fit():
    moves = make_moves(60)
    window = 10
    t = 30
    changed = moves.copy()
    changed.iloc[t] = [9999.0, -9999.0, 5555.0]

    before = rolling_signals(moves, window=window)
    after = rolling_signals(changed, window=window)

    fit_columns = ["a", "b1", "b2", "threshold"]
    pd.testing.assert_series_equal(before[fit_columns].iloc[t], after[fit_columns].iloc[t], check_exact=True)
    # The gap is the one thing that should change: it measures row t against that fit.
    assert before["gap"].iloc[t] != after["gap"].iloc[t]
    # Everything before row t is untouched too.
    pd.testing.assert_frame_equal(before.iloc[:t], after.iloc[:t], check_exact=True)


def test_a_missing_value_in_the_window_blanks_the_rows_that_would_use_it():
    moves = make_moves(40)
    window = 10
    moves.loc[15, "es"] = np.nan

    out = rolling_signals(moves, window=window)

    number_columns = ["a", "b1", "b2", "gap", "threshold"]
    # Rows 16 to 25 look back over row 15, so they have nothing to say.
    assert out[number_columns].iloc[16:26].isna().all().all()
    assert not out["signal"].iloc[16:26].any()
    # Row 26's window is rows 16 to 25, which is clean again.
    assert out[number_columns].iloc[26].notna().all()
    # Row 15 itself has a clean window, so it gets a fit, but no gap and no signal.
    assert out[["a", "b1", "b2", "threshold"]].iloc[15].notna().all()
    assert np.isnan(out["gap"].iloc[15])
    assert not out["signal"].iloc[15]


def test_moves_straight_from_log_move_bp_start_one_row_later():
    # log_move_bp leaves the first row empty, so the first full window ends one row later.
    rng = np.random.default_rng(3)
    prices = pd.DataFrame(
        {
            "nq": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 30))),
            "es": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 30))),
            "zn": 100 * np.exp(np.cumsum(rng.normal(0, 0.003, 30))),
        }
    )
    moves = prices.apply(log_move_bp)

    out = rolling_signals(moves, window=10)

    assert out["gap"].iloc[:11].isna().all()
    assert out["gap"].iloc[11:].notna().all()


def test_data_shorter_than_the_window_gives_no_signals():
    out = rolling_signals(make_moves(5), window=10)

    assert len(out) == 5
    assert out["gap"].isna().all()
    assert not out["signal"].any()


# ---- hedge ----


def test_hedge_ratio_matches_the_video():
    assert round(hedge_ratio(1.306, 25030.65, 20, 6906.88, 50), 2) == 1.89


def test_hedge_contracts_for_ten_micro_nq():
    # 1.3 * (25000 * $2) / (6800 * $5) = 1.91 MES per MNQ, so about 19 MES for 10 MNQ.
    assert hedge_contracts(1.3, 25000, 6800) == 19
    assert isinstance(hedge_contracts(1.3, 25000, 6800), int)


def test_hedge_contracts_scales_with_the_number_of_mnq():
    assert hedge_contracts(1.3, 25000, 6800, base_mnq=1) == 2
    assert hedge_contracts(1.3, 25000, 6800, base_mnq=20) == 38


def test_hedge_contracts_is_never_less_than_one():
    assert hedge_contracts(0.01, 25000, 6800) == 1
    assert hedge_contracts(-0.5, 25000, 6800, base_mnq=1) == 1


# ---- depth ----


def test_depth_q_matches_the_video():
    assert round(depth_q(963, 1177), 3) == -0.024


def test_depth_check_when_depth_explains_the_gap_perfectly():
    qs = np.array([0.01, -0.02, 0.03, -0.01, 0.02])
    gaps = 2.0 + 100.0 * qs

    error_with, error_without = depth_check(gaps, qs)

    assert error_with == pytest.approx(0.0, abs=1e-9)
    assert error_without == pytest.approx(abs(gaps[-1]))
    assert error_with < error_without


def test_depth_check_against_a_fit_done_by_hand():
    qs = np.array([0.0, 1.0, 2.0, 3.0])
    gaps = np.array([1.0, 3.0, 2.0, 6.0])
    # The line is drawn through the first three points only: gap = 1.5 + 0.5 * q.
    # At the last bar's q of 3 it says 3.0, and the last gap is 6.0.

    error_with, error_without = depth_check(gaps, qs)

    assert error_with == pytest.approx(3.0)
    assert error_without == pytest.approx(6.0)


def test_depth_check_line_does_not_change_when_the_last_bar_changes():
    rng = np.random.default_rng(5)
    past_qs = rng.normal(0, 0.02, 40)
    past_gaps = 1.0 + 80.0 * past_qs + rng.normal(0, 2, 40)
    slope, constant = np.polyfit(past_qs, past_gaps, 1)  # the line through the earlier bars only

    for last_gap, last_q in [(0.5, 0.01), (-40.0, 0.01), (25.0, -0.2), (0.0, 0.0)]:
        error_with, error_without = depth_check(np.append(past_gaps, last_gap), np.append(past_qs, last_q))

        # Whatever the last bar is, it is measured against that same line.
        assert error_with == pytest.approx(abs(last_gap - (constant + slope * last_q)))
        assert error_without == pytest.approx(abs(last_gap))


def test_depth_check_with_random_depth_passes_about_half_the_time():
    # Q here has nothing to do with the gaps, so "depth helps" should be a coin flip,
    # even on a bar with an unusually big gap. (A line that included the last bar
    # would lean toward it and pass about two times in three.)
    rng = np.random.default_rng(0)
    trials = 600
    passes = 0
    for _ in range(trials):
        gaps = rng.normal(0, 3, 60)
        qs = rng.normal(0, 0.02, 60)
        gaps[-1] = 9.0 * rng.choice([-1, 1])
        error_with, error_without = depth_check(gaps, qs)
        passes += error_with < error_without

    assert 0.40 < passes / trials < 0.60


def test_depth_check_needs_two_bars_for_the_line_and_one_to_judge():
    error_with, error_without = depth_check(np.array([1.0, 3.0]), np.array([0.0, 1.0]))

    assert np.isnan(error_with)
    assert np.isnan(error_without)


def test_depth_check_uses_the_last_element():
    qs = np.array([0.0, 1.0, 2.0, 3.0])
    gaps = np.array([1.0, 3.0, 2.0, -6.0])

    _, error_without = depth_check(gaps, qs)

    assert error_without == pytest.approx(6.0)


def test_depth_check_with_missing_depth_gives_no_answer():
    qs = np.array([0.0, np.nan, 2.0, 3.0])
    gaps = np.array([1.0, 3.0, 2.0, 6.0])

    error_with, error_without = depth_check(gaps, qs)

    assert np.isnan(error_with)
    assert np.isnan(error_without)
