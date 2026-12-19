"""Run the pre-registered Track A rule on development data and write the report files.

From the project folder:

    .venv/bin/python -m quantdesk.track_a.run --dataset etf --period dev
    .venv/bin/python -m quantdesk.track_a.run --dataset futures --period dev

One run writes a trade ledger (CSV), a summary (JSON) and three charts under
reports/track_a/, then adds its own entry to RESEARCH_LOG.md. It prints only
the file paths, so the log entry exists before anyone reads the numbers.

Only the development period can be run from here. The holdout needs Jeremy's
go-ahead and is not reachable through this file.
"""

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw charts straight to files; never open a window

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.metrics import bootstrap_mean_ci, max_drawdown, trade_stats
from quantdesk.backtest.trades import Trade, ledger
from quantdesk.config import DEV_END, ETF_TICKERS, FUT_TICKERS, LOG_PATH, REPORTS_DIR, ROOT
from quantdesk.data.prices import load_daily, load_panel
from quantdesk.research_log import append_entry
from quantdesk.track_a.kill import evaluate
from quantdesk.track_a.strategy import Params, run_reversion

DATASETS = ["etf", "futures"]
OUT_DIR = REPORTS_DIR / "track_a"
EXIT_REASONS = ["target", "stop", "time"]
COST_LEVELS = ["net_1x", "net_2x"]

# Chart colours: blue for 1x costs, orange for 2x costs, greys for everything that is not data.
BLUE, ORANGE = "#257de0", "#f47230"
TEXT, SOFT_TEXT, GRID = "#191919", "#666666", "#e3e3e3"

RULE_TEXT = (
    "The pre-registered rule and its three clarifications (both entries dated 2026-12-17), unchanged; "
    "no other settings were tried. Code: src/quantdesk/track_a/strategy.py. "
    "Readings made when coding it, fixed before the run: "
    "(a) 'day 251' is row 251 counting from 0, the first row with 250 daily moves before it; "
    "(b) a position is open from its entry open to its exit open, so a signal at the close that decides "
    "an exit is skipped, and one at the close of the day the exit was filled can start a new trade; "
    "(c) if the target or stop test is met at k = 5 the exit is labelled target or stop, not time "
    "(the fill is the same); "
    "(d) for the roll-window flag, the exit day is the day the exit is filled; "
    "(e) a signal on the very last bar is counted but is neither a trade nor an open position; "
    "(f) trades per year = trades / years from the first usable signal day to the last day of data, "
    "yearly totals go by exit date, and drawdown is measured on the running total of net profit "
    "in exit order, starting from zero."
)


# ---- what may be run ----


def check_request(dataset: str, period: str) -> None:
    """Stop with a plain message unless this is a known dataset on the development period."""
    if period != "dev":
        raise SystemExit(
            f'Only --period dev can be run here. Anything after {DEV_END} is the holdout, '
            "which needs Jeremy's go-ahead first."
        )
    if dataset not in DATASETS:
        raise SystemExit(f"--dataset must be one of {DATASETS}, not {dataset!r}.")


# ---- loading prices (development period only) ----


def futures_closes_on(
    dates: pd.DatetimeIndex, nq_ticker: str = FUT_TICKERS["nq"], es_ticker: str = FUT_TICKERS["es"]
) -> pd.DataFrame:
    """Index-level closes lined up on `dates`: for each date, the latest close on or before it.

    By default these are the NQ=F and ES=F closes. A variant with a different
    first leg passes that leg's index ticker as nq_ticker (^RUT for the Russell).
    """
    nq = load_daily(nq_ticker, period="dev")["close"]
    es = load_daily(es_ticker, period="dev")["close"]
    return pd.DataFrame(
        {
            "nq_ref": nq.reindex(dates, method="ffill"),
            "es_ref": es.reindex(dates, method="ffill"),
        }
    )


def load_inputs(dataset: str) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """Load the price panel and the sizing prices for one dataset, plus a sentence saying what they are."""
    if dataset == "etf":
        panel = load_panel(ETF_TICKERS, period="dev")
        ref = futures_closes_on(panel.index)
        note = (
            "QQQ, SPY, IEF daily bars from Yahoo (dividend-adjusted) for the signal and the open-to-open "
            "returns; NQ=F and ES=F closes, latest on or before the signal day, as the index level for sizing."
        )
        return panel, ref, note
    panel = load_panel(FUT_TICKERS, period="dev")
    ref = panel[["nq_close", "es_close"]].rename(columns={"nq_close": "nq_ref", "es_close": "es_ref"})
    note = "NQ=F, ES=F, ZN=F daily bars from Yahoo (continuous, not back-adjusted) for everything."
    return panel, ref, note


# ---- ledgers ----


def both_ledgers(trades: list[Trade]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The same trades costed twice: at the stated costs (1x) and at double them (2x)."""
    return ledger(trades, CostModel(multiple=1.0)), ledger(trades, CostModel(multiple=2.0))


def numbers(table: pd.DataFrame, column: str) -> pd.Series:
    """One column as plain numbers. A table with no trades gives an empty column."""
    if column not in table.columns:
        return pd.Series(dtype=float)
    return table[column].astype(float)


def in_bp(dollars: pd.Series, notional: pd.Series) -> pd.Series:
    """Dollars as basis points of the Nasdaq leg's size: dollars / notional x 10,000."""
    return dollars / notional * 10_000


def trades_table(ledger_1x: pd.DataFrame, ledger_2x: pd.DataFrame) -> pd.DataFrame:
    """One table for the CSV: each trade with its cost and net at 1x and 2x, in dollars and basis points."""
    table = ledger_1x.rename(columns={"cost": "cost_1x", "net": "net_1x"})
    table["cost_2x"] = ledger_2x["cost"]
    table["net_2x"] = ledger_2x["net"]
    notional = numbers(table, "nq_notional")
    for column in ["gross", "net_1x", "net_2x"]:
        table[f"{column}_bp"] = in_bp(numbers(table, column), notional)
    return table


def without_roll_trades(table: pd.DataFrame) -> pd.DataFrame:
    """Leave out the trades that touch a contract-roll window."""
    if len(table) == 0:
        return table
    return table[~table["in_roll_window"].astype(bool)]


# ---- the summary ----


def exit_reason_counts(table: pd.DataFrame) -> dict:
    """How many trades ended for each reason; a reason that never happened shows 0."""
    return {reason: int((table["exit_reason"] == reason).sum()) for reason in EXIT_REASONS}


def date_text(when) -> str | None:
    """A date as text like 2019-04-01, or None if there is no date."""
    if when is None or pd.isna(when):
        return None
    return str(pd.Timestamp(when).date())


def equity_curve(table: pd.DataFrame, column: str) -> pd.Series:
    """Running total of profit in the order trades were closed, starting from zero."""
    ordered = table.sort_values("exit_time")
    running = numbers(ordered, column).cumsum()
    return pd.Series([0.0] + list(running))


def mean_median_total(values: pd.Series) -> dict:
    """The average, the middle value and the sum of a list of numbers."""
    if len(values) == 0:
        return {"mean": None, "median": None, "total": 0.0}
    return {"mean": float(values.mean()), "median": float(values.median()), "total": float(values.sum())}


def net_by_exit_year(table: pd.DataFrame) -> dict:
    """For each calendar year (by exit date): how many trades closed and their net at 1x and 2x."""
    if len(table) == 0:
        return {}
    years = pd.to_datetime(table["exit_time"]).dt.year
    result = {}
    for year, rows in table.groupby(years):
        result[str(year)] = {
            "trades": int(len(rows)),
            "net_1x": float(rows["net_1x"].sum()),
            "net_2x": float(rows["net_2x"].sum()),
        }
    return result


def kill_criteria(table: pd.DataFrame) -> dict:
    """The five kill criteria for these trades, using the 1x and 2x net columns."""
    ledger_1x = pd.DataFrame({"net": numbers(table, "net_1x")})
    ledger_2x = pd.DataFrame({"net": numbers(table, "net_2x")})
    return evaluate(ledger_1x, ledger_2x)


def headline(table: pd.DataFrame, years_of_data: float) -> dict:
    """The block of headline numbers for one set of trades."""
    notional = numbers(table, "nq_notional")
    columns = ["gross"] + COST_LEVELS
    return {
        "trade_count": int(len(table)),
        "first_trade_entry": date_text(table["entry_time"].min() if len(table) else None),
        "last_trade_exit": date_text(table["exit_time"].max() if len(table) else None),
        "trades_per_year": len(table) / years_of_data if years_of_data > 0 else None,
        "exit_reasons": exit_reason_counts(table),
        "dollars": {c: trade_stats(numbers(table, c)) for c in columns},
        "bootstrap_95_interval_of_mean": {c: list(bootstrap_mean_ci(numbers(table, c))) for c in COST_LEVELS},
        "max_drawdown": {c: max_drawdown(equity_curve(table, c)) for c in COST_LEVELS},
        "kill_criteria": kill_criteria(table),
        "basis_points_of_nq_notional": {c: mean_median_total(in_bp(numbers(table, c), notional)) for c in columns},
        "net_by_exit_year": net_by_exit_year(table),
    }


def panel_facts(panel: pd.DataFrame, params: Params) -> dict:
    """First and last date, row count, and the first day the rule could signal."""
    first_usable = params.window + 1  # row 0 has no move, so 250 moves are first available at row 251
    can_signal = len(panel) > first_usable
    return {
        "first_date": date_text(panel.index[0]),
        "last_date": date_text(panel.index[-1]),
        "rows": int(len(panel)),
        "first_usable_signal_day": date_text(panel.index[first_usable]) if can_signal else None,
    }


def years_of_data(panel: pd.DataFrame, params: Params) -> float:
    """Years from the first day the rule could signal to the last day of data."""
    first_usable = params.window + 1
    if len(panel) <= first_usable:
        return 0.0
    days = (panel.index[-1] - panel.index[first_usable]).days
    return days / 365.25


def build_summary(dataset: str, period: str, panel: pd.DataFrame, counts: dict, table: pd.DataFrame) -> dict:
    """Everything that goes into the summary file."""
    params = Params()
    years = years_of_data(panel, params)
    summary = {
        "dataset": dataset,
        "period": period,
        "note": (
            "Development data. The kill criteria are judged on the holdout; here they decide nothing. "
            "Criterion 3 counts development and holdout trades together, so only the development count "
            "can be shown."
        ),
        "panel": panel_facts(panel, params),
        "params": vars(params),
        "counters": counts,
        "all_trades": headline(table, years),
    }
    if dataset == "futures":
        summary["without_roll_window_trades"] = headline(without_roll_trades(table), years)
    return summary


def to_plain(value):
    """Make a value safe for a JSON file: plain Python types, and None where a number is missing."""
    if isinstance(value, dict):
        return {str(key): to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return None if math.isnan(value) or math.isinf(value) else float(value)
    return value


# ---- charts ----


def new_chart(title: str, y_label: str):
    """Start a chart with the shared look: quiet grey grid and axes, a zero line, a title."""
    figure, axes = plt.subplots(figsize=(10, 5.5))
    axes.set_title(title, color=TEXT, fontsize=12, loc="left")
    axes.set_ylabel(y_label, color=SOFT_TEXT)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.axhline(0, color=SOFT_TEXT, linewidth=0.8)
    axes.tick_params(colors=SOFT_TEXT)
    for side in ["top", "right"]:
        axes.spines[side].set_visible(False)
    for side in ["left", "bottom"]:
        axes.spines[side].set_color(GRID)
    return figure, axes


def save_chart(figure, path: Path) -> None:
    """Write a chart to a PNG file and free its memory."""
    figure.tight_layout()
    figure.savefig(path, dpi=150)
    plt.close(figure)


def note_if_empty(axes, table: pd.DataFrame) -> None:
    """Write 'no trades' in the middle of a chart that has nothing to show."""
    if len(table) == 0:
        axes.text(0.5, 0.5, "no trades", transform=axes.transAxes, ha="center", color=SOFT_TEXT)


def chart_equity(table: pd.DataFrame, label: str, path: Path) -> None:
    """Running total of net profit by exit date, one line for 1x costs and one for 2x."""
    figure, axes = new_chart(f"Track A, {label}: running total of net profit", "dollars")
    ordered = table.sort_values("exit_time")
    for column, colour, name in [("net_1x", BLUE, "1x costs"), ("net_2x", ORANGE, "2x costs")]:
        if len(ordered) > 0:
            axes.plot(pd.to_datetime(ordered["exit_time"]), ordered[column].cumsum(), color=colour, linewidth=2, label=name)
    if len(ordered) > 0:
        axes.legend(frameon=False, labelcolor=TEXT)
    axes.set_xlabel("exit date", color=SOFT_TEXT)
    note_if_empty(axes, table)
    save_chart(figure, path)


def chart_by_year(table: pd.DataFrame, label: str, path: Path) -> None:
    """Net profit per calendar year (by exit date), with a bar for 1x costs and a bar for 2x."""
    figure, axes = new_chart(f"Track A, {label}: net profit by year of exit", "dollars")
    by_year = net_by_exit_year(table)
    years = [int(year) for year in by_year]
    width = 0.38
    for offset, column, colour, name in [(-width / 2, "net_1x", BLUE, "1x costs"), (width / 2, "net_2x", ORANGE, "2x costs")]:
        heights = [by_year[str(year)][column] for year in years]
        axes.bar([year + offset for year in years], heights, width=width - 0.04, color=colour, label=name)
    if years:
        axes.set_xticks(years)
        axes.set_xticklabels([str(year) for year in years], rotation=90)
        axes.legend(frameon=False, labelcolor=TEXT)
    note_if_empty(axes, table)
    save_chart(figure, path)


def chart_histogram(table: pd.DataFrame, label: str, path: Path) -> None:
    """How trade profits are spread out: a count of trades in each band of net profit at 1x costs."""
    figure, axes = new_chart(f"Track A, {label}: net profit per trade at 1x costs", "number of trades")
    if len(table) > 0:
        axes.hist(table["net_1x"].astype(float), bins=40, color=BLUE, edgecolor="white", linewidth=0.8)
        axes.axvline(0, color=SOFT_TEXT, linewidth=0.8)
    axes.set_xlabel("dollars per trade", color=SOFT_TEXT)
    note_if_empty(axes, table)
    save_chart(figure, path)


# ---- writing files ----


def output_paths(dataset: str, period: str, out_dir: Path) -> dict[str, Path]:
    """Where each output file for this run goes."""
    stem = f"{period}_{dataset}"
    return {
        "trades": out_dir / f"{stem}_trades.csv",
        "summary": out_dir / f"{stem}_summary.json",
        "equity_chart": out_dir / f"{stem}_equity.png",
        "by_year_chart": out_dir / f"{stem}_pnl_by_year.png",
        "histogram_chart": out_dir / f"{stem}_pnl_hist.png",
    }


def write_files(table: pd.DataFrame, summary: dict, label: str, paths: dict[str, Path]) -> None:
    """Write the ledger, the summary and the three charts."""
    paths["trades"].parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(paths["trades"], index=False)
    paths["summary"].write_text(json.dumps(to_plain(summary), indent=2, allow_nan=False), encoding="utf-8")
    chart_equity(table, label, paths["equity_chart"])
    chart_by_year(table, label, paths["by_year_chart"])
    chart_histogram(table, label, paths["histogram_chart"])


# ---- the research-log entry ----


def money(value) -> str:
    """A dollar amount as text, or 'n/a' when there is no number."""
    if value is None or math.isnan(value):
        return "n/a"
    return f"${value:,.2f}"


def plain_number(value) -> str:
    """A number to two decimals as text, or 'n/a' when there is no number."""
    if value is None or math.isnan(value):
        return "n/a"
    return f"{value:,.2f}"


def headline_sentence(block: dict) -> str:
    """One block of headline numbers as a plain sentence, with no opinion in it."""
    one, two = block["dollars"]["net_1x"], block["dollars"]["net_2x"]
    low, high = block["bootstrap_95_interval_of_mean"]["net_1x"]
    bp = block["basis_points_of_nq_notional"]
    return (
        f"{block['trade_count']} trades (first entry {block['first_trade_entry']}, last exit {block['last_trade_exit']}); "
        f"mean net per trade {money(one['mean'])} at 1x costs (bootstrap 95% interval {money(low)} to {money(high)}) "
        f"and {money(two['mean'])} at 2x; total net {money(one['total'])} at 1x and {money(two['total'])} at 2x; "
        f"mean net in basis points of the Nasdaq leg {plain_number(bp['net_1x']['mean'])} at 1x "
        f"and {plain_number(bp['net_2x']['mean'])} at 2x."
    )


def shown(path: Path) -> str:
    """A path as written in the log: relative to the project folder when it is inside it."""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def result_text(summary: dict, paths: dict[str, Path]) -> str:
    """The Result field of the log entry: headline numbers and where the files are."""
    text = "Development data only; decides nothing. All trades: " + headline_sentence(summary["all_trades"])
    if "without_roll_window_trades" in summary:
        text += " Leaving out roll-window trades: " + headline_sentence(summary["without_roll_window_trades"])
    count = summary["all_trades"]["trade_count"]
    text += (
        f" Kill criterion 3 (100 trades across development and holdout) can only be given here as the "
        f"development count, {count}. The five criteria, results in basis points, yearly totals and "
        f"counters are in the summary file. Files: " + ", ".join(shown(path) for path in paths.values()) + "."
    )
    return text


def data_text(note: str, summary: dict) -> str:
    """The Data field of the log entry: what was loaded and the dates it covers."""
    panel = summary["panel"]
    return (
        f"{note} Development period only: {panel['rows']} days, {panel['first_date']} to {panel['last_date']}; "
        f"first usable signal day {panel['first_usable_signal_day']}. No price dated after {DEV_END} was read."
    )


def log_title(dataset: str) -> str:
    """The title of this run's research-log entry."""
    if dataset == "etf":
        return "Track A primary test, ETF dataset, development data"
    return "Track A cross-check, futures dataset, development data"


# ---- the run ----


def run_and_report(
    dataset: str,
    period: str,
    panel: pd.DataFrame,
    ref: pd.DataFrame,
    data_note: str,
    out_dir: Path = OUT_DIR,
    log_path: Path = LOG_PATH,
) -> dict[str, Path]:
    """Run the rule on prices already loaded, write every output file, then add the log entry."""
    trades, counts = run_reversion(panel, ref, Params())
    ledger_1x, ledger_2x = both_ledgers(trades)
    table = trades_table(ledger_1x, ledger_2x)
    summary = build_summary(dataset, period, panel, counts, table)

    paths = output_paths(dataset, period, Path(out_dir))
    label = f"{dataset} dataset, development data"
    write_files(table, summary, label, paths)
    append_entry(
        title=log_title(dataset),
        hypothesis="Unchanged from the pre-registration entry of 2026-12-17.",
        rule=RULE_TEXT,
        data=data_text(data_note, summary),
        result=result_text(summary, paths),
        skeptic="pending",
        log_path=log_path,
    )
    return paths


def main(dataset: str, period: str) -> None:
    """Run one dataset on the development period and print where the files went (not the numbers)."""
    check_request(dataset, period)
    panel, ref, data_note = load_inputs(dataset)
    paths = run_and_report(dataset, period, panel, ref, data_note)
    print("Done. The research-log entry has been added. Files:")
    for path in paths.values():
        print(f"  {path}")


def parse_arguments() -> argparse.Namespace:
    """Read --dataset and --period from the command line."""
    parser = argparse.ArgumentParser(description="Run the pre-registered Track A rule on development data.")
    parser.add_argument("--dataset", required=True, help="etf or futures")
    parser.add_argument("--period", required=True, help="dev (the holdout needs Jeremy's go-ahead)")
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_arguments()
    main(arguments.dataset, arguments.period)
