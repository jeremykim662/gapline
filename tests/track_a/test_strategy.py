"""Tests for the pre-registered Track A rule. No network and no real prices.

Every panel here is made up. The Nasdaq move is built as exactly
1 + 1.3 x S&P move - 0.085 x Treasury move, plus a "noise" we choose by hand:

  rows 1 to 250    noise of +5 or -5 basis points, taking turns (the warm-up)
  row 251 onward   no noise at all, except on the days a test plants one

So the threshold sits a little above 5 bp, quiet days have a gap near 0, and a planted
day has a gap very close to the number planted. Row 251 is the first row the
rule can use; tests call it "day 0" and count from there.
"""

import json

import numpy as np
import pandas as pd
import pytest

from quantdesk.config import ETF_TICKERS, FUT_TICKERS
from quantdesk.track_a import run
from quantdesk.track_a.model import fit_window, gap, hedge_contracts, log_move_bp
from quantdesk.track_a.strategy import Params, exit_reason_at, run_reversion

FIRST = 251  # row number of "day 0", the first row with 250 moves before it
PRICE_COLUMNS = ["nq_open", "nq_close", "es_open", "es_close", "zn_open", "zn_close"]


def prices_from_moves(moves_bp: np.ndarray, overnight_bp: np.ndarray, start: float) -> tuple[np.ndarray, np.ndarray]:
    """Turn daily moves into closes, and put each open a little away from the close before it."""
    closes = start * np.exp(np.cumsum(moves_bp) / 10_000)
    opens = np.empty(len(closes))
    opens[0] = start
    opens[1:] = closes[:-1] * np.exp(overnight_bp[1:] / 10_000)
    return opens, closes


def make_panel(
    planted: dict[int, float],
    days_after_first: int = 20,
    day0: str = "2019-04-01",
    es_moves: dict[int, float] | None = None,
) -> pd.DataFrame:
    """Build a made-up price panel with a known relationship and planted outlier days.

    planted maps a day number (0 = row 251) to the extra Nasdaq move, in basis
    points, on that day. days_after_first is how many rows follow day 0.
    day0 is the calendar date given to row 251. es_moves lets a test set the
    S&P move itself on chosen days (the Nasdaq still follows it by the same rule).
    """
    rows = FIRST + 1 + days_after_first
    rng = np.random.default_rng(0)
    es = rng.normal(0, 100, rows)
    zn = rng.normal(0, 30, rows)
    for day_number, move in (es_moves or {}).items():
        es[FIRST + day_number] = move

    noise = np.zeros(rows)
    noise[1:FIRST] = np.where(np.arange(1, FIRST) % 2 == 0, 5.0, -5.0)
    for day, extra in planted.items():
        noise[FIRST + day] = extra
    nq = 1 + 1.3 * es - 0.085 * zn + noise
    for moves in (nq, es, zn):
        moves[0] = 0.0  # the first row has no move

    start = pd.Timestamp(day0) - FIRST * pd.offsets.BDay()
    panel = pd.DataFrame(index=pd.bdate_range(start, periods=rows, name="date"))
    panel["nq_open"], panel["nq_close"] = prices_from_moves(nq, rng.normal(0, 20, rows), 300.0)
    panel["es_open"], panel["es_close"] = prices_from_moves(es, rng.normal(0, 20, rows), 400.0)
    panel["zn_open"], panel["zn_close"] = prices_from_moves(zn, rng.normal(0, 5, rows), 100.0)
    return panel[PRICE_COLUMNS]


def make_ref(panel: pd.DataFrame) -> pd.DataFrame:
    """Made-up index levels for sizing, different on every row and nothing like the panel's prices."""
    step = np.arange(len(panel))
    return pd.DataFrame({"nq_ref": 15_000.0 + 10 * step, "es_ref": 4_000.0 + 2 * step}, index=panel.index)


def run_rule(planted: dict[int, float], **panel_options):
    """Build a panel, run the rule on it, and hand back everything a test might check."""
    panel = make_panel(planted, **panel_options)
    ref = make_ref(panel)
    trades, counts = run_reversion(panel, ref, Params())
    return panel, ref, trades, counts


def day(panel: pd.DataFrame, number: int) -> pd.Timestamp:
    """The calendar date of day `number`, counting from day 0 = row 251."""
    return panel.index[FIRST + number]


def change_rows(frame: pd.DataFrame, first_row: int, seed: int = 1) -> pd.DataFrame:
    """Copy a table and multiply every number from first_row onward by a random factor."""
    changed = frame.copy()
    rng = np.random.default_rng(seed)
    factors = np.exp(rng.normal(0, 0.02, size=changed.iloc[first_row:].shape))
    changed.iloc[first_row:] = changed.iloc[first_row:].to_numpy() * factors
    return changed


def as_plain(trade) -> tuple:
    """Everything about a trade, in a form two trades can be compared with ==."""
    legs = [(leg.symbol, leg.contracts, leg.entry_price, leg.exit_price, leg.multiplier) for leg in trade.legs]
    return (trade.entry_time, trade.exit_time, legs, trade.exit_reason, trade.meta)


# ---- settings ----


def test_default_settings_are_the_pre_registered_ones():
    params = Params()

    assert (params.window, params.pct, params.max_bars) == (250, 90.0, 5)
    assert (params.target_frac, params.stop_mult, params.base_mnq) == (0.5, 2.0, 10)


# ---- entering ----


def test_quiet_data_makes_no_trades():
    _, _, trades, counts = run_rule({})

    assert trades == []
    assert counts["signals_seen"] == 0


def test_planted_negative_gap_makes_one_trade_long_mnq_entered_at_next_open():
    panel, _, trades, counts = run_rule({0: -100.0})

    assert len(trades) == 1
    trade = trades[0]
    mnq, mes = trade.legs
    assert (mnq.symbol, mnq.contracts) == ("MNQ", 10)
    assert mes.symbol == "MES" and mes.contracts < 0
    assert trade.meta["direction"] == 1
    assert trade.meta["signal_time"] == day(panel, 0)
    assert trade.entry_time == day(panel, 1)
    assert trade.meta["gap"] == pytest.approx(-100.0, abs=2.0)
    assert counts["signals_seen"] == 1


def test_gap_and_threshold_come_from_a_fit_on_exactly_the_250_moves_before_the_signal_day():
    panel, _, trades, _ = run_rule({0: -100.0})

    # Done by hand: moves on rows 1 to 250 go into the fit; row 251 (day 0) is measured against it.
    moves = pd.DataFrame({name: log_move_bp(panel[f"{name}_close"]) for name in ["nq", "es", "zn"]})
    past = moves.iloc[FIRST - 250 : FIRST]
    fit = fit_window(past["nq"], past["es"], past["zn"], 90)
    today = moves.iloc[FIRST]

    assert trades[0].meta["threshold"] == pytest.approx(fit.threshold)
    assert trades[0].meta["gap"] == pytest.approx(gap(fit, today["nq"], today["es"], today["zn"]))
    assert trades[0].meta["b1"] == pytest.approx(fit.b1)


def test_planted_positive_gap_is_the_reverse_short_mnq_long_mes():
    _, _, trades, _ = run_rule({0: 100.0})

    mnq, mes = trades[0].legs
    assert (mnq.symbol, mnq.contracts) == ("MNQ", -10)
    assert mes.symbol == "MES" and mes.contracts > 0
    assert trades[0].meta["direction"] == -1


def test_hedge_is_sized_from_the_reference_prices_on_the_signal_day():
    # The S&P reference price is far apart on the day before, the signal day and the
    # day after, so each of those days would give a different number of contracts.
    panel = make_panel({0: -100.0})
    ref = make_ref(panel)
    ref.loc[panel.index[FIRST - 1], "es_ref"] = 9_000.0
    ref.loc[panel.index[FIRST], "es_ref"] = 4_500.0
    ref.loc[panel.index[FIRST + 1], "es_ref"] = 2_250.0

    trades, _ = run_reversion(panel, ref, Params())

    trade = trades[0]
    hedge_if_sized_on = {}
    for row in [FIRST - 1, FIRST, FIRST + 1]:
        hedge_if_sized_on[row] = hedge_contracts(trade.meta["b1"], ref["nq_ref"].iloc[row], ref["es_ref"].iloc[row], 10)
    assert len(set(hedge_if_sized_on.values())) == 3
    assert trade.meta["hedge"] == hedge_if_sized_on[FIRST]
    assert trade.legs[1].contracts == -hedge_if_sized_on[FIRST]
    assert trade.legs[1].entry_price == 4_500.0
    assert trade.meta["nq_notional"] == pytest.approx(10 * 2.0 * ref["nq_ref"].iloc[FIRST], rel=1e-9)
    assert trade.meta["b1"] == pytest.approx(1.3, abs=0.02)


def test_reference_prices_must_have_the_same_dates_as_the_panel():
    panel = make_panel({0: -100.0})
    short_ref = make_ref(panel).iloc[:-1]

    with pytest.raises(ValueError):
        run_reversion(panel, short_ref, Params())


# ---- exits ----


def test_target_exit_when_half_the_gap_has_closed():
    # Gap -100, then +60 back the next day: 40 is left, which is under half of 100.
    panel, _, trades, _ = run_rule({0: -100.0, 1: 60.0})

    trade = trades[0]
    assert trade.exit_reason == "target"
    assert trade.meta["bars_held"] == 1
    assert trade.exit_time == day(panel, 2)


def test_stop_exit_when_the_gap_doubles():
    # Gap -100, then another -110: the gap is now 210, more than twice 100.
    panel, _, trades, _ = run_rule({0: -100.0, 1: -110.0})

    trade = trades[0]
    assert trade.exit_reason == "stop"
    assert trade.meta["bars_held"] == 1
    assert trade.exit_time == day(panel, 2)


def test_time_exit_after_exactly_five_bars():
    panel, _, trades, _ = run_rule({0: -100.0})

    trade = trades[0]
    assert trade.exit_reason == "time"
    assert trade.meta["bars_held"] == 5
    assert trade.exit_time == day(panel, 6)


def test_target_can_be_reached_on_a_later_bar():
    # Nothing on day 1 or 2, then +70 back on day 3.
    panel, _, trades, _ = run_rule({0: -100.0, 3: 70.0})

    trade = trades[0]
    assert trade.exit_reason == "target"
    assert trade.meta["bars_held"] == 3
    assert trade.exit_time == day(panel, 4)


def test_gap_that_overshoots_through_zero_counts_as_closed():
    # Gap -100, then +260 back: the gap is now 160 on the other side. That is closed, not doubled.
    panel, _, trades, _ = run_rule({0: -100.0, 1: 260.0})

    assert trades[0].exit_reason == "target"
    assert trades[0].meta["bars_held"] == 1
    assert trades[0].exit_time == day(panel, 2)


def test_positive_gap_target_exit_when_half_the_gap_has_closed():
    # Gap +100, then -60 back: 40 is left, which is under half of 100.
    panel, _, trades, _ = run_rule({0: 100.0, 1: -60.0})

    assert trades[0].meta["direction"] == -1
    assert trades[0].exit_reason == "target"
    assert trades[0].meta["bars_held"] == 1
    assert trades[0].exit_time == day(panel, 2)


def test_positive_gap_stop_exit_when_the_gap_doubles():
    # Gap +100, then another +110: the gap is now 210, more than twice 100.
    panel, _, trades, _ = run_rule({0: 100.0, 1: 110.0})

    assert trades[0].meta["direction"] == -1
    assert trades[0].exit_reason == "stop"
    assert trades[0].meta["bars_held"] == 1
    assert trades[0].exit_time == day(panel, 2)


def test_positive_gap_that_overshoots_through_zero_counts_as_closed():
    panel, _, trades, _ = run_rule({0: 100.0, 1: -260.0})

    assert trades[0].exit_reason == "target"
    assert trades[0].meta["bars_held"] == 1


def test_positive_gap_time_exit_after_exactly_five_bars():
    panel, _, trades, _ = run_rule({0: 100.0})

    assert trades[0].exit_reason == "time"
    assert trades[0].meta["bars_held"] == 5
    assert trades[0].exit_time == day(panel, 6)


def test_exactly_half_the_gap_left_is_a_target_exit():
    # Rule 7 says "at or below half": exactly half counts, a hair above does not.
    assert exit_reason_at(50.0, 100.0, 1, Params()) == "target"
    assert exit_reason_at(50.001, 100.0, 1, Params()) is None


def test_exactly_twice_the_gap_is_a_stop_exit():
    # Rule 7 says "at or above twice": exactly twice counts, a hair below does not.
    assert exit_reason_at(200.0, 100.0, 1, Params()) == "stop"
    assert exit_reason_at(199.999, 100.0, 1, Params()) is None


def test_time_exit_is_only_named_on_the_fifth_close_and_only_if_nothing_else_applies():
    assert exit_reason_at(100.0, 100.0, 4, Params()) is None
    assert exit_reason_at(100.0, 100.0, 5, Params()) == "time"
    assert exit_reason_at(50.0, 100.0, 5, Params()) == "target"
    assert exit_reason_at(200.0, 100.0, 5, Params()) == "stop"


def test_exit_uses_the_fit_frozen_on_the_signal_day_not_a_later_refit():
    # Day 0 pairs a huge S&P move with a -300 gap. Any fit that includes day 0 has a
    # clearly lower b1, and with the S&P up 1,000 bp on each of the next five days it
    # would see the gap closing and leave at the target. The frozen fit sees no change.
    big_days = {0: 3000.0, 1: 1000.0, 2: 1000.0, 3: 1000.0, 4: 1000.0, 5: 1000.0}

    panel, _, trades, _ = run_rule({0: -300.0}, es_moves=big_days)

    assert trades[0].meta["signal_time"] == day(panel, 0)
    assert trades[0].exit_reason == "time"
    assert trades[0].meta["bars_held"] == 5


# ---- profit and loss ----


def test_each_leg_is_the_reference_price_scaled_by_the_open_to_open_return():
    panel, ref, trades, _ = run_rule({0: -100.0})

    trade = trades[0]
    entry_row, exit_row = FIRST + 1, FIRST + 6
    nq_ref = ref["nq_ref"].iloc[FIRST]
    es_ref = ref["es_ref"].iloc[FIRST]
    nq_return = panel["nq_open"].iloc[exit_row] / panel["nq_open"].iloc[entry_row] - 1
    es_return = panel["es_open"].iloc[exit_row] / panel["es_open"].iloc[entry_row] - 1

    mnq, mes = trade.legs
    assert mnq.entry_price == pytest.approx(nq_ref)
    assert mnq.exit_price == pytest.approx(nq_ref * (1 + nq_return))
    assert mes.entry_price == pytest.approx(es_ref)
    assert mes.exit_price == pytest.approx(es_ref * (1 + es_return))
    by_hand = 10 * 2.0 * nq_ref * nq_return - trade.meta["hedge"] * 5.0 * es_ref * es_return
    assert trade.gross == pytest.approx(by_hand)


# ---- one position at a time ----


def test_second_signal_while_in_a_position_is_skipped_and_counted():
    # Day 2's -30 is a signal (far above the 5 bp threshold) but a trade is already on.
    _, _, trades, counts = run_rule({0: -100.0, 2: -30.0})

    assert len(trades) == 1
    assert counts["signals_seen"] == 2
    assert counts["signals_skipped_in_position"] == 1


def test_signal_at_the_close_that_decides_the_exit_is_still_skipped():
    # The time exit is decided at day 5's close and filled at day 6's open,
    # so the position is still open at day 5's close.
    _, _, trades, counts = run_rule({0: -100.0, 5: -30.0})

    assert len(trades) == 1
    assert counts["signals_skipped_in_position"] == 1


def test_signal_on_the_day_the_exit_was_filled_starts_a_new_trade():
    # The first trade is out at day 6's open, so nothing is open at day 6's close.
    panel, _, trades, counts = run_rule({0: -100.0, 6: -100.0})

    assert len(trades) == 2
    assert trades[1].meta["signal_time"] == day(panel, 6)
    assert trades[1].entry_time == day(panel, 7)
    assert counts["signals_skipped_in_position"] == 0


# ---- the end of the data ----


def test_signal_on_the_last_bar_makes_no_trade():
    _, _, trades, counts = run_rule({0: -100.0}, days_after_first=0)

    assert trades == []
    assert counts["signals_seen"] == 1
    assert counts["signals_on_last_bar"] == 1
    assert counts["open_at_end"] == 0


def test_position_open_when_the_data_ends_is_not_a_trade():
    _, _, trades, counts = run_rule({0: -100.0}, days_after_first=3)

    assert trades == []
    assert counts["open_at_end"] == 1


def test_exit_decided_on_the_last_close_has_no_open_to_fill_at_so_is_not_a_trade():
    _, _, trades, counts = run_rule({0: -100.0}, days_after_first=5)

    assert trades == []
    assert counts["open_at_end"] == 1


def test_the_same_position_becomes_a_trade_once_the_exit_open_exists():
    _, _, trades, counts = run_rule({0: -100.0}, days_after_first=6)

    assert len(trades) == 1
    assert counts["open_at_end"] == 0


def test_counts_have_the_agreed_names():
    _, _, _, counts = run_rule({0: -100.0})

    assert set(counts) == {"signals_seen", "signals_skipped_in_position", "signals_on_last_bar", "open_at_end"}


# ---- no looking ahead ----


def test_changing_prices_after_the_exit_bar_leaves_the_trade_identical():
    panel = make_panel({0: -100.0, 1: 60.0})
    ref = make_ref(panel)
    before, _ = run_reversion(panel, ref, Params())
    exit_row = FIRST + 2

    changed = change_rows(panel, exit_row + 1)
    # The exit is filled at the exit bar's open, so that bar's close is also "later".
    for column in ["nq_close", "es_close", "zn_close"]:
        changed.loc[changed.index[exit_row], column] *= 1.03
    changed_ref = change_rows(ref, FIRST + 1)
    after, _ = run_reversion(changed, changed_ref, Params())

    assert as_plain(after[0]) == as_plain(before[0])


def test_changing_prices_after_the_signal_close_does_not_change_the_entry_decision():
    panel = make_panel({0: -100.0})
    ref = make_ref(panel)
    before, _ = run_reversion(panel, ref, Params())

    for seed in [1, 2, 3]:
        changed = change_rows(panel, FIRST + 1, seed)
        changed_ref = change_rows(ref, FIRST + 1, seed)
        after, _ = run_reversion(changed, changed_ref, Params())

        assert after[0].entry_time == before[0].entry_time
        for name in ["signal_time", "direction", "gap", "threshold", "b1", "hedge", "nq_notional"]:
            assert after[0].meta[name] == before[0].meta[name]
        assert [leg.contracts for leg in after[0].legs] == [leg.contracts for leg in before[0].legs]
        assert [leg.entry_price for leg in after[0].legs] == [leg.entry_price for leg in before[0].legs]


def test_changing_prices_after_a_quiet_close_does_not_create_a_trade_at_that_close():
    panel = make_panel({})
    ref = make_ref(panel)
    quiet_row = FIRST + 3

    for seed in [1, 2, 3]:
        changed = change_rows(panel, quiet_row + 1, seed)
        trades, _ = run_reversion(changed, ref, Params())

        assert all(trade.meta["signal_time"] > panel.index[quiet_row] for trade in trades)


# ---- roll window flag ----


def test_trade_far_from_a_third_friday_is_not_in_the_roll_window():
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-04-01")

    assert trades[0].meta["in_roll_window"] is False


def test_trade_signalled_inside_the_roll_window_is_flagged():
    # The third Friday of March 2019 is the 15th; the 11th is one of the 5 trading days before it.
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-03-11")

    assert trades[0].meta["in_roll_window"] is True


def test_trade_whose_exit_day_reaches_the_roll_window_is_flagged():
    # Signal on Thursday 2019-02-28, time exit filled at the open of Friday 2019-03-08,
    # which is the first of the 5 trading days before the third Friday.
    panel, _, trades, _ = run_rule({0: -100.0}, day0="2019-02-28")

    assert trades[0].exit_time == pd.Timestamp("2019-03-08")
    assert trades[0].meta["in_roll_window"] is True


def test_trade_that_ends_the_day_before_the_roll_window_is_not_flagged():
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-02-27")

    assert trades[0].exit_time == pd.Timestamp("2019-03-07")
    assert trades[0].meta["in_roll_window"] is False


def test_trade_signalled_on_the_monday_after_the_third_friday_is_flagged():
    # Clarification 1: the window also holds the third Friday (2019-03-15) and the 4 trading days after it.
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-03-18")

    assert trades[0].meta["in_roll_window"] is True


def test_trade_signalled_on_the_last_day_of_the_roll_window_is_flagged():
    # Thursday 2019-03-21 is the fourth trading day after the third Friday.
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-03-21")

    assert trades[0].meta["in_roll_window"] is True


def test_trade_signalled_the_day_after_the_roll_window_ends_is_not_flagged():
    _, _, trades, _ = run_rule({0: -100.0}, day0="2019-03-22")

    assert trades[0].meta["in_roll_window"] is False


# ---- run.py (kept here because Task 5 has no separate test file for it) ----


def no_nan_allowed(text: str):
    """json.loads calls this if the file holds NaN or Infinity, which strict JSON does not allow."""
    raise AssertionError(f"summary holds {text}, which is not valid JSON")


def report_on_made_up_data(dataset: str, tmp_path, day0: str = "2019-04-01"):
    """Run the whole report step on a made-up panel, writing only into a temporary folder.

    The panel makes three trades: signals on day 0 (out at day 2), day 3 (out at day 9)
    and day 12 (out at day 18). With the default day0 none of them is near a contract roll.
    """
    panel = make_panel({0: -100.0, 1: 60.0, 3: 100.0, 12: -100.0}, days_after_first=25, day0=day0)
    log_path = tmp_path / "LOG.md"
    paths = run.run_and_report(dataset, "dev", panel, make_ref(panel), "made-up prices", tmp_path, log_path)
    return paths, log_path


def test_main_refuses_any_period_but_dev_before_loading_anything(monkeypatch):
    def fail_if_called(dataset):
        raise AssertionError("prices were loaded for a locked period")

    monkeypatch.setattr(run, "load_inputs", fail_if_called)

    for period in ["all", "holdout", "2024"]:
        with pytest.raises(SystemExit) as stopped:
            run.main("etf", period)
        assert "go-ahead" in str(stopped.value)


def test_main_refuses_an_unknown_dataset():
    with pytest.raises(SystemExit):
        run.main("crypto", "dev")


def test_report_writes_the_ledger_summary_charts_and_log_entry(tmp_path):
    paths, log_path = report_on_made_up_data("etf", tmp_path)

    for path in paths.values():
        assert path.exists()
    assert paths["trades"].name == "dev_etf_trades.csv"
    assert paths["summary"].name == "dev_etf_summary.json"

    ledger = pd.read_csv(paths["trades"])
    assert len(ledger) == 3
    for column in ["gross", "cost_1x", "net_1x", "cost_2x", "net_2x", "direction", "signal_time", "in_roll_window"]:
        assert column in ledger.columns
    assert (ledger["cost_2x"] == 2 * ledger["cost_1x"]).all()

    log_text = log_path.read_text()
    assert "development data" in log_text
    assert "etf" in log_text.lower()
    assert "- **Skeptic's verdict:** pending" in log_text


def test_summary_has_the_agreed_numbers_and_is_strict_json(tmp_path):
    paths, _ = report_on_made_up_data("etf", tmp_path)

    summary = json.loads(paths["summary"].read_text(), parse_constant=no_nan_allowed)
    assert summary["counters"]["signals_seen"] >= 3
    block = summary["all_trades"]
    assert block["trade_count"] == 3
    assert sum(block["exit_reasons"].values()) == 3
    assert set(block["exit_reasons"]) == {"target", "stop", "time"}
    for name in ["first_trade_entry", "last_trade_exit", "trades_per_year", "net_by_exit_year"]:
        assert name in block
    for costs in ["gross", "net_1x", "net_2x"]:
        assert set(block["dollars"][costs]) >= {"n", "mean", "median", "total"}
        assert set(block["basis_points_of_nq_notional"][costs]) == {"mean", "median", "total"}
    for costs in ["net_1x", "net_2x"]:
        assert len(block["bootstrap_95_interval_of_mean"][costs]) == 2
        assert block["max_drawdown"][costs] >= 0
    assert len(block["kill_criteria"]) == 5
    assert "without_roll_window_trades" not in summary


def test_basis_points_are_net_divided_by_the_nasdaq_notional(tmp_path):
    paths, _ = report_on_made_up_data("etf", tmp_path)

    ledger = pd.read_csv(paths["trades"])
    summary = json.loads(paths["summary"].read_text())
    by_hand = (ledger["net_1x"] / ledger["nq_notional"] * 10_000).mean()
    assert summary["all_trades"]["basis_points_of_nq_notional"]["net_1x"]["mean"] == pytest.approx(by_hand)


def test_futures_report_repeats_the_headline_without_roll_window_trades(tmp_path):
    paths, log_path = report_on_made_up_data("futures", tmp_path)

    summary = json.loads(paths["summary"].read_text(), parse_constant=no_nan_allowed)
    assert summary["all_trades"]["trade_count"] == 3
    # No trade in this panel is near a contract roll, so leaving those out leaves all three.
    assert summary["without_roll_window_trades"]["trade_count"] == 3
    assert "futures" in log_path.read_text().lower()


def test_futures_report_leaves_out_exactly_the_roll_window_trades(tmp_path):
    # Day 0 is Monday 2019-03-11, inside the March roll window. The first two trades
    # touch the window; the third (signal 2019-03-27) is clear of it.
    paths, _ = report_on_made_up_data("futures", tmp_path, day0="2019-03-11")

    ledger = pd.read_csv(paths["trades"])
    summary = json.loads(paths["summary"].read_text(), parse_constant=no_nan_allowed)
    assert list(ledger["in_roll_window"]) == [True, True, False]
    outside = ledger[~ledger["in_roll_window"]]
    block = summary["without_roll_window_trades"]
    assert summary["all_trades"]["trade_count"] == 3
    assert block["trade_count"] == len(outside) == 1
    assert block["dollars"]["net_1x"]["total"] == pytest.approx(outside["net_1x"].sum())
    assert block["dollars"]["net_2x"]["total"] == pytest.approx(outside["net_2x"].sum())
    assert block["first_trade_entry"] == outside["entry_time"].iloc[0][:10]
    assert block["kill_criteria"]["3_at_least_100_trades"]["value"] == 1


def test_summary_numbers_match_the_ledger_worked_by_hand(tmp_path):
    paths, _ = report_on_made_up_data("etf", tmp_path)

    ledger = pd.read_csv(paths["trades"], parse_dates=["exit_time"]).sort_values("exit_time")
    block = json.loads(paths["summary"].read_text())["all_trades"]

    # Largest fall of the running total from its highest point so far, starting at zero.
    running, highest, worst_fall = 0.0, 0.0, 0.0
    for net in ledger["net_1x"]:
        running += net
        highest = max(highest, running)
        worst_fall = max(worst_fall, highest - running)
    assert block["max_drawdown"]["net_1x"] == pytest.approx(worst_fall)

    # Day 0 (2019-04-01) is the first usable signal day and the panel ends 25 trading days later.
    years = (pd.Timestamp("2019-04-01") + 25 * pd.offsets.BDay() - pd.Timestamp("2019-04-01")).days / 365.25
    assert block["trades_per_year"] == pytest.approx(3 / years)

    assert set(block["net_by_exit_year"]) == {"2019"}
    assert block["net_by_exit_year"]["2019"]["trades"] == 3
    assert block["net_by_exit_year"]["2019"]["net_1x"] == pytest.approx(ledger["net_1x"].sum())
    assert block["net_by_exit_year"]["2019"]["net_2x"] == pytest.approx(ledger["net_2x"].sum())


# ---- run.py: loading the inputs (the price loader is replaced by made-up data) ----


def made_up_futures_with_missing_days(ticker: str, period: str = "dev") -> pd.DataFrame:
    """Stands in for load_daily: futures bars on 1, 4 and 5 April 2019, none on the 2nd or 3rd."""
    assert period == "dev"
    dates = pd.DatetimeIndex(pd.to_datetime(["2019-04-01", "2019-04-04", "2019-04-05"]), name="date")
    closes = {"NQ=F": [7000.0, 7300.0, 7400.0], "ES=F": [2800.0, 2830.0, 2840.0]}[ticker]
    return pd.DataFrame({"open": [1.0, 1.0, 1.0], "close": closes}, index=dates)


def made_up_week_panel() -> pd.DataFrame:
    """A five-day price panel (1 to 5 April 2019) with a different number in every cell."""
    dates = pd.bdate_range("2019-04-01", "2019-04-05", name="date")
    values = np.arange(1.0, 31.0).reshape(5, 6)
    return pd.DataFrame(values, index=dates, columns=PRICE_COLUMNS)


def test_sizing_price_is_the_latest_futures_close_on_or_before_the_day_never_a_later_one(monkeypatch):
    monkeypatch.setattr(run, "load_daily", made_up_futures_with_missing_days)

    ref = run.futures_closes_on(pd.bdate_range("2019-04-01", "2019-04-05"))

    # 3 April is nearer to the bar of the 4th than to the bar of the 1st, and still gets the 1st.
    assert list(ref["nq_ref"]) == [7000.0, 7000.0, 7000.0, 7300.0, 7400.0]
    assert list(ref["es_ref"]) == [2800.0, 2800.0, 2800.0, 2830.0, 2840.0]


def test_etf_inputs_take_prices_from_the_etfs_and_sizing_from_the_futures(monkeypatch):
    asked = []

    def made_up_panel(tickers, period="dev"):
        asked.append((tickers, period))
        return made_up_week_panel()

    monkeypatch.setattr(run, "load_panel", made_up_panel)
    monkeypatch.setattr(run, "load_daily", made_up_futures_with_missing_days)

    panel, ref, _ = run.load_inputs("etf")

    assert asked == [(ETF_TICKERS, "dev")]
    pd.testing.assert_frame_equal(panel, made_up_week_panel())
    assert ref.index.equals(panel.index)
    assert list(ref.columns) == ["nq_ref", "es_ref"]
    assert list(ref["nq_ref"]) == [7000.0, 7000.0, 7000.0, 7300.0, 7400.0]


def test_futures_inputs_use_the_panels_own_closes_for_sizing(monkeypatch):
    asked = []

    def made_up_panel(tickers, period="dev"):
        asked.append((tickers, period))
        return made_up_week_panel()

    def fail_if_called(ticker, period="dev"):
        raise AssertionError("the futures run should not load anything beyond its own panel")

    monkeypatch.setattr(run, "load_panel", made_up_panel)
    monkeypatch.setattr(run, "load_daily", fail_if_called)

    panel, ref, _ = run.load_inputs("futures")

    assert asked == [(FUT_TICKERS, "dev")]
    assert list(ref.columns) == ["nq_ref", "es_ref"]
    assert list(ref["nq_ref"]) == list(panel["nq_close"])
    assert list(ref["es_ref"]) == list(panel["es_close"])
    assert ref.index.equals(panel.index)


def test_report_does_not_crash_when_there_are_no_trades(tmp_path):
    panel = make_panel({})

    paths = run.run_and_report("futures", "dev", panel, make_ref(panel), "made-up", tmp_path, tmp_path / "LOG.md")

    summary = json.loads(paths["summary"].read_text(), parse_constant=no_nan_allowed)
    assert summary["all_trades"]["trade_count"] == 0
