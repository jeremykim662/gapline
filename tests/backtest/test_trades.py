from datetime import date

import pandas as pd
import pytest

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.trades import Leg, Trade, ledger
from quantdesk.backtest.validate_spy import (
    buy_and_hold_return,
    buy_and_hold_trade,
    run_check,
    trade_return,
)

BASE_COLUMNS = ["entry_time", "exit_time", "exit_reason", "gross", "cost", "net"]


def spread_trade(meta=None):
    """A 10 MNQ long / 19 MES short trade: +200 on the long leg, -95 on the short leg."""
    legs = [
        Leg("MNQ", 10, 20000.0, 20010.0, 2.0),
        Leg("MES", -19, 5000.0, 5001.0, 5.0),
    ]
    return Trade(pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-03"), legs, "target", meta or {})


# --- Leg and Trade ---


def test_long_leg_pnl():
    assert Leg("MNQ", 10, 20000, 20010, 2.0).pnl == 200.0


def test_short_leg_makes_money_when_price_falls():
    assert Leg("MES", -19, 5000.0, 4990.0, 5.0).pnl == 950.0


def test_short_leg_loses_money_when_price_rises():
    assert Leg("MES", -19, 5000.0, 5001.0, 5.0).pnl == -95.0


def test_trade_gross_is_the_sum_of_its_legs():
    assert spread_trade().gross == pytest.approx(105.0)


def test_trade_with_no_legs_has_zero_gross():
    assert Trade("a", "b", [], "target", {}).gross == 0.0


def test_meta_can_be_left_out_and_is_not_shared_between_trades():
    first = Trade("a", "b", [], "target")
    second = Trade("a", "b", [], "target")
    first.meta["z"] = 2.5
    assert second.meta == {}


# --- ledger ---


def test_ledger_has_one_row_per_trade_with_gross_cost_and_net():
    frame = ledger([spread_trade(), spread_trade()], CostModel())
    assert len(frame) == 2
    assert list(frame.columns) == BASE_COLUMNS
    row = frame.iloc[0]
    assert row["entry_time"] == pd.Timestamp("2020-01-02")
    assert row["exit_time"] == pd.Timestamp("2020-01-03")
    assert row["exit_reason"] == "target"
    assert row["gross"] == pytest.approx(105.0)
    assert row["cost"] == pytest.approx(115.50)
    assert row["net"] == pytest.approx(-10.50)


def test_ledger_uses_the_cost_multiple():
    frame = ledger([spread_trade()], CostModel(multiple=2.0))
    assert frame.loc[0, "cost"] == pytest.approx(231.00)
    assert frame.loc[0, "net"] == pytest.approx(105.0 - 231.00)


def test_ledger_adds_one_column_per_meta_key():
    frame = ledger([spread_trade({"z_score": 2.1, "hedge_ratio": 1.9})], CostModel())
    assert list(frame.columns) == BASE_COLUMNS + ["z_score", "hedge_ratio"]
    assert frame.loc[0, "z_score"] == pytest.approx(2.1)
    assert frame.loc[0, "hedge_ratio"] == pytest.approx(1.9)


def test_ledger_leaves_a_gap_when_a_trade_lacks_a_meta_key():
    frame = ledger([spread_trade({"z_score": 2.1}), spread_trade({})], CostModel())
    assert frame.loc[0, "z_score"] == pytest.approx(2.1)
    assert pd.isna(frame.loc[1, "z_score"])


def test_empty_ledger_still_has_the_base_columns():
    frame = ledger([], CostModel())
    assert len(frame) == 0
    assert list(frame.columns) == BASE_COLUMNS


def test_meta_key_that_clashes_with_a_ledger_column_is_refused():
    with pytest.raises(ValueError, match="net"):
        ledger([spread_trade({"net": 999.0})], CostModel())


# --- buy-and-hold SPY check (pure parts, no price loader) ---


def fake_close():
    """Five made-up daily closing prices inside the development period."""
    days = pd.to_datetime(["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"])
    return pd.Series([300.0, 303.0, 297.0, 310.0, 315.0], index=days, name="close")


def test_buy_and_hold_trade_goes_from_first_close_to_last_close():
    trade = buy_and_hold_trade(fake_close())
    assert trade.entry_time == pd.Timestamp("2020-01-02")
    assert trade.exit_time == pd.Timestamp("2020-01-08")
    assert trade.exit_reason == "end of data"
    assert len(trade.legs) == 1
    leg = trade.legs[0]
    assert (leg.symbol, leg.contracts, leg.multiplier) == ("SPY", 1, 1.0)
    assert (leg.entry_price, leg.exit_price) == (300.0, 315.0)
    assert trade.gross == pytest.approx(15.0)


def test_trade_return_is_gross_over_the_money_put_in():
    assert trade_return(buy_and_hold_trade(fake_close())) == pytest.approx(0.05)


def test_buy_and_hold_return_matches_last_close_over_first_close():
    close = fake_close()
    expected = close.iloc[-1] / close.iloc[0] - 1
    assert abs(buy_and_hold_return(close) - expected) < 1e-9


def test_buy_and_hold_needs_at_least_two_prices():
    with pytest.raises(ValueError, match="two"):
        buy_and_hold_trade(fake_close().iloc[:1])


def test_run_check_writes_the_log_entry_and_the_chart(tmp_path):
    log = tmp_path / "LOG.md"
    log.write_text("# Research log\n", encoding="utf-8")
    chart = tmp_path / "toolkit" / "spy_buy_hold.png"

    result = run_check(fake_close(), log_path=log, chart_path=chart, today=date(2026, 12, 17))

    assert result == pytest.approx(0.05)
    text = log.read_text(encoding="utf-8")
    assert text.startswith("# Research log\n")
    assert "## 2026-12-17: Toolkit check: buy-and-hold SPY" in text
    assert "2020-01-02" in text and "2020-01-08" in text
    assert "+5.00%" in text
    assert chart.exists() and chart.stat().st_size > 0


def test_run_check_refuses_prices_from_the_holdout_period(tmp_path):
    days = pd.to_datetime(["2023-12-28", "2023-12-29", "2024-01-02"])
    close = pd.Series([470.0, 475.0, 472.0], index=days)
    log = tmp_path / "LOG.md"
    chart = tmp_path / "spy.png"

    with pytest.raises(ValueError, match="holdout"):
        run_check(close, log_path=log, chart_path=chart)

    assert not log.exists()
    assert not chart.exists()
