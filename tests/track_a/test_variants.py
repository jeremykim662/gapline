"""Tests for the 11 pre-registered Track A variants, the bar they must clear, and the runner.

No network. Every panel and ledger here is made up, except one test near the
end that re-runs the primary on the saved development prices and compares it
with the committed trade files (it is skipped when those prices are not on
this machine).

The made-up panels work the same way as in test_strategy.py: the first-leg
move is exactly 1 + 1.3 x S&P move - 0.085 x Treasury move, plus +5 or -5
basis points of noise on rows 1 to 250, and nothing after that except the
moves a test plants. "Day 0" is row 251.
"""

import json

import numpy as np
import pandas as pd
import pytest

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.metrics import bootstrap_mean_ci
from quantdesk.backtest.trades import ledger
from quantdesk.config import CONTRACTS, ETF_TICKERS
from quantdesk.track_a import run, variants
from quantdesk.track_a.model import hedge_contracts
from quantdesk.track_a.strategy import Params, exit_reason_at, run_reversion
from quantdesk.track_a.variants import PRIMARY, VARIANTS, clears_bar, params_for, variant_named

FIRST = 251
PRICE_COLUMNS = ["nq_open", "nq_close", "es_open", "es_close", "zn_open", "zn_close"]
PARTS = [
    "a_mean_net_above_zero_in_dollars_and_bp",
    "b_adjusted_interval_above_zero",
    "c_total_net_2x_above_zero",
    "d_best_5pct_at_most_half_of_profit",
    "e_at_least_100_trades",
]


# ---- made-up prices ----


def prices_from_moves(moves_bp: np.ndarray, overnight_bp: np.ndarray, start: float) -> tuple[np.ndarray, np.ndarray]:
    """Turn daily moves into closes, and put each open a little away from the close before it."""
    closes = start * np.exp(np.cumsum(moves_bp) / 10_000)
    opens = np.empty(len(closes))
    opens[0] = start
    opens[1:] = closes[:-1] * np.exp(overnight_bp[1:] / 10_000)
    return opens, closes


def make_panel(planted: dict[int, float], days_after_first: int = 20, day0: str = "2019-04-01") -> pd.DataFrame:
    """A made-up price panel with a known relationship; planted maps a day number to an extra first-leg move."""
    rows = FIRST + 1 + days_after_first
    rng = np.random.default_rng(0)
    es = rng.normal(0, 100, rows)
    zn = rng.normal(0, 30, rows)
    noise = np.zeros(rows)
    noise[1:FIRST] = np.where(np.arange(1, FIRST) % 2 == 0, 5.0, -5.0)
    for day_number, extra in planted.items():
        noise[FIRST + day_number] = extra
    nq = 1 + 1.3 * es - 0.085 * zn + noise
    for moves in (nq, es, zn):
        moves[0] = 0.0

    start = pd.Timestamp(day0) - FIRST * pd.offsets.BDay()
    panel = pd.DataFrame(index=pd.bdate_range(start, periods=rows, name="date"))
    panel["nq_open"], panel["nq_close"] = prices_from_moves(nq, rng.normal(0, 20, rows), 300.0)
    panel["es_open"], panel["es_close"] = prices_from_moves(es, rng.normal(0, 20, rows), 400.0)
    panel["zn_open"], panel["zn_close"] = prices_from_moves(zn, rng.normal(0, 5, rows), 100.0)
    return panel[PRICE_COLUMNS]


def make_ref(panel: pd.DataFrame) -> pd.DataFrame:
    """Made-up index levels for sizing, different on every row."""
    step = np.arange(len(panel))
    return pd.DataFrame({"nq_ref": 2_000.0 + 3 * step, "es_ref": 4_000.0 + 2 * step}, index=panel.index)


def trades_for(name: str, planted: dict[int, float], **panel_options):
    """Run one named variant's settings on a made-up panel."""
    panel = make_panel(planted, **panel_options)
    ref = make_ref(panel)
    trades, counts = run_reversion(panel, ref, params_for(variant_named(name)))
    return panel, ref, trades, counts


def day(panel: pd.DataFrame, number: int) -> pd.Timestamp:
    """The calendar date of day `number`, counting from day 0 = row 251."""
    return panel.index[FIRST + number]


# ---- the variant table reads like the log entry ----


def test_there_are_eleven_variants_named_as_in_the_log():
    names = [f"{variant.code} {variant.name}" for variant in VARIANTS]

    assert names == [
        "V01 w60_p80", "V02 w60_p90", "V03 w60_p95",
        "V04 w120_p80", "V05 w120_p90", "V06 w120_p95",
        "V07 w250_p80", "V08 w250_p95",
        "V09 time1", "V10 time5", "V11 iwm_spy",
    ]


def test_window_and_percentile_variants_change_only_the_window_and_percentile():
    expected = {
        "w60_p80": (60, 80.0), "w60_p90": (60, 90.0), "w60_p95": (60, 95.0),
        "w120_p80": (120, 80.0), "w120_p90": (120, 90.0), "w120_p95": (120, 95.0),
        "w250_p80": (250, 80.0), "w250_p95": (250, 95.0),
    }
    for name, (window, pct) in expected.items():
        assert params_for(variant_named(name)) == Params(window=window, pct=pct)


def test_the_primary_row_uses_the_pre_registered_settings_unchanged():
    assert params_for(PRIMARY) == Params()
    assert variants.PAIRS[PRIMARY.pair].tickers == ETF_TICKERS


def test_time_only_variants_keep_window_250_and_percentile_90():
    for name, bars in [("time1", 1), ("time5", 5)]:
        params = params_for(variant_named(name))
        assert (params.window, params.pct, params.max_bars) == (250, 90.0, bars)
        assert params.first_leg == "MNQ"


def test_russell_variant_changes_only_the_pair():
    assert params_for(variant_named("iwm_spy")) == Params(first_leg="M2K")
    pair = variants.PAIRS["iwm_spy"]
    assert pair.tickers == {"nq": "IWM", "es": "SPY", "zn": "IEF"}
    assert (pair.first_leg, pair.level_ticker) == ("M2K", "^RUT")


def test_micro_russell_contract_is_five_dollars_a_point_with_a_fifty_cent_tick():
    assert CONTRACTS["M2K"] == {"multiplier": 5.0, "tick_value": 0.50}


# ---- V09 and V10: time-only exits ----


def test_time1_exits_at_the_open_two_days_after_the_signal_labelled_time():
    panel, _, trades, _ = trades_for("time1", {0: -100.0})

    assert trades[0].entry_time == day(panel, 1)
    assert trades[0].exit_time == day(panel, 2)
    assert trades[0].exit_reason == "time"
    assert trades[0].meta["bars_held"] == 1


def test_time1_is_still_a_time_exit_when_the_gap_closes_or_doubles_on_the_first_day():
    for first_day_move in [260.0, 60.0, -110.0, -5_000.0]:
        panel, _, trades, _ = trades_for("time1", {0: -100.0, 1: first_day_move})

        assert trades[0].exit_reason == "time"
        assert trades[0].exit_time == day(panel, 2)


def test_time5_exits_at_the_open_six_days_after_the_signal_labelled_time():
    panel, _, trades, _ = trades_for("time5", {0: -100.0})

    assert trades[0].entry_time == day(panel, 1)
    assert trades[0].exit_time == day(panel, 6)
    assert trades[0].exit_reason == "time"
    assert trades[0].meta["bars_held"] == 5


def test_time5_cannot_exit_early_however_far_the_gap_moves():
    # Under the primary's exits each of these would leave on day 1, 2 or 3 at the target or the stop.
    paths = [{1: 260.0}, {1: 60.0}, {1: -110.0}, {2: -5_000.0}, {3: 5_000.0}, {1: -400.0, 2: 900.0, 4: -900.0}]
    for later_moves in paths:
        panel, _, trades, _ = trades_for("time5", {0: -100.0, **later_moves})

        assert trades[0].meta["signal_time"] == day(panel, 0)
        assert trades[0].exit_reason == "time"
        assert trades[0].meta["bars_held"] == 5
        assert trades[0].exit_time == day(panel, 6)


def test_time5_works_for_a_positive_gap_too():
    panel, _, trades, _ = trades_for("time5", {0: 100.0, 1: -260.0})

    assert trades[0].meta["direction"] == -1
    assert trades[0].exit_reason == "time"
    assert trades[0].exit_time == day(panel, 6)


def test_time_only_settings_never_name_a_target_or_a_stop():
    for name in ["time1", "time5"]:
        params = params_for(variant_named(name))
        for gap_left in [-1e12, -100.0, 0.0, 50.0, 200.0, 1e12]:
            for k in range(1, params.max_bars):
                assert exit_reason_at(gap_left, 100.0, k, params) is None
            assert exit_reason_at(gap_left, 100.0, params.max_bars, params) == "time"


def test_a_signal_during_a_time5_trade_is_skipped_and_the_next_one_after_it_trades():
    panel, _, trades, counts = trades_for("time5", {0: -100.0, 1: 260.0, 6: -100.0})

    assert len(trades) == 2
    assert counts["signals_skipped_in_position"] == 1
    assert trades[1].meta["signal_time"] == day(panel, 6)


# ---- V01 to V08: shorter windows ----


def test_a_shorter_window_can_signal_from_row_window_plus_one():
    # Rows 1 to 250 carry +5/-5 noise, so with a 60-day window there are signals long before row 251.
    panel, _, trades, _ = trades_for("w60_p80", {})

    first_signal_row = panel.index.get_loc(trades[0].meta["signal_time"])
    assert 61 <= first_signal_row < FIRST


def test_no_variant_can_signal_before_its_first_usable_row():
    for variant in VARIANTS:
        params = params_for(variant)
        panel = make_panel({})
        trades, _ = run_reversion(panel, make_ref(panel), params)
        for trade in trades:
            assert panel.index.get_loc(trade.meta["signal_time"]) >= params.window + 1


# ---- V11: the Russell pair ----


def test_hedge_for_the_micro_russell_uses_its_five_dollar_multiplier():
    # round(10 x 1.2 x (2,000 x $5) / (4,000 x $5)) = round(6.0) = 6
    assert hedge_contracts(1.2, 2_000.0, 4_000.0, 10, first_leg="M2K") == 6
    # The same prices with the micro Nasdaq ($2 a point): round(10 x 1.2 x 4,000 / 20,000) = round(2.4) = 2
    assert hedge_contracts(1.2, 2_000.0, 4_000.0, 10) == 2
    assert hedge_contracts(1.2, 2_000.0, 4_000.0, 10, first_leg="MNQ") == 2


def test_russell_trade_is_ten_m2k_against_mes_sized_at_five_dollars_a_point():
    panel, ref, trades, _ = trades_for("iwm_spy", {0: -100.0})

    trade = trades[0]
    m2k, mes = trade.legs
    russell_level = ref["nq_ref"].iloc[FIRST]
    es_level = ref["es_ref"].iloc[FIRST]
    by_hand = max(1, round(10 * trade.meta["b1"] * (russell_level * 5.0) / (es_level * 5.0)))
    assert (m2k.symbol, m2k.contracts, m2k.multiplier) == ("M2K", 10, 5.0)
    assert (mes.symbol, mes.contracts, mes.multiplier) == ("MES", -by_hand, 5.0)
    assert trade.meta["hedge"] == by_hand
    assert trade.meta["nq_notional"] == pytest.approx(10 * 5.0 * russell_level, rel=1e-12)


def test_russell_trade_profit_is_the_level_times_the_open_to_open_return():
    panel, ref, trades, _ = trades_for("iwm_spy", {0: -100.0})

    trade = trades[0]
    entry_row, exit_row = FIRST + 1, FIRST + 6
    first_return = panel["nq_open"].iloc[exit_row] / panel["nq_open"].iloc[entry_row] - 1
    es_return = panel["es_open"].iloc[exit_row] / panel["es_open"].iloc[entry_row] - 1
    by_hand = (
        10 * 5.0 * ref["nq_ref"].iloc[FIRST] * first_return
        - trade.meta["hedge"] * 5.0 * ref["es_ref"].iloc[FIRST] * es_return
    )
    assert trade.gross == pytest.approx(by_hand)


def test_russell_trade_costs_a_dollar_plus_one_tick_per_contract_per_side():
    _, _, trades, _ = trades_for("iwm_spy", {0: -100.0})

    hedge = trades[0].meta["hedge"]
    # M2K: $1.00 + $0.50 tick. MES: $1.00 + $1.25 tick. Two sides each.
    by_hand = 2 * (10 * 1.50 + hedge * 2.25)
    assert CostModel(multiple=1.0).trade_cost(trades[0]) == pytest.approx(by_hand)
    assert CostModel(multiple=2.0).trade_cost(trades[0]) == pytest.approx(2 * by_hand)


def made_up_week_panel() -> pd.DataFrame:
    """A five-day price panel (1 to 5 April 2019) with a different number in every cell."""
    dates = pd.bdate_range("2019-04-01", "2019-04-05", name="date")
    return pd.DataFrame(np.arange(1.0, 31.0).reshape(5, 6), index=dates, columns=PRICE_COLUMNS)


class FakeLoader:
    """Stands in for the price loader: remembers what was asked for and hands back made-up data."""

    def __init__(self):
        self.panels_asked = []
        self.series_asked = []

    def load_panel(self, tickers, period="dev"):
        self.panels_asked.append((tickers, period))
        return made_up_week_panel()

    def load_daily(self, ticker, period="dev"):
        """Level bars on 1, 4 and 5 April 2019; none on the 2nd or 3rd."""
        self.series_asked.append((ticker, period))
        dates = pd.DatetimeIndex(pd.to_datetime(["2019-04-01", "2019-04-04", "2019-04-05"]), name="date")
        closes = {"^RUT": [1500.0, 1530.0, 1540.0], "NQ=F": [7000.0, 7300.0, 7400.0], "ES=F": [2800.0, 2830.0, 2840.0]}
        return pd.DataFrame({"open": [1.0, 1.0, 1.0], "close": closes[ticker]}, index=dates)


def use_fake_loader(monkeypatch) -> FakeLoader:
    """Swap the real price loader for a FakeLoader everywhere the variants code reaches it."""
    loader = FakeLoader()
    monkeypatch.setattr(variants, "load_panel", loader.load_panel)
    monkeypatch.setattr(run, "load_daily", loader.load_daily)
    return loader


def test_russell_inputs_come_from_iwm_spy_ief_and_are_sized_from_rut_and_es_futures(monkeypatch):
    loader = use_fake_loader(monkeypatch)

    panel, ref = variants.inputs_for(variant_named("iwm_spy"))

    assert loader.panels_asked == [({"nq": "IWM", "es": "SPY", "zn": "IEF"}, "dev")]
    assert loader.series_asked == [("^RUT", "dev"), ("ES=F", "dev")]
    assert ref.index.equals(panel.index)
    # 2 and 3 April have no level bar: they get the close of the 1st, never the later one of the 4th.
    assert list(ref["nq_ref"]) == [1500.0, 1500.0, 1500.0, 1530.0, 1540.0]
    assert list(ref["es_ref"]) == [2800.0, 2800.0, 2800.0, 2830.0, 2840.0]


def test_every_other_variant_uses_the_primarys_prices_and_sizing(monkeypatch):
    for variant in [PRIMARY] + [v for v in VARIANTS if v.name != "iwm_spy"]:
        loader = use_fake_loader(monkeypatch)

        _, ref = variants.inputs_for(variant)

        assert loader.panels_asked == [(ETF_TICKERS, "dev")]
        assert loader.series_asked == [("NQ=F", "dev"), ("ES=F", "dev")]
        assert list(ref["nq_ref"]) == [7000.0, 7000.0, 7000.0, 7300.0, 7400.0]


# ---- the bar ----


def bar_ledgers(net_1x: list[float], net_2x: list[float], notional: list[float]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Two made-up ledgers (1x and 2x costs) holding only the columns the bar reads."""
    one = pd.DataFrame({"net": pd.Series(net_1x, dtype=float), "nq_notional": pd.Series(notional, dtype=float)})
    two = pd.DataFrame({"net": pd.Series(net_2x, dtype=float), "nq_notional": pd.Series(notional, dtype=float)})
    return one, two


def good_ledgers(trades: int = 120) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Steady winners: every trade makes $100 to $219 at 1x costs and $50 less at 2x."""
    net = [100.0 + i for i in range(trades)]
    return bar_ledgers(net, [value - 50.0 for value in net], [100_000.0] * trades)


def failed_parts(bar: dict) -> list[str]:
    """The letters of the parts of the bar that did not pass."""
    return [name[0] for name in PARTS if bar["parts"][name]["passed"] is not True]


def quick_bar(ledgers: tuple[pd.DataFrame, pd.DataFrame]) -> dict:
    """The bar with fewer resamples, so the tests stay fast. The ledgers are built with wide margins."""
    return clears_bar(*ledgers, n_boot=2_000)


def test_the_bar_is_set_for_twelve_tries_as_logged():
    assert variants.BAR_TRIES == 12
    assert variants.BAR_LEVEL == pytest.approx(1 - 0.05 / 12)
    assert variants.BAR_RESAMPLES == 100_000
    assert variants.BAR_SEED == 0
    assert variants.MAX_CANDIDATES == 3


def test_a_ledger_built_to_pass_all_five_parts_clears_the_bar():
    bar = quick_bar(good_ledgers())

    assert list(bar["parts"]) == PARTS
    assert failed_parts(bar) == []
    assert bar["cleared"] is True


def test_part_a_alone_fails_when_dollars_are_positive_but_basis_points_are_not():
    # 100 big trades win $200 on $400,000 (+5 bp); 20 small ones lose $50 on $10,000 (-500 bp).
    net = [200.0] * 100 + [-50.0] * 20
    notional = [400_000.0] * 100 + [10_000.0] * 20
    bar = quick_bar(bar_ledgers(net, [value - 20.0 for value in net], notional))

    part = bar["parts"][PARTS[0]]
    assert part["value"]["dollars"] > 0
    assert part["value"]["bp"] < 0
    assert failed_parts(bar) == ["a"]
    assert bar["cleared"] is False


def test_part_a_fails_when_basis_points_are_positive_but_dollars_are_not():
    # The mirror case: 100 small trades win $50 on $10,000 (+50 bp); 20 big ones lose $300 on $400,000 (-7.5 bp).
    net = [50.0] * 100 + [-300.0] * 20
    notional = [10_000.0] * 100 + [400_000.0] * 20
    bar = quick_bar(bar_ledgers(net, net, notional))

    part = bar["parts"][PARTS[0]]
    assert part["value"]["dollars"] < 0
    assert part["value"]["bp"] > 0
    assert part["passed"] is False
    assert bar["cleared"] is False


def test_part_b_alone_fails_when_the_adjusted_interval_reaches_below_zero():
    # Wins of $600 and losses of $400 taking turns: the average is +$100 but far from certain.
    net = [600.0, -400.0] * 60
    bar = quick_bar(bar_ledgers(net, [value - 30.0 for value in net], [100_000.0] * 120))

    low, high = bar["parts"][PARTS[1]]["value"]
    assert low < 0 < high
    assert failed_parts(bar) == ["b"]
    assert bar["cleared"] is False


def test_part_c_alone_fails_when_the_profit_is_gone_at_twice_the_costs():
    net = [100.0 + i for i in range(120)]
    bar = quick_bar(bar_ledgers(net, [value - 300.0 for value in net], [100_000.0] * 120))

    assert bar["parts"][PARTS[2]]["value"] == pytest.approx(sum(net) - 300.0 * 120)
    assert failed_parts(bar) == ["c"]
    assert bar["cleared"] is False


def test_part_d_alone_fails_when_one_trade_holds_most_of_the_profit():
    net = [10.0] * 119 + [5_000.0]
    bar = quick_bar(bar_ledgers(net, [value - 5.0 for value in net], [100_000.0] * 120))

    assert bar["parts"][PARTS[3]]["value"] == pytest.approx((5_000.0 + 50.0) / (1_190.0 + 5_000.0))
    assert failed_parts(bar) == ["d"]
    assert bar["cleared"] is False


def test_part_e_alone_fails_with_ninety_nine_trades():
    bar = quick_bar(good_ledgers(trades=99))

    assert bar["parts"][PARTS[4]]["value"] == 99
    assert failed_parts(bar) == ["e"]
    assert bar["cleared"] is False


def test_exactly_one_hundred_trades_passes_part_e():
    bar = quick_bar(good_ledgers(trades=100))

    assert bar["parts"][PARTS[4]]["passed"] is True


def test_an_empty_ledger_fails_every_part_without_crashing():
    empty = ledger([], CostModel())

    bar = clears_bar(empty, empty, n_boot=2_000)

    assert failed_parts(bar) == ["a", "b", "c", "d", "e"]
    assert bar["cleared"] is False
    assert bar["adjusted_interval_dollars"] == [None, None]
    assert bar["adjusted_interval_bp"] == [None, None]


def test_a_losing_ledger_fails_part_d_because_there_is_no_profit_to_share_out():
    net = [-100.0 - i for i in range(120)]
    bar = quick_bar(bar_ledgers(net, net, [100_000.0] * 120))

    assert bar["parts"][PARTS[3]]["value"] is None
    assert bar["parts"][PARTS[3]]["passed"] is False
    assert failed_parts(bar) == ["a", "b", "c", "d"]


def test_the_adjusted_interval_is_the_percentile_bootstrap_at_the_twelve_try_level():
    net = [600.0, -400.0, 250.0] * 40
    notional = [100_000.0, 50_000.0, 200_000.0] * 40
    one, two = bar_ledgers(net, net, notional)

    bar = clears_bar(one, two, n_boot=3_000)

    by_hand_dollars = bootstrap_mean_ci(one["net"], n_boot=3_000, ci=1 - 0.05 / 12, seed=0)
    by_hand_bp = bootstrap_mean_ci(one["net"] / one["nq_notional"] * 10_000, n_boot=3_000, ci=1 - 0.05 / 12, seed=0)
    assert bar["adjusted_interval_dollars"] == pytest.approx(list(by_hand_dollars))
    assert bar["adjusted_interval_bp"] == pytest.approx(list(by_hand_bp))
    assert bar["parts"][PARTS[1]]["value"] == pytest.approx(list(by_hand_dollars))


def test_the_adjusted_interval_is_wider_than_the_ordinary_95_percent_one():
    one, two = bar_ledgers([600.0, -400.0] * 60, [600.0, -400.0] * 60, [100_000.0] * 120)

    bar = clears_bar(one, two, n_boot=3_000)

    low_95, high_95 = bootstrap_mean_ci(one["net"], n_boot=3_000, ci=0.95, seed=0)
    low, high = bar["adjusted_interval_dollars"]
    assert low < low_95 and high > high_95


def test_the_bar_uses_one_hundred_thousand_resamples_unless_told_otherwise():
    one, two = good_ledgers()

    bar = clears_bar(one, two)

    assert bar["resamples"] == 100_000
    assert bar["adjusted_interval_dollars"] == pytest.approx(
        list(bootstrap_mean_ci(one["net"], n_boot=100_000, ci=1 - 0.05 / 12, seed=0))
    )


# ---- ranking the candidates ----


def made_up_row(name: str, cleared: bool, low_bp: float) -> dict:
    """A summary row holding only what the ranking reads."""
    return {"name": name, "cleared": cleared, "adjusted_interval_low_bp": low_bp}


def test_candidates_are_ranked_by_the_low_end_of_the_adjusted_interval_in_basis_points():
    rows = [made_up_row("one", True, 2.0), made_up_row("two", True, 9.0), made_up_row("three", False, 50.0), made_up_row("four", True, 5.0)]

    assert variants.rank_candidates(rows) == ["two", "four", "one"]


def test_at_most_three_candidates_go_forward():
    rows = [made_up_row(f"v{i}", True, float(i)) for i in range(6)]

    assert variants.rank_candidates(rows) == ["v5", "v4", "v3"]


def test_no_candidates_when_nothing_clears_the_bar():
    assert variants.rank_candidates([made_up_row("one", False, 3.0)]) == []


def test_the_primary_is_never_ranked_as_a_variant_candidate():
    rows = [made_up_row("primary", True, 99.0), made_up_row("one", True, 1.0)]

    assert variants.rank_candidates(rows) == ["one"]


# ---- the runner, on made-up prices ----


def made_up_inputs(variant):
    """Stands in for inputs_for: every variant gets the same made-up panel with a few planted days."""
    panel = make_panel({0: -100.0, 1: 60.0, 3: 100.0, 12: -100.0}, days_after_first=25)
    return panel, make_ref(panel)


@pytest.fixture
def quick_runner(monkeypatch):
    """Make run_all use made-up prices, skip the check against the committed files, and resample less."""
    monkeypatch.setattr(variants, "inputs_for", made_up_inputs)
    monkeypatch.setattr(variants, "check_primary_unmoved", lambda: {"etf": 0, "futures": 0})
    monkeypatch.setattr(variants, "BAR_RESAMPLES", 500)


def no_nan_allowed(text: str):
    """json.loads calls this if the file holds NaN or Infinity, which strict JSON does not allow."""
    raise AssertionError(f"summary holds {text}, which is not valid JSON")


def test_one_run_writes_a_ledger_per_variant_a_summary_a_table_a_chart_and_one_log_entry(tmp_path, quick_runner):
    log_path = tmp_path / "LOG.md"

    paths = variants.run_all(out_dir=tmp_path / "variants", log_path=log_path)

    for variant in VARIANTS:
        assert (tmp_path / "variants" / f"dev_{variant.name}_trades.csv").exists()
    assert not (tmp_path / "variants" / "dev_primary_trades.csv").exists()
    for name in ["summary", "table", "chart"]:
        assert paths[name].exists()
    assert paths["summary"].name == "variants_summary.json"
    assert paths["table"].name == "variants_table.csv"
    assert paths["chart"].name == "variants_mean_bp.png"

    log_text = log_path.read_text()
    assert log_text.count("\n## ") == 1
    assert "development data" in log_text
    assert "- **Skeptic's verdict:** pending" in log_text
    for variant in [PRIMARY] + VARIANTS:
        assert variant.name in log_text


def test_the_table_has_the_primary_first_and_then_the_eleven_variants(tmp_path, quick_runner):
    paths = variants.run_all(out_dir=tmp_path / "variants", log_path=tmp_path / "LOG.md")

    table = pd.read_csv(paths["table"])
    assert list(table["name"]) == ["primary"] + [variant.name for variant in VARIANTS]
    for column in [
        "code", "trades", "trades_per_year", "exits_target", "exits_stop", "exits_time",
        "mean_net_1x", "total_net_1x", "mean_net_2x", "total_net_2x", "mean_net_bp_1x", "mean_net_bp_2x",
        "adjusted_interval_low", "adjusted_interval_high", "adjusted_interval_low_bp", "adjusted_interval_high_bp",
        "bar_a", "bar_b", "bar_c", "bar_d", "bar_e", "cleared",
        "total_net_1x_before_2019_05_01", "total_net_1x_from_2019_05_01",
        "total_net_2x_before_2019_05_01", "total_net_2x_from_2019_05_01",
    ]:
        assert column in table.columns, column
    assert not table["cleared"].any()  # three or four made-up trades can never reach 100


def test_table_numbers_match_each_variants_own_ledger(tmp_path, quick_runner):
    paths = variants.run_all(out_dir=tmp_path / "variants", log_path=tmp_path / "LOG.md")

    table = pd.read_csv(paths["table"]).set_index("name")
    for variant in VARIANTS:
        trades = pd.read_csv(tmp_path / "variants" / f"dev_{variant.name}_trades.csv")
        row = table.loc[variant.name]
        assert row["trades"] == len(trades)
        assert row["total_net_1x"] == pytest.approx(trades["net_1x"].sum())
        assert row["total_net_2x"] == pytest.approx(trades["net_2x"].sum())
        assert row["mean_net_bp_1x"] == pytest.approx((trades["net_1x"] / trades["nq_notional"] * 10_000).mean())
        assert row["exits_target"] + row["exits_stop"] + row["exits_time"] == len(trades)
    assert table.loc["time5", "exits_time"] == table.loc["time5", "trades"]
    assert table.loc["time1", "exits_time"] == table.loc["time1", "trades"]


def test_the_summary_is_strict_json_with_twelve_rows_and_the_candidates(tmp_path, quick_runner):
    paths = variants.run_all(out_dir=tmp_path / "variants", log_path=tmp_path / "LOG.md")

    summary = json.loads(paths["summary"].read_text(), parse_constant=no_nan_allowed)
    assert [row["name"] for row in summary["rows"]] == ["primary"] + [variant.name for variant in VARIANTS]
    assert summary["candidates"] == []
    assert summary["bar"]["level"] == pytest.approx(1 - 0.05 / 12)
    assert summary["rerun_reason"] is None
    for row in summary["rows"]:
        assert set(row["bar"]["parts"]) == set(PARTS)


def test_a_second_run_is_refused_unless_a_reason_is_given(tmp_path, quick_runner):
    out_dir, log_path = tmp_path / "variants", tmp_path / "LOG.md"
    variants.run_all(out_dir=out_dir, log_path=log_path)

    with pytest.raises(SystemExit) as stopped:
        variants.run_all(out_dir=out_dir, log_path=log_path)

    assert "--rerun" in str(stopped.value)
    assert log_path.read_text().count("\n## ") == 1


def test_a_rerun_with_a_reason_writes_the_reason_into_its_log_entry(tmp_path, quick_runner):
    out_dir, log_path = tmp_path / "variants", tmp_path / "LOG.md"
    variants.run_all(out_dir=out_dir, log_path=log_path)

    variants.run_all(out_dir=out_dir, log_path=log_path, rerun_reason="the first run crashed while drawing the chart")

    log_text = log_path.read_text()
    assert log_text.count("\n## ") == 2
    assert "the first run crashed while drawing the chart" in log_text
    summary = json.loads((out_dir / "variants_summary.json").read_text())
    assert summary["rerun_reason"] == "the first run crashed while drawing the chart"


def test_nothing_is_written_if_the_primary_no_longer_matches_the_committed_files(tmp_path, monkeypatch):
    def primary_has_moved():
        raise AssertionError("the primary's trades differ from the committed file")

    monkeypatch.setattr(variants, "inputs_for", made_up_inputs)
    monkeypatch.setattr(variants, "check_primary_unmoved", primary_has_moved)

    with pytest.raises(AssertionError):
        variants.run_all(out_dir=tmp_path / "variants", log_path=tmp_path / "LOG.md")

    assert not (tmp_path / "variants").exists()
    assert not (tmp_path / "LOG.md").exists()


def test_totals_are_split_by_entry_date_at_the_first_of_may_2019():
    table = pd.DataFrame(
        {
            "entry_time": pd.to_datetime(["2019-04-29", "2019-04-30", "2019-05-01", "2019-05-02"]),
            "net_1x": [1.0, 10.0, 100.0, 1000.0],
            "net_2x": [2.0, 20.0, 200.0, 2000.0],
        }
    )

    split = variants.split_at_micro_launch(table)

    assert split == {
        "total_net_1x_before_2019_05_01": 11.0,
        "total_net_1x_from_2019_05_01": 1100.0,
        "total_net_2x_before_2019_05_01": 22.0,
        "total_net_2x_from_2019_05_01": 2200.0,
    }


# ---- the primary must not move (uses the saved development prices) ----


def saved_prices_are_here() -> bool:
    """True when this machine has the development price files and the committed trade files."""
    from quantdesk.config import FUT_TICKERS
    from quantdesk.data.prices import cache_path

    tickers = list(ETF_TICKERS.values()) + list(FUT_TICKERS.values())
    files = [cache_path(ticker, "dev") for ticker in tickers]
    files += [run.OUT_DIR / "dev_etf_trades.csv", run.OUT_DIR / "dev_futures_trades.csv"]
    return all(path.exists() for path in files)


@pytest.mark.skipif(not saved_prices_are_here(), reason="the development price files are not on this machine")
def test_the_generalised_code_reproduces_the_committed_primary_trades_row_for_row():
    # Read-only: nothing is written and the research log is not touched.
    rows = variants.check_primary_unmoved()

    assert rows["etf"] == len(pd.read_csv(run.OUT_DIR / "dev_etf_trades.csv"))
    assert rows["futures"] == len(pd.read_csv(run.OUT_DIR / "dev_futures_trades.csv"))
    assert rows["etf"] > 0 and rows["futures"] > 0


def test_the_primary_check_notices_a_changed_trade(monkeypatch, tmp_path):
    panel, ref = made_up_inputs(PRIMARY)
    table = variants.table_for(PRIMARY, panel, ref)["table"]
    monkeypatch.setattr(variants, "PRIMARY_DIR", tmp_path)
    table.to_csv(tmp_path / "dev_etf_trades.csv", index=False)

    same = variants.assert_same_as_committed(table, "etf")
    changed = table.copy()
    changed.loc[changed.index[0], "gross"] += 0.01

    assert same == len(table)
    with pytest.raises(AssertionError):
        variants.assert_same_as_committed(changed, "etf")
    with pytest.raises(AssertionError):
        variants.assert_same_as_committed(table.iloc[:-1], "etf")
