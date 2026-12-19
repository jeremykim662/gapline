"""Download, save and load daily prices from Yahoo Finance.

How it fits together:
  fetch_daily   asks Yahoo for one ticker's full history (the only function that uses the network)
  load_daily    saves that download to a file once, then reads the file from then on
  clean         tidies the table and throws away rows with broken prices
  load_panel    lines several tickers up side by side on the dates they all share

Everything that hands prices back goes through split.restrict(), the holdout lock.

Each download is saved as two files: <ticker>_1d_dev.csv holds the rows up to
DEV_END, and <ticker>_1d_locked.csv holds the holdout rows. A development load
opens only the first file, so locked prices are not even read from disk.
"""

from pathlib import Path

import pandas as pd

from quantdesk.config import DATA_DIR, DEV_END
from quantdesk.data.split import holdout_is_unlocked, restrict

PRICE_COLUMNS = ["open", "high", "low", "close", "volume"]
CACHE_PARTS = ["dev", "locked"]
ROLL_MONTHS = [3, 6, 9, 12]


class PriceDownloadError(RuntimeError):
    """Raised when prices for a ticker could not be downloaded."""


def fetch_daily(ticker: str) -> pd.DataFrame:
    """Ask Yahoo Finance for every daily bar it has for one ticker.

    One request per call. auto_adjust=True means past prices are already
    adjusted for dividends and splits (see reports/data_notes.md).
    """
    import yfinance  # imported here so tests, which never call this, stay fast and offline

    return yfinance.Ticker(ticker).history(period="max", interval="1d", auto_adjust=True)


def cache_path(ticker: str, part: str = "dev") -> Path:
    """Return the file where one part of a ticker's raw download is saved.

    part is "dev" (rows dated up to DEV_END) or "locked" (the holdout rows after it).
    """
    if part not in CACHE_PARTS:
        raise ValueError(f"part must be one of {CACHE_PARTS}, not {part!r}")
    safe_name = ticker.replace("=", "_")
    return DATA_DIR / "raw" / f"{safe_name}_1d_{part}.csv"


def old_combined_path(ticker: str) -> Path:
    """Where the first version of the cache kept a whole download in one file."""
    safe_name = ticker.replace("=", "_")
    return DATA_DIR / "raw" / f"{safe_name}_1d.csv"


def _plain_dates(index: pd.Index) -> pd.DatetimeIndex:
    """Turn any index of dates (with times, time zones, or as text) into plain dates."""
    if isinstance(index, pd.DatetimeIndex):
        if index.tz is not None:
            index = index.tz_localize(None)  # keep the exchange's local date, drop the zone
        return index.normalize()
    first_ten_letters = pd.Index(index).astype(str).str[:10]  # "2020-01-02 00:00:00-05:00" -> "2020-01-02"
    return pd.DatetimeIndex(pd.to_datetime(first_ten_letters))


def _tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Rename columns to lower case, keep the five price columns, and sort by plain date."""
    tidy = df.copy()
    tidy.columns = [str(name).lower() for name in tidy.columns]
    tidy = tidy[PRICE_COLUMNS]
    tidy.index = _plain_dates(tidy.index)
    tidy.index.name = "date"
    return tidy.sort_index(kind="stable")


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Tidy a price table and drop rows that cannot be trusted.

    A row is dropped when its open or close is missing, zero or negative,
    or when a later row has the same date (the last one is kept).
    Returns the cleaned table and how many rows were dropped.
    """
    tidy = _tidy(df)
    rows_before = len(tidy)
    tidy = tidy[~tidy.index.duplicated(keep="last")]
    good_open = tidy["open"] > 0  # a missing value is not > 0, so it fails this too
    good_close = tidy["close"] > 0
    cleaned = tidy[good_open & good_close]
    return cleaned, rows_before - len(cleaned)


def _download_and_save(ticker: str, fetcher) -> None:
    """Fetch one ticker and write the raw download to its two cache files.

    Rows are sent to the development file or the locked file by their date alone.
    """
    try:
        raw = fetcher(ticker)
    except Exception as error:
        raise PriceDownloadError(f"Could not download prices for {ticker}: {error}") from error
    if raw is None or len(raw) == 0:
        raise PriceDownloadError(f"Download for {ticker} came back empty.")
    is_dev = _plain_dates(raw.index) <= pd.Timestamp(DEV_END)
    dev_path = cache_path(ticker, "dev")
    dev_path.parent.mkdir(parents=True, exist_ok=True)
    raw[is_dev].to_csv(dev_path)
    raw[~is_dev].to_csv(cache_path(ticker, "locked"))


def _read_cache(ticker: str, period: str, refresh: bool, fetcher) -> pd.DataFrame:
    """Return the saved rows this caller may see, fetching the download first if needed.

    The development file is always read. The locked file is opened only when
    everything is asked for AND the holdout has been unlocked.
    """
    if refresh or not cache_path(ticker, "dev").exists():
        _download_and_save(ticker, fetcher)
    dev_rows = pd.read_csv(cache_path(ticker, "dev"), index_col=0)
    if period != "all" or not holdout_is_unlocked():
        return dev_rows
    locked_rows = pd.read_csv(cache_path(ticker, "locked"), index_col=0)
    if len(locked_rows) == 0:
        return dev_rows
    return pd.concat([dev_rows, locked_rows])


def _load_counted(ticker: str, period: str, refresh: bool, fetcher) -> tuple[pd.DataFrame, int]:
    """Load one ticker for a period and also say how many rows cleaning dropped.

    While the holdout is locked only the development file is opened, so locked
    rows are never read, sorted or inspected. restrict() is still applied after
    that as a second lock: it is what refuses period="all" without the go-ahead.
    """
    raw = _read_cache(ticker, period, refresh, fetcher)
    allowed = restrict(_tidy(raw), period)
    return clean(allowed)


def _write_lines(path: Path, header: str, lines: list[str]) -> None:
    """Write a header line and then the given lines to a file, exactly as they are."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as new_file:
        new_file.write(header)
        new_file.writelines(lines)


def split_old_cache_file(ticker: str) -> dict:
    """One-off tidy-up: split an old one-file cache into the development file and the locked file.

    Every line is copied unchanged. Only the date at the start of a line (its
    first ten letters, like 2024-01-02) is looked at, to decide which file the
    line goes in. No price is read as a number, printed or compared.
    The old file is left in place: delete it once the two new files are checked.
    Returns how many rows went into each file.
    """
    with open(old_combined_path(ticker), encoding="utf-8", newline="") as old_file:
        header = old_file.readline()
        lines = old_file.readlines()
    dev_lines = [line for line in lines if line[:10] <= DEV_END]
    locked_lines = [line for line in lines if line[:10] > DEV_END]
    _write_lines(cache_path(ticker, "dev"), header, dev_lines)
    _write_lines(cache_path(ticker, "locked"), header, locked_lines)
    return {"dev_rows": len(dev_lines), "locked_rows": len(locked_lines)}


def load_daily(
    ticker: str, period: str = "dev", refresh: bool = False, fetcher=fetch_daily
) -> pd.DataFrame:
    """Return clean daily prices for one ticker.

    The first call downloads and saves the data; later calls read the saved file.
    refresh=True downloads again. period is "dev" (the default) or "all"; "all" is locked.
    """
    cleaned, _ = _load_counted(ticker, period, refresh, fetcher)
    return cleaned


def summarise(ticker: str, period: str = "dev", fetcher=fetch_daily) -> dict:
    """Describe one ticker's data: first date, last date, rows kept, rows dropped."""
    cleaned, dropped = _load_counted(ticker, period, False, fetcher)
    return {
        "ticker": ticker,
        "first_date": str(cleaned.index.min().date()),
        "last_date": str(cleaned.index.max().date()),
        "rows": len(cleaned),
        "rows_dropped": dropped,
    }


def load_panel(tickers: dict[str, str], period: str = "dev", fetcher=fetch_daily) -> pd.DataFrame:
    """Put several tickers side by side, keeping only the dates they all have.

    tickers maps a short name to a Yahoo ticker, for example {"nq": "QQQ", "es": "SPY"}.
    The result has two columns per name: <name>_open and <name>_close.
    """
    pieces = []
    for name, ticker in tickers.items():
        daily = load_daily(ticker, period=period, fetcher=fetcher)
        piece = daily[["open", "close"]]
        piece.columns = [f"{name}_open", f"{name}_close"]
        pieces.append(piece)
    return pd.concat(pieces, axis=1, join="inner")


def third_friday(year: int, month: int) -> pd.Timestamp:
    """Return the third Friday of a month (the day equity index futures expire)."""
    first_day = pd.Timestamp(year=year, month=month, day=1)
    days_to_first_friday = (4 - first_day.weekday()) % 7  # Monday is 0, Friday is 4
    return first_day + pd.Timedelta(days=days_to_first_friday + 14)


def roll_window_dates(
    index: pd.DatetimeIndex, days_before: int = 5, days_after: int = 0
) -> pd.DatetimeIndex:
    """Pick out the dates that fall in a futures contract-roll window.

    By default the window is the 5 trading days before the third Friday of March,
    June, September and December, and the third Friday itself is not included.
    "Trading days" means dates that are in the index.

    days_after adds trading days starting at the third Friday: 2 adds that Friday
    and the next trading day, which is where Yahoo's ES=F and NQ=F prices actually
    jump (see reports/data_notes.md). 5 also covers the ZN=F jump.
    """
    dates = pd.DatetimeIndex(index).sort_values().unique()
    two_weeks = pd.Timedelta(days=14)  # stops a hole in the data from stretching the window
    in_window = []
    for year in sorted(set(dates.year)):
        for month in ROLL_MONTHS:
            expiry = third_friday(year, month)
            before = dates[(dates < expiry) & (dates >= expiry - two_weeks)]
            after = dates[(dates >= expiry) & (dates <= expiry + two_weeks)]
            if days_before > 0:
                in_window.extend(before[-days_before:])
            in_window.extend(after[:days_after])
    return pd.DatetimeIndex(in_window)
