"""What Gapline works out for one finished bar: the fit, the gap, Depth Q and the three entry checks.

The arithmetic itself lives in quantdesk.track_a.model. This file only decides
which bars go into it and turns the answers into pass/fail checks.

No look-ahead: the rule for bar t is fitted on the 663 bars before t. Bar t's
own move is used once, at the end, to measure how far it landed from that rule.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantdesk.terminal.formats import MINUS, clear, distinct
from quantdesk.track_a.model import FitResult, depth_check, depth_q, fit_window, gap, log_move_bp

# The video's settings.
WINDOW = 663
PERCENTILE = 90

PASS = "pass"
FAIL = "fail"
NO_DATA = "no_data"
NO_DEPTH_TEXT = "no depth data"


@dataclass
class Check:
    """One entry check: its name, whether it passed, the rule, and the numbers behind it."""

    key: str
    name: str
    status: str  # "pass", "fail" or "no_data"
    rule: str
    numbers: str


@dataclass
class BarAnalysis:
    """Everything worked out for one finished bar."""

    index: int
    fit: FitResult  # the rule fitted on the bars before this one
    nq_move: float
    es_move: float
    zn_move: float
    predicted: float  # the NQ move the rule expected
    gap: float  # actual NQ move minus predicted
    bid_depth: float | None
    ask_depth: float | None
    q: float | None
    error_with: float | None
    error_without: float | None
    checks: list[Check]
    signal: bool
    side: str | None  # "buy" or "sell" when a signal fired, else None


def move_between(price_before: float, price_now: float) -> float:
    """The move from one price to the next, in basis points."""
    moves = log_move_bp(pd.Series([price_before, price_now]))
    return float(moves.iloc[1])


def moves_table(nq_closes, es_closes, zn_closes) -> np.ndarray:
    """Turn three lists of closing prices into one table of moves: a row per bar, columns NQ, ES, ZN.

    The first row is empty (NaN) because the first bar has no bar before it.
    """
    columns = []
    for closes in (nq_closes, es_closes, zn_closes):
        columns.append(log_move_bp(pd.Series(closes)).to_numpy())
    return np.column_stack(columns)


def first_bar_with_full_window(window: int = WINDOW) -> int:
    """The earliest bar that has `window` moves before it (move 0 is empty, so one extra)."""
    return window + 1


# ---- the three entry checks ----


def check_big_enough(gap_now: float, threshold: float) -> Check:
    """Check 1: the gap's size is at or above the threshold."""
    status = PASS if abs(gap_now) >= threshold else FAIL
    sign = "≥" if status == PASS else "<"
    # Enough decimals that the two sides never look equal when they are not.
    size_text, threshold_text = distinct(abs(gap_now), threshold)
    gap_text = size_text if gap_now >= 0 else MINUS + size_text
    numbers = f"|{gap_text}| = {size_text} {sign} {threshold_text} bp"
    return Check("big_enough", "Big enough", status, "|gap| ≥ threshold", numbers)


def check_same_direction(gap_now: float, q: float | None) -> Check:
    """Check 2: the gap and Depth Q point the same way, so gap x Q is above zero."""
    rule = "gap × Q > 0"
    if q is None:
        return Check("same_direction", "Same direction", NO_DATA, rule, NO_DEPTH_TEXT)
    product = gap_now * q
    status = PASS if product > 0 else FAIL
    # Only the signs matter here, so the two numbers are printed (never as a bare
    # zero) with what their signs say, rather than a rounded product.
    q_text = clear(q, 4)
    if q < 0:
        q_text = f"({q_text})"
    if product > 0:
        verdict = "same sign, so gap × Q > 0"
    elif product < 0:
        verdict = "opposite signs, so gap × Q < 0"
    else:
        verdict = "one of them is zero, so gap × Q = 0"
    numbers = f"{clear(gap_now)} × {q_text}: {verdict}"
    return Check("same_direction", "Same direction", status, rule, numbers)


def check_smaller_error(error_with: float | None, error_without: float | None) -> Check:
    """Check 3: the miss is smaller when Depth Q is used to explain the gap than when it is not."""
    rule = "error with depth < error without"
    if error_with is None or error_without is None:
        return Check("smaller_error", "Smaller error", NO_DATA, rule, NO_DEPTH_TEXT)
    status = PASS if error_with < error_without else FAIL
    sign = "<" if status == PASS else "≥"
    with_text, without_text = distinct(error_with, error_without)
    numbers = f"{with_text} {sign} {without_text} bp"
    return Check("smaller_error", "Smaller error", status, rule, numbers)


def entry_side(checks: list[Check], gap_now: float) -> str | None:
    """The entry rule. Returns "buy", "sell", or None for "do nothing".

    This one function decides both what the screen calls a signal and what
    auto-trading does, so the two can never disagree. A check that has no depth
    data does not block the trade: without an order book, check 1 decides alone.
    """
    big_enough, same_direction, smaller_error = checks
    if big_enough.status == FAIL:  # check 1: the gap is smaller than the threshold
        return None
    if same_direction.status == FAIL:  # check 2: the order book points the other way
        return None
    if smaller_error.status == FAIL:  # check 3: depth does not help explain the gap
        return None
    if gap_now < 0:
        return "buy"  # NQ fell short of the rule: buy NQ, sell the hedge quantity of ES
    return "sell"  # NQ overshot the rule: sell NQ, buy the hedge quantity of ES


# ---- putting one bar together ----


def depth_numbers(fit: FitResult, gap_now: float, depths: np.ndarray, t: int, window: int) -> tuple:
    """Work out Depth Q for bar t and the two errors for check 3.

    The line gap = c + d x Q is fitted through the window's gaps and their Qs
    only. Bar t goes in as the last point, which depth_check leaves out of the
    fit and only judges against it: the same no-look-ahead rule as the main
    regression. The window's gaps are the fit's own misses, the same ones the
    threshold uses.
    """
    bid_depth, ask_depth = depths[t]
    q_now = depth_q(bid_depth, ask_depth)
    past_qs = depth_q(depths[t - window : t, 0], depths[t - window : t, 1])

    gaps = np.append(fit.residuals, gap_now)
    qs = np.append(past_qs, q_now)
    error_with, error_without = depth_check(gaps, qs)
    return float(bid_depth), float(ask_depth), float(q_now), error_with, error_without


def analyse_bar(
    moves: np.ndarray, depths: np.ndarray | None, t: int, window: int = WINDOW, pct: float = PERCENTILE
) -> BarAnalysis:
    """Work out everything for bar t, fitting the rule on the `window` bars before it only.

    `moves` is the table from moves_table(). `depths` has one (bid, ask) row per
    bar, or is None when there is no order-book data: then checks 2 and 3 say
    "no depth data" and check 1 decides on its own.
    """
    past = moves[t - window : t]  # stops just before t, so bar t is never in the fit
    fit = fit_window(past[:, 0], past[:, 1], past[:, 2], pct)

    nq_move, es_move, zn_move = (float(value) for value in moves[t])
    gap_now = float(gap(fit, nq_move, es_move, zn_move))
    predicted = nq_move - gap_now

    if depths is None:
        bid_depth = ask_depth = q_now = error_with = error_without = None
    else:
        bid_depth, ask_depth, q_now, error_with, error_without = depth_numbers(fit, gap_now, depths, t, window)

    checks = [
        check_big_enough(gap_now, fit.threshold),
        check_same_direction(gap_now, q_now),
        check_smaller_error(error_with, error_without),
    ]
    side = entry_side(checks, gap_now)
    fired = side is not None
    return BarAnalysis(
        t, fit, nq_move, es_move, zn_move, predicted, gap_now,
        bid_depth, ask_depth, q_now, error_with, error_without, checks, fired, side,
    )
