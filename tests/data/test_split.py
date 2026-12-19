"""Tests for the development/holdout lock. All data here is made up."""

import pandas as pd
import pytest

from quantdesk.config import UNLOCK_VALUE, UNLOCK_VARIABLE
from quantdesk.data.split import HoldoutLocked, restrict


def fake_prices() -> pd.DataFrame:
    """Four made-up rows: two before the split date and two after it."""
    dates = pd.to_datetime(["2023-12-28", "2023-12-29", "2024-01-02", "2024-01-03"])
    return pd.DataFrame({"close": [1.0, 2.0, 3.0, 4.0]}, index=dates)


def test_dev_has_no_row_after_the_split_date(monkeypatch):
    monkeypatch.delenv(UNLOCK_VARIABLE, raising=False)
    dev = restrict(fake_prices(), "dev")
    assert len(dev) == 2
    assert dev.index.max() <= pd.Timestamp("2023-12-31")


def test_dev_keeps_the_last_development_day():
    dates = pd.to_datetime(["2023-12-31", "2024-01-01"])
    df = pd.DataFrame({"close": [1.0, 2.0]}, index=dates)
    dev = restrict(df, "dev")
    assert list(dev.index) == [pd.Timestamp("2023-12-31")]


def test_dev_still_hides_holdout_when_unlocked(monkeypatch):
    monkeypatch.setenv(UNLOCK_VARIABLE, UNLOCK_VALUE)
    assert len(restrict(fake_prices(), "dev")) == 2


def test_all_is_locked_without_the_variable(monkeypatch):
    monkeypatch.delenv(UNLOCK_VARIABLE, raising=False)
    with pytest.raises(HoldoutLocked):
        restrict(fake_prices(), "all")


def test_all_is_locked_with_the_wrong_words(monkeypatch):
    monkeypatch.setenv(UNLOCK_VARIABLE, "yes")
    with pytest.raises(HoldoutLocked):
        restrict(fake_prices(), "all")


def test_all_returns_every_row_with_the_variable(monkeypatch):
    monkeypatch.setenv(UNLOCK_VARIABLE, UNLOCK_VALUE)
    assert len(restrict(fake_prices(), "all")) == 4


def test_unknown_period_is_an_error(monkeypatch):
    monkeypatch.setenv(UNLOCK_VARIABLE, UNLOCK_VALUE)
    with pytest.raises(ValueError):
        restrict(fake_prices(), "holdout")
