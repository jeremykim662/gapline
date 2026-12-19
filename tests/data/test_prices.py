"""Tests for the price loader. Nothing here touches the network or the real data folder."""

import pandas as pd
import pytest

from quantdesk.config import DEV_END, HOLDOUT_START, UNLOCK_VALUE, UNLOCK_VARIABLE
from quantdesk.data import prices
from quantdesk.data.split import HoldoutLocked


@pytest.fixture(autouse=True)
def safe_folders(tmp_path, monkeypatch):
    """Point the cache at a throwaway folder and make sure the holdout is locked."""
    monkeypatch.setattr(prices, "DATA_DIR", tmp_path)
    monkeypatch.delenv(UNLOCK_VARIABLE, raising=False)


def yahoo_style(dates: list[str], closes: list[float]) -> pd.DataFrame:
    """Build a made-up frame shaped like a Yahoo download (capital letters, New York times)."""
    index = pd.DatetimeIndex(pd.to_datetime(dates), name="Date").tz_localize("America/New_York")
    return pd.DataFrame(
        {
            "Open": closes,
            "High": [c + 1 for c in closes],
            "Low": [c - 0.5 if c == c else c for c in closes],
            "Close": closes,
            "Volume": [1000] * len(closes),
            "Dividends": [0.0] * len(closes),
        },
        index=index,
    )


class FakeFetcher:
    """Stands in for Yahoo: hands back made-up frames and remembers who asked."""

    def __init__(self, frames: dict[str, pd.DataFrame]):
        self.frames = frames
        self.calls = []

    def __call__(self, ticker: str) -> pd.DataFrame:
        self.calls.append(ticker)
        return self.frames[ticker]


def broken_fetcher(ticker: str) -> pd.DataFrame:
    """A fetcher that always fails, like Yahoo being down."""
    raise ConnectionError("no internet")


# ---------- clean ----------


def test_clean_drops_a_zero_row_and_a_nan_row():
    raw = yahoo_style(
        ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"],
        [10.0, 0.0, float("nan"), 11.0],
    )
    cleaned, dropped = prices.clean(raw)
    assert dropped == 2
    assert list(cleaned.index) == [pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-07")]


def test_clean_drops_a_negative_price():
    raw = yahoo_style(["2020-01-02", "2020-01-03"], [10.0, -5.0])
    cleaned, dropped = prices.clean(raw)
    assert dropped == 1
    assert len(cleaned) == 1


def test_clean_gives_plain_lower_case_columns_and_a_date_index():
    raw = yahoo_style(["2020-01-03", "2020-01-02"], [11.0, 10.0])
    cleaned, dropped = prices.clean(raw)
    assert dropped == 0
    assert list(cleaned.columns) == ["open", "high", "low", "close", "volume"]
    assert cleaned.index.name == "date"
    assert cleaned.index.tz is None
    assert list(cleaned.index) == [pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-03")]


def test_clean_keeps_one_row_per_date():
    raw = yahoo_style(["2020-01-02", "2020-01-02", "2020-01-03"], [10.0, 10.5, 11.0])
    cleaned, dropped = prices.clean(raw)
    assert dropped == 1
    assert cleaned.index.is_unique
    assert cleaned.loc["2020-01-02", "close"] == 10.5


def test_clean_twice_changes_nothing():
    raw = yahoo_style(["2020-01-02", "2020-01-03"], [10.0, 11.0])
    once, _ = prices.clean(raw)
    twice, dropped = prices.clean(once)
    assert dropped == 0
    pd.testing.assert_frame_equal(once, twice)


# ---------- load_daily ----------


def test_load_daily_uses_the_cache_on_the_second_call(tmp_path):
    fetcher = FakeFetcher({"ES=F": yahoo_style(["2020-01-02", "2020-01-03"], [10.0, 11.0])})
    first = prices.load_daily("ES=F", fetcher=fetcher)
    second = prices.load_daily("ES=F", fetcher=fetcher)
    assert fetcher.calls == ["ES=F"]
    assert (tmp_path / "raw" / "ES_F_1d_dev.csv").exists()
    pd.testing.assert_frame_equal(first, second)


def test_load_daily_refresh_asks_again():
    fetcher = FakeFetcher({"SPY": yahoo_style(["2020-01-02"], [10.0])})
    prices.load_daily("SPY", fetcher=fetcher)
    prices.load_daily("SPY", refresh=True, fetcher=fetcher)
    assert fetcher.calls == ["SPY", "SPY"]


def test_load_daily_hides_the_holdout():
    fetcher = FakeFetcher({"SPY": yahoo_style(["2023-12-29", "2024-01-02"], [10.0, 11.0])})
    dev = prices.load_daily("SPY", fetcher=fetcher)
    assert list(dev.index) == [pd.Timestamp("2023-12-29")]


def test_load_daily_all_is_locked():
    fetcher = FakeFetcher({"SPY": yahoo_style(["2023-12-29", "2024-01-02"], [10.0, 11.0])})
    with pytest.raises(HoldoutLocked):
        prices.load_daily("SPY", period="all", fetcher=fetcher)


def test_load_daily_drops_bad_rows():
    fetcher = FakeFetcher({"SPY": yahoo_style(["2020-01-02", "2020-01-03"], [10.0, 0.0])})
    assert len(prices.load_daily("SPY", fetcher=fetcher)) == 1


def test_failed_download_with_no_cache_names_the_ticker():
    with pytest.raises(prices.PriceDownloadError, match="NQ=F"):
        prices.load_daily("NQ=F", fetcher=broken_fetcher)


def test_empty_download_is_an_error_and_is_not_cached(tmp_path):
    fetcher = FakeFetcher({"QQQ": pd.DataFrame()})
    with pytest.raises(prices.PriceDownloadError, match="QQQ"):
        prices.load_daily("QQQ", fetcher=fetcher)
    assert not (tmp_path / "raw").exists() or list((tmp_path / "raw").iterdir()) == []


def test_failed_refresh_leaves_the_old_cache_alone():
    good = FakeFetcher({"SPY": yahoo_style(["2020-01-02"], [10.0])})
    prices.load_daily("SPY", fetcher=good)
    with pytest.raises(prices.PriceDownloadError, match="SPY"):
        prices.load_daily("SPY", refresh=True, fetcher=broken_fetcher)
    assert len(prices.load_daily("SPY", fetcher=broken_fetcher)) == 1


# ---------- the cache keeps locked rows in a file of their own ----------


def across_the_split() -> pd.DataFrame:
    """A made-up download with two development days and two locked days."""
    return yahoo_style(["2023-12-28", "2023-12-29", "2024-01-02", "2024-01-03"], [10.0, 11.0, 12.0, 13.0])


def dates_in_file(path) -> list[str]:
    """The date at the start of every data line of a cache file, as text like 2023-12-29."""
    lines = path.read_text().splitlines()[1:]
    return [line[:10] for line in lines]


def block_the_file(path) -> None:
    """Swap a file for a folder of the same name, so any attempt to open it as a file fails loudly."""
    path.unlink()
    path.mkdir()


def test_download_saves_development_rows_and_locked_rows_in_separate_files(tmp_path):
    prices.load_daily("SPY", fetcher=FakeFetcher({"SPY": across_the_split()}))

    assert dates_in_file(tmp_path / "raw" / "SPY_1d_dev.csv") == ["2023-12-28", "2023-12-29"]
    assert dates_in_file(tmp_path / "raw" / "SPY_1d_locked.csv") == ["2024-01-02", "2024-01-03"]
    assert not (tmp_path / "raw" / "SPY_1d.csv").exists()


def test_the_development_file_ends_on_or_before_the_last_development_day(tmp_path):
    prices.load_daily("SPY", fetcher=FakeFetcher({"SPY": across_the_split()}))

    assert max(dates_in_file(prices.cache_path("SPY", "dev"))) <= DEV_END
    assert min(dates_in_file(prices.cache_path("SPY", "locked"))) >= HOLDOUT_START


def test_a_development_load_never_opens_the_locked_file():
    fetcher = FakeFetcher({"SPY": across_the_split()})
    prices.load_daily("SPY", fetcher=fetcher)
    block_the_file(prices.cache_path("SPY", "locked"))

    dev = prices.load_daily("SPY", fetcher=fetcher)
    summary = prices.summarise("SPY", fetcher=fetcher)
    panel = prices.load_panel({"es": "SPY"}, fetcher=fetcher)

    assert list(dev.index) == [pd.Timestamp("2023-12-28"), pd.Timestamp("2023-12-29")]
    assert summary["last_date"] == "2023-12-29"
    assert list(panel.index) == list(dev.index)
    assert fetcher.calls == ["SPY"]


def test_a_development_load_only_reads_the_development_file(monkeypatch):
    fetcher = FakeFetcher({"SPY": across_the_split()})
    prices.load_daily("SPY", fetcher=fetcher)
    opened = []
    real_read_csv = pd.read_csv

    def remember_and_read(path, *args, **kwargs):
        opened.append(path)
        return real_read_csv(path, *args, **kwargs)

    monkeypatch.setattr(prices.pd, "read_csv", remember_and_read)
    prices.load_daily("SPY", fetcher=fetcher)

    assert opened == [prices.cache_path("SPY", "dev")]


def test_asking_for_all_without_the_go_ahead_is_refused_before_the_locked_file_is_opened():
    fetcher = FakeFetcher({"SPY": across_the_split()})
    prices.load_daily("SPY", fetcher=fetcher)
    block_the_file(prices.cache_path("SPY", "locked"))

    with pytest.raises(HoldoutLocked):
        prices.load_daily("SPY", period="all", fetcher=fetcher)


def test_asking_for_all_with_the_go_ahead_gives_both_files_joined(monkeypatch):
    fetcher = FakeFetcher({"SPY": across_the_split()})
    monkeypatch.setenv(UNLOCK_VARIABLE, UNLOCK_VALUE)

    everything = prices.load_daily("SPY", period="all", fetcher=fetcher)

    assert list(everything.index) == list(pd.to_datetime(["2023-12-28", "2023-12-29", "2024-01-02", "2024-01-03"]))
    assert list(everything["close"]) == [10.0, 11.0, 12.0, 13.0]
    assert str(everything["volume"].dtype) == "int64"


def test_asking_for_all_with_the_go_ahead_works_when_there_are_no_locked_rows(monkeypatch):
    fetcher = FakeFetcher({"SPY": yahoo_style(["2023-12-28", "2023-12-29"], [10.0, 11.0])})
    monkeypatch.setenv(UNLOCK_VARIABLE, UNLOCK_VALUE)

    everything = prices.load_daily("SPY", period="all", fetcher=fetcher)

    assert list(everything["close"]) == [10.0, 11.0]


def test_an_unknown_period_is_a_mistake():
    fetcher = FakeFetcher({"SPY": across_the_split()})
    with pytest.raises(ValueError):
        prices.load_daily("SPY", period="holdout", fetcher=fetcher)


def test_refresh_rewrites_both_files(tmp_path):
    prices.load_daily("SPY", fetcher=FakeFetcher({"SPY": across_the_split()}))
    longer = yahoo_style(["2023-12-29", "2024-01-02", "2024-01-03", "2024-01-04"], [11.0, 12.0, 13.0, 14.0])

    prices.load_daily("SPY", refresh=True, fetcher=FakeFetcher({"SPY": longer}))

    assert dates_in_file(prices.cache_path("SPY", "dev")) == ["2023-12-29"]
    assert dates_in_file(prices.cache_path("SPY", "locked")) == ["2024-01-02", "2024-01-03", "2024-01-04"]


# ---------- splitting an old combined cache file (the one-off tidy-up) ----------


def save_old_style(ticker: str, frame: pd.DataFrame):
    """Write a download the way the first version of the cache did: everything in one file."""
    old_file = prices.old_combined_path(ticker)
    old_file.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(old_file)
    return old_file


def test_splitting_an_old_file_copies_each_line_unchanged_into_the_right_file():
    old_file = save_old_style("ES=F", across_the_split())
    header, *lines = old_file.read_text().splitlines(keepends=True)

    counts = prices.split_old_cache_file("ES=F")

    assert counts == {"dev_rows": 2, "locked_rows": 2}
    assert prices.cache_path("ES=F", "dev").read_text() == header + "".join(lines[:2])
    assert prices.cache_path("ES=F", "locked").read_text() == header + "".join(lines[2:])
    assert old_file.exists()  # removing the old file is a separate, checked step


def test_a_split_old_file_loads_the_same_as_a_fresh_download(tmp_path, monkeypatch):
    fresh = prices.load_daily("SPY", fetcher=FakeFetcher({"SPY": across_the_split()}))
    other_folder = tmp_path / "other"
    monkeypatch.setattr(prices, "DATA_DIR", other_folder)
    save_old_style("SPY", across_the_split())

    prices.split_old_cache_file("SPY")
    from_split = prices.load_daily("SPY", fetcher=broken_fetcher)

    pd.testing.assert_frame_equal(from_split, fresh)


def test_splitting_does_not_depend_on_the_rows_being_in_date_order():
    shuffled = across_the_split().iloc[[2, 0, 3, 1]]
    save_old_style("SPY", shuffled)

    prices.split_old_cache_file("SPY")

    assert sorted(dates_in_file(prices.cache_path("SPY", "dev"))) == ["2023-12-28", "2023-12-29"]
    assert sorted(dates_in_file(prices.cache_path("SPY", "locked"))) == ["2024-01-02", "2024-01-03"]


# ---------- summarise ----------


def test_summarise_counts_only_the_period_asked_for():
    raw = yahoo_style(
        ["2023-12-27", "2023-12-28", "2023-12-29", "2024-01-02"],
        [10.0, 0.0, 11.0, 0.0],
    )
    summary = prices.summarise("SPY", fetcher=FakeFetcher({"SPY": raw}))
    assert summary == {
        "ticker": "SPY",
        "first_date": "2023-12-27",
        "last_date": "2023-12-29",
        "rows": 2,
        "rows_dropped": 1,
    }


# ---------- load_panel ----------


def test_load_panel_keeps_only_shared_dates():
    fetcher = FakeFetcher(
        {
            "QQQ": yahoo_style(["2020-01-02", "2020-01-03", "2020-01-06"], [1.0, 2.0, 3.0]),
            "SPY": yahoo_style(["2020-01-02", "2020-01-06"], [4.0, 6.0]),
            "IEF": yahoo_style(["2020-01-02", "2020-01-03", "2020-01-06"], [7.0, 8.0, 9.0]),
        }
    )
    panel = prices.load_panel({"nq": "QQQ", "es": "SPY", "zn": "IEF"}, fetcher=fetcher)
    assert list(panel.columns) == [
        "nq_open", "nq_close", "es_open", "es_close", "zn_open", "zn_close",
    ]
    assert list(panel.index) == [pd.Timestamp("2020-01-02"), pd.Timestamp("2020-01-06")]
    assert panel.loc["2020-01-06", "es_close"] == 6.0
    assert not panel.isna().any().any()


def test_load_panel_hides_the_holdout():
    frame = yahoo_style(["2023-12-29", "2024-01-02"], [1.0, 2.0])
    fetcher = FakeFetcher({"QQQ": frame, "SPY": frame, "IEF": frame})
    panel = prices.load_panel({"nq": "QQQ", "es": "SPY", "zn": "IEF"}, fetcher=fetcher)
    assert list(panel.index) == [pd.Timestamp("2023-12-29")]


# ---------- roll_window_dates ----------


def test_roll_window_2019():
    weekdays = pd.bdate_range("2019-01-01", "2019-12-31")
    window = prices.roll_window_dates(weekdays)
    expected = pd.to_datetime(
        [
            # third Friday 2019-03-15
            "2019-03-08", "2019-03-11", "2019-03-12", "2019-03-13", "2019-03-14",
            # third Friday 2019-06-21
            "2019-06-14", "2019-06-17", "2019-06-18", "2019-06-19", "2019-06-20",
            # third Friday 2019-09-20
            "2019-09-13", "2019-09-16", "2019-09-17", "2019-09-18", "2019-09-19",
            # third Friday 2019-12-20
            "2019-12-13", "2019-12-16", "2019-12-17", "2019-12-18", "2019-12-19",
        ]
    )
    assert list(window) == list(expected)


def test_roll_window_counts_trading_days_not_calendar_days():
    weekdays = pd.bdate_range("2019-03-01", "2019-03-29")
    with_holiday = weekdays.drop(pd.Timestamp("2019-03-13"))
    window = prices.roll_window_dates(with_holiday)
    assert list(window) == list(
        pd.to_datetime(["2019-03-07", "2019-03-08", "2019-03-11", "2019-03-12", "2019-03-14"])
    )


def test_roll_window_can_add_the_expiry_friday_and_the_day_after():
    weekdays = pd.bdate_range("2019-03-01", "2019-03-29")
    window = prices.roll_window_dates(weekdays, days_before=0, days_after=2)
    assert list(window) == list(pd.to_datetime(["2019-03-15", "2019-03-18"]))


def test_roll_window_before_and_after_together():
    weekdays = pd.bdate_range("2019-06-01", "2019-06-30")
    window = prices.roll_window_dates(weekdays, days_before=1, days_after=1)
    assert list(window) == list(pd.to_datetime(["2019-06-20", "2019-06-21"]))


def test_roll_window_when_the_data_starts_just_before_expiry():
    weekdays = pd.bdate_range("2019-03-12", "2019-03-29")
    window = prices.roll_window_dates(weekdays)
    assert list(window) == list(pd.to_datetime(["2019-03-12", "2019-03-13", "2019-03-14"]))


def test_roll_window_is_empty_outside_roll_months():
    weekdays = pd.bdate_range("2019-01-01", "2019-02-28")
    assert len(prices.roll_window_dates(weekdays)) == 0
