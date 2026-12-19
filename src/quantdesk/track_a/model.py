"""The Track A math: moves, the regression, the gap, the threshold, the hedge and Depth Q.

The idea in one paragraph: NQ (Nasdaq futures) mostly moves with ES (S&P 500 futures)
and a little with ZN (10-year Treasury futures). We fit a straight-line rule that
predicts NQ's move from the other two, using past bars only. When NQ lands unusually
far from that prediction, that distance is the "gap" we bet on closing.

Nothing in this file downloads data or places trades. It is only arithmetic.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantdesk.config import CONTRACTS

# The columns rolling_signals gives back, in order.
SIGNAL_COLUMNS = ["a", "b1", "b2", "gap", "threshold", "signal"]


def log_move_bp(price: pd.Series) -> pd.Series:
    """Turn a list of prices into moves, measured in basis points (1 bp = 0.01%).

    Each move compares a price with the one just before it:
    10,000 x ln(price now / price before). The first row has no "before",
    so it comes back empty (NaN).
    """
    return 10_000 * np.log(price / price.shift(1))


@dataclass
class FitResult:
    """What one regression over one window of bars produced.

    a          the constant: NQ's predicted move when ES and ZN do not move at all
    b1         how many bp NQ moves for each 1 bp move in ES
    b2         how many bp NQ moves for each 1 bp move in ZN
    residuals  for each bar in the window, how far the actual NQ move landed
               from the predicted one (actual minus predicted)
    threshold  the size a gap has to reach to count as "unusually big"
    """

    a: float
    b1: float
    b2: float
    residuals: np.ndarray
    threshold: float


def fit_window(nq, es, zn, pct: float = 90) -> FitResult:
    """Find the straight-line rule nq = a + b1*es + b2*zn that best fits these bars.

    "Best" means ordinary least squares: the a, b1 and b2 that make the squared
    misses as small as possible. The threshold is the level that `pct` percent of
    the misses (ignoring their sign) fall below, so with pct=90 only the biggest
    10% of misses in this window reach it.
    """
    nq = np.asarray(nq, dtype=float)
    es = np.asarray(es, dtype=float)
    zn = np.asarray(zn, dtype=float)

    # One row per bar: a 1 (for the constant a), the ES move and the ZN move.
    inputs = np.column_stack([np.ones(len(nq)), es, zn])
    answers, _, _, _ = np.linalg.lstsq(inputs, nq, rcond=None)
    a, b1, b2 = answers

    predicted = inputs @ answers
    residuals = nq - predicted
    threshold = np.percentile(np.abs(residuals), pct)
    return FitResult(float(a), float(b1), float(b2), residuals, float(threshold))


def gap(fit: FitResult, nq_move: float, es_move: float, zn_move: float) -> float:
    """How far NQ's actual move landed from the move the fit predicted.

    Actual minus predicted. Below zero means NQ moved less than expected
    (it looks cheap); above zero means it moved more than expected.
    """
    predicted = fit.a + fit.b1 * es_move + fit.b2 * zn_move
    return nq_move - predicted


def _empty_row() -> dict:
    """The output for a bar we cannot say anything about: blanks and no signal."""
    return {"a": np.nan, "b1": np.nan, "b2": np.nan, "gap": np.nan, "threshold": np.nan, "signal": False}


def _signal_row(nq: np.ndarray, es: np.ndarray, zn: np.ndarray, t: int, window: int, pct: float) -> dict:
    """Work out the output for bar t using only the `window` bars before it.

    The slice [t - window : t] stops just before t, so bar t's own move never
    goes into the fit. Bar t's move is used once, at the end, to measure its gap
    against that fit. This is what keeps the test free of look-ahead.
    """
    if t < window:
        return _empty_row()

    past = slice(t - window, t)
    past_nq, past_es, past_zn = nq[past], es[past], zn[past]
    if np.isnan(past_nq).any() or np.isnan(past_es).any() or np.isnan(past_zn).any():
        return _empty_row()

    fit = fit_window(past_nq, past_es, past_zn, pct)
    gap_now = gap(fit, nq[t], es[t], zn[t])
    # If bar t itself has a missing move, gap_now is NaN and this comparison is False.
    signal = bool(abs(gap_now) >= fit.threshold)
    return {"a": fit.a, "b1": fit.b1, "b2": fit.b2, "gap": gap_now, "threshold": fit.threshold, "signal": signal}


def rolling_signals(moves: pd.DataFrame, window: int = 250, pct: float = 90) -> pd.DataFrame:
    """For every bar, refit the rule on the bars before it and measure that bar's gap.

    `moves` needs the columns nq, es and zn (moves in basis points).
    The result has one row per input row with the columns
    a, b1, b2, gap, threshold and signal.

    Row t is fitted on rows t-window ... t-1 only, never on row t or anything
    later. `signal` is True when the gap's size is at or above the threshold.
    The first `window` rows have no full history, so they are blank with no signal.
    The same goes for any row whose window contains a missing value.
    """
    nq = moves["nq"].to_numpy(dtype=float)
    es = moves["es"].to_numpy(dtype=float)
    zn = moves["zn"].to_numpy(dtype=float)

    rows = []
    for t in range(len(moves)):
        rows.append(_signal_row(nq, es, zn, t, window, pct))

    out = pd.DataFrame(rows, index=moves.index, columns=SIGNAL_COLUMNS)
    out["signal"] = out["signal"].astype(bool)
    return out


def hedge_ratio(b1: float, nq_price: float, nq_mult: float, es_price: float, es_mult: float) -> float:
    """How many ES contracts offset one NQ contract.

    One contract is worth price x multiplier dollars. NQ moves b1 times as much
    as ES, so the answer is b1 x (dollars in one NQ) / (dollars in one ES).
    """
    nq_dollars = nq_price * nq_mult
    es_dollars = es_price * es_mult
    return b1 * nq_dollars / es_dollars


def hedge_contracts(b1: float, nq_price: float, es_price: float, base_mnq: int = 10, first_leg: str = "MNQ") -> int:
    """How many whole micro ES (MES) contracts offset `base_mnq` micro NQ (MNQ) contracts.

    You cannot trade a fraction of a contract, so the answer is rounded to the
    nearest whole number, and is never less than 1.

    first_leg names the contract being hedged. It is MNQ unless a variant says
    otherwise (M2K, the micro Russell, for the Russell pair); nq_price is then
    that contract's index level.
    """
    nq_mult = CONTRACTS[first_leg]["multiplier"]
    es_mult = CONTRACTS["MES"]["multiplier"]
    per_mnq = hedge_ratio(b1, nq_price, nq_mult, es_price, es_mult)
    return max(1, round(base_mnq * per_mnq))


def depth_q(bid_depth: float, ask_depth: float) -> float:
    """The video's order-book pressure number, Q.

    bid_depth is how much is waiting to buy, ask_depth how much is waiting to
    sell. The weights 1.59 and 3.36 are the ones shown in the video.
    """
    return (1.59 * bid_depth - 3.36 * ask_depth) / 100_000


def depth_check(gaps: np.ndarray, qs: np.ndarray) -> tuple[float, float]:
    """Does knowing Q make the latest gap easier to explain?

    Fits a straight line gap = c + d*Q through every bar given EXCEPT the last
    one. The last bar is then only judged against that line, never used to draw
    it: the same no-look-ahead rule as rolling_signals. (If the last bar helped
    draw the line, the line would lean toward it and the check would pass too
    often.) Returns two numbers for the last bar:

    error_with     how far the last gap is from what the line says it should be
    error_without  how far the last gap is from zero (the guess with no Q at all)

    If error_with is the smaller one, the depth term is helping.
    If any value is missing, or there are fewer than three bars (two to draw the
    line and one to judge), both come back NaN.
    """
    gaps = np.asarray(gaps, dtype=float)
    qs = np.asarray(qs, dtype=float)
    if len(gaps) < 3 or np.isnan(gaps).any() or np.isnan(qs).any():
        return (float("nan"), float("nan"))

    past_gaps = gaps[:-1]  # everything before the last bar
    past_qs = qs[:-1]
    inputs = np.column_stack([np.ones(len(past_qs)), past_qs])
    answers, _, _, _ = np.linalg.lstsq(inputs, past_gaps, rcond=None)
    constant, slope = answers
    fitted_last = constant + slope * qs[-1]

    error_with = abs(gaps[-1] - fitted_last)
    error_without = abs(gaps[-1])
    return (float(error_with), float(error_without))
