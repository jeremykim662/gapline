"""The pre-registered Track A rule, written to be read next to RESEARCH_LOG.md.

The numbers in the comments ("rule 4", "rule 7") are the numbered steps of the
first research-log entry. In one paragraph: each day we measure how far the
Nasdaq's move landed from what the S&P 500 and Treasuries predicted (the gap).
When the gap is unusually big we bet on part of it closing: we enter at the
next day's open, and leave when half the gap has closed (target), when it has
doubled (stop), or after five days (time).

`panel` holds the prices the signal and the returns come from. `ref` holds the
index-level futures prices used only to size the trade and turn returns into
dollars. Nothing here downloads data or knows about costs.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantdesk.backtest.trades import Leg, Trade
from quantdesk.config import CONTRACTS
from quantdesk.data.prices import roll_window_dates
from quantdesk.track_a.model import FitResult, gap, hedge_contracts, log_move_bp, rolling_signals

COUNT_NAMES = ["signals_seen", "signals_skipped_in_position", "signals_on_last_bar", "open_at_end"]


@dataclass
class Params:
    """The rule's settings. The defaults are the pre-registered ones.

    window       how many past days each regression is fitted on
    pct          the percentile of past misses a gap must reach to be a signal
    max_bars     the most closes a trade waits before the time exit
    target_frac  leave when the gap has shrunk to this fraction of its first size
    stop_mult    leave when the gap has grown to this many times its first size
    base_mnq     how many contracts of the first leg each trade uses
    first_leg    the contract traded against MES: MNQ (micro Nasdaq) in the primary,
                 M2K (micro Russell) in the Russell variant. Its prices are the
                 panel's nq_ columns and its index level is ref's nq_ref column.
    """

    window: int = 250
    pct: float = 90.0
    max_bars: int = 5
    target_frac: float = 0.5
    stop_mult: float = 2.0
    base_mnq: int = 10
    first_leg: str = "MNQ"


def panel_moves(panel: pd.DataFrame) -> pd.DataFrame:
    """Rule 1: each day's close-to-close move in basis points, for nq, es and zn."""
    return pd.DataFrame(
        {
            "nq": log_move_bp(panel["nq_close"]),
            "es": log_move_bp(panel["es_close"]),
            "zn": log_move_bp(panel["zn_close"]),
        }
    )


def frozen_fit(signals: pd.DataFrame, t: int) -> FitResult:
    """The regression as it stood on signal day t. Later days are measured against this, unchanged."""
    row = signals.iloc[t]
    return FitResult(float(row["a"]), float(row["b1"]), float(row["b2"]), np.array([]), float(row["threshold"]))


def exit_reason_at(gap_left: float, first_gap_size: float, k: int, params: Params) -> str | None:
    """Rule 7 at one close: say why we leave here, or None if we stay in.

    gap_left is how much of the gap is still there, measured in the direction
    of the first gap (so a gap that has flipped to the other side is negative).
    """
    if gap_left <= params.target_frac * first_gap_size:
        return "target"
    if gap_left >= params.stop_mult * first_gap_size:
        return "stop"
    if k == params.max_bars:
        return "time"
    return None


def find_exit(moves: pd.DataFrame, fit: FitResult, gap_t: float, t: int, params: Params) -> tuple[int, str] | None:
    """Rules 6 and 7: walk forward one close at a time until an exit is decided.

    Returns (k, reason): the exit was decided at the close k days after signal
    day t. Returns None when the data runs out before any exit is decided.
    """
    side = np.sign(gap_t)
    running_gap = gap_t  # this is C_k: the first gap plus each later day's miss
    for k in range(1, params.max_bars + 1):
        if t + k >= len(moves):
            return None
        day = moves.iloc[t + k]
        running_gap += gap(fit, day["nq"], day["es"], day["zn"])
        reason = exit_reason_at(running_gap * side, abs(gap_t), k, params)
        if reason is not None:
            return k, reason
    return None  # never reached: the last close always gives at least a time exit


def make_leg(symbol: str, contracts: int, ref_price: float, entry_open: float, exit_open: float) -> Leg:
    """Rule 9: one leg, priced at the index level and moved by the open-to-open return."""
    exit_price = ref_price * exit_open / entry_open
    return Leg(symbol, contracts, float(ref_price), float(exit_price), CONTRACTS[symbol]["multiplier"])


def touches_roll_window(index: pd.DatetimeIndex, roll_days: pd.DatetimeIndex, first_row: int, last_row: int) -> bool:
    """True if any trading day from first_row to last_row (both included) is a roll-window day."""
    days_in_trade = index[first_row : last_row + 1]
    return bool(days_in_trade.isin(roll_days).any())


def build_trade(
    panel: pd.DataFrame,
    ref: pd.DataFrame,
    signals: pd.DataFrame,
    roll_days: pd.DatetimeIndex,
    t: int,
    k: int,
    reason: str,
    params: Params,
) -> Trade:
    """Rules 5 and 9: turn a signal on day t and an exit decided k days later into a Trade."""
    gap_t = float(signals["gap"].iloc[t])
    b1 = float(signals["b1"].iloc[t])
    nq_ref = float(ref["nq_ref"].iloc[t])
    es_ref = float(ref["es_ref"].iloc[t])
    if np.isnan(nq_ref) or np.isnan(es_ref):
        raise ValueError(f"No reference price on signal day {panel.index[t]}.")

    # Gap below zero: the Nasdaq looks cheap, so buy it and sell the S&P. Above zero: the reverse.
    direction = 1 if gap_t < 0 else -1
    hedge = hedge_contracts(b1, nq_ref, es_ref, params.base_mnq, params.first_leg)

    entry_row = t + 1  # filled at the next day's open
    exit_row = t + k + 1  # filled at the open after the close that decided the exit
    entry, leave = panel.iloc[entry_row], panel.iloc[exit_row]
    legs = [
        make_leg(params.first_leg, direction * params.base_mnq, nq_ref, entry["nq_open"], leave["nq_open"]),
        make_leg("MES", -direction * hedge, es_ref, entry["es_open"], leave["es_open"]),
    ]
    meta = {
        "signal_time": panel.index[t],
        "direction": direction,
        "gap": gap_t,
        "threshold": float(signals["threshold"].iloc[t]),
        "b1": b1,
        "hedge": int(hedge),
        "bars_held": int(k),
        "nq_notional": params.base_mnq * CONTRACTS[params.first_leg]["multiplier"] * nq_ref,
        "in_roll_window": touches_roll_window(panel.index, roll_days, t, exit_row),
    }
    return Trade(panel.index[entry_row], panel.index[exit_row], legs, reason, meta)


def check_inputs(panel: pd.DataFrame, ref: pd.DataFrame) -> None:
    """Stop early if the reference prices are not lined up day for day with the panel."""
    if not panel.index.equals(ref.index):
        raise ValueError("ref must have exactly the same dates as panel.")


def run_reversion(panel: pd.DataFrame, ref: pd.DataFrame, params: Params = Params()) -> tuple[list[Trade], dict]:
    """Run the pre-registered rule over the whole panel, one position at a time.

    panel  columns nq_open, nq_close, es_open, es_close, zn_open, zn_close
    ref    columns nq_ref, es_ref on the same dates (index-level futures closes)

    Returns the finished trades and a dict of counts: signals_seen,
    signals_skipped_in_position, signals_on_last_bar and open_at_end.
    """
    check_inputs(panel, ref)
    last_row = len(panel) - 1

    # Rules 1 to 3: moves, then for each day a fit on the 250 days before it, its gap and its threshold.
    moves = panel_moves(panel)
    signals = rolling_signals(moves, params.window, params.pct)
    roll_days = roll_window_dates(panel.index, days_before=5, days_after=5)

    trades = []
    counts = {name: 0 for name in COUNT_NAMES}
    flat_from = 0  # the first row at whose close no position is open

    # A gap of exactly zero has no direction, so it cannot be traded (real prices never give one).
    is_signal = signals["signal"] & (signals["gap"] != 0)
    for t in np.flatnonzero(is_signal.to_numpy()):
        t = int(t)
        counts["signals_seen"] += 1

        # Rules 4 and 8: one position at a time; a signal while one is open is skipped and counted.
        if t < flat_from:
            counts["signals_skipped_in_position"] += 1
            continue

        # Rule 5: enter at the next day's open. On the last bar there is no next day.
        if t == last_row:
            counts["signals_on_last_bar"] += 1
            continue

        # Rules 6 and 7: find the close that decides the exit. It is filled at the open after it.
        gap_t = float(signals["gap"].iloc[t])
        found = find_exit(moves, frozen_fit(signals, t), gap_t, t, params)

        # Rule 8: a position still open when the data ends is not a trade.
        if found is None or t + found[0] + 1 > last_row:
            counts["open_at_end"] += 1
            flat_from = len(panel)  # it stays open for every remaining close
            continue

        k, reason = found
        trades.append(build_trade(panel, ref, signals, roll_days, t, k, reason, params))
        flat_from = t + k + 1  # out at that day's open, so flat again by its close
    return trades, counts
