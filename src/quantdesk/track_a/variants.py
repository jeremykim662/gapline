"""The 11 pre-registered Track A variants, the bar they must clear, and the one command that runs them.

From the project folder, once:

    .venv/bin/python -m quantdesk.track_a.variants

The rule is the research-log entry "Pre-registration of 11 Track A variants".
Each variant is the primary rule with one thing changed. This file holds:

  VARIANTS      the table of variants, one row each, in the log entry's order
  clears_bar    the five-part bar (a) to (e) a variant must clear to be a holdout candidate
  run_all       runs the primary and all 11 on development data, writes the files
                under reports/track_a/variants/ and adds ONE research-log entry

The command prints only file paths, so the log entry exists before anyone
reads the numbers. It refuses to run twice unless given --rerun "reason".

A note on names: the strategy code calls the first leg's prices nq_... and its
dollar size nq_notional, because the primary's first leg is the Nasdaq. The
Russell variant (V11) reuses those column names for the Russell leg.
"""

import argparse
import io
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from quantdesk.backtest.metrics import bootstrap_mean_ci, top5_share
from quantdesk.config import DEV_END, ETF_TICKERS, FUT_TICKERS, LOG_PATH
from quantdesk.data.prices import load_panel
from quantdesk.research_log import append_entry
from quantdesk.track_a.run import (
    BLUE,
    OUT_DIR,
    SOFT_TEXT,
    both_ledgers,
    date_text,
    exit_reason_counts,
    futures_closes_on,
    in_bp,
    load_inputs,
    mean_median_total,
    money,
    new_chart,
    numbers,
    panel_facts,
    plain_number,
    save_chart,
    shown,
    to_plain,
    trades_table,
    years_of_data,
)
from quantdesk.track_a.strategy import Params, run_reversion

# ---- the bar, as fixed in the log entry ----

BAR_TRIES = 12  # the primary plus 11 variants
BAR_LEVEL = 1 - 0.05 / BAR_TRIES  # 99.583%: the 95% level adjusted for 12 tries
BAR_RESAMPLES = 100_000
BAR_SEED = 0
MIN_TRADES = 100
MAX_TOP5_SHARE = 0.5
MAX_CANDIDATES = 3

MICRO_LAUNCH = "2019-05-01"  # totals are also shown before and from this date
PRIMARY_DIR = OUT_DIR  # where the committed primary trade files are
VARIANTS_DIR = OUT_DIR / "variants"


# ---- the variant table ----


@dataclass(frozen=True)
class Pair:
    """Which instruments a variant trades.

    tickers       the ETFs the signal and the open-to-open returns come from
    first_leg     the futures contract traded against MES
    level_ticker  where the first leg's index level (used for sizing) comes from
    """

    tickers: dict
    first_leg: str
    level_ticker: str


PAIRS = {
    "qqq_spy": Pair(ETF_TICKERS, "MNQ", FUT_TICKERS["nq"]),
    "iwm_spy": Pair({"nq": "IWM", "es": "SPY", "zn": "IEF"}, "M2K", "^RUT"),
}


@dataclass(frozen=True)
class Variant:
    """One row of the table: the primary rule with the named things changed.

    window          how many past days each regression is fitted on
    pct             the percentile of past misses a gap must reach to be a signal
    time_only_bars  None keeps the primary's target, stop and 5-day time exit;
                    a number means no target and no stop, out after that many days
    pair            which entry of PAIRS is traded
    """

    code: str
    name: str
    changes: str
    window: int = 250
    pct: float = 90.0
    time_only_bars: int | None = None
    pair: str = "qqq_spy"


PRIMARY = Variant("P00", "primary", "nothing: the pre-registered primary rule")

VARIANTS = [
    Variant("V01", "w60_p80", "window 60, 80th percentile", window=60, pct=80.0),
    Variant("V02", "w60_p90", "window 60, 90th percentile", window=60, pct=90.0),
    Variant("V03", "w60_p95", "window 60, 95th percentile", window=60, pct=95.0),
    Variant("V04", "w120_p80", "window 120, 80th percentile", window=120, pct=80.0),
    Variant("V05", "w120_p90", "window 120, 90th percentile", window=120, pct=90.0),
    Variant("V06", "w120_p95", "window 120, 95th percentile", window=120, pct=95.0),
    Variant("V07", "w250_p80", "window 250, 80th percentile", window=250, pct=80.0),
    Variant("V08", "w250_p95", "window 250, 95th percentile", window=250, pct=95.0),
    Variant("V09", "time1", "no target and no stop; in at day t+1's open, out at day t+2's open", time_only_bars=1),
    Variant("V10", "time5", "no target and no stop; in at day t+1's open, out at day t+6's open", time_only_bars=5),
    Variant("V11", "iwm_spy", "the Russell 2000 in place of the Nasdaq: IWM for prices, 10 M2K against MES", pair="iwm_spy"),
]


def variant_named(name: str) -> Variant:
    """Find a variant (or the primary) by its short name, for example "time5"."""
    for variant in [PRIMARY] + VARIANTS:
        if variant.name == name:
            return variant
    raise ValueError(f"No variant is called {name!r}.")


def params_for(variant: Variant) -> Params:
    """Turn a row of the table into the settings the strategy code runs with."""
    params = Params(window=variant.window, pct=variant.pct, first_leg=PAIRS[variant.pair].first_leg)
    if variant.time_only_bars is not None:
        params.max_bars = variant.time_only_bars
        params.target_frac = float("-inf")  # no target: the gap can never be "at or below" this
        params.stop_mult = float("inf")  # no stop: the gap can never be "at or above" this
    return params


def exits_in_words(variant: Variant) -> str:
    """Say which exits a variant uses, for the table."""
    if variant.time_only_bars is None:
        return "target, stop, time after 5 days"
    return f"time only, after {variant.time_only_bars} day(s)"


# ---- loading prices and running one variant ----


def inputs_for(variant: Variant) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load a variant's price panel and its sizing levels (development period only).

    The sizing levels are the first leg's index close and the ES=F close, each
    the latest one on or before the day: the same helper the primary uses.
    """
    pair = PAIRS[variant.pair]
    panel = load_panel(pair.tickers, period="dev")
    ref = futures_closes_on(panel.index, nq_ticker=pair.level_ticker, es_ticker=FUT_TICKERS["es"])
    return panel, ref


def table_for(variant: Variant, panel: pd.DataFrame, ref: pd.DataFrame) -> dict:
    """Run one variant and give back its trade table, its counters and its two ledgers."""
    trades, counts = run_reversion(panel, ref, params_for(variant))
    ledger_1x, ledger_2x = both_ledgers(trades)
    return {
        "table": trades_table(ledger_1x, ledger_2x),
        "counts": counts,
        "ledger_1x": ledger_1x,
        "ledger_2x": ledger_2x,
    }


# ---- the primary must not move ----


def as_saved(table: pd.DataFrame) -> pd.DataFrame:
    """A trade table as it reads back after being saved to a CSV file."""
    return pd.read_csv(io.StringIO(table.to_csv(index=False)))


def assert_same_as_committed(table: pd.DataFrame, dataset: str) -> int:
    """Stop with an error unless a trade table equals the committed primary file exactly, row for row.

    Returns the number of rows that matched.
    """
    committed = pd.read_csv(PRIMARY_DIR / f"dev_{dataset}_trades.csv")
    pd.testing.assert_frame_equal(as_saved(table), committed, check_exact=True)
    return len(committed)


def check_primary_unmoved() -> dict:
    """Re-run the primary (ETF and futures) in memory and compare with the committed trade files.

    Nothing is written. The ETF run goes through the same path the variants use.
    Returns how many rows matched for each dataset.
    """
    etf_panel, etf_ref = inputs_for(PRIMARY)
    etf_rows = assert_same_as_committed(table_for(PRIMARY, etf_panel, etf_ref)["table"], "etf")

    futures_panel, futures_ref, _ = load_inputs("futures")
    futures_trades, _ = run_reversion(futures_panel, futures_ref, Params())
    futures_rows = assert_same_as_committed(trades_table(*both_ledgers(futures_trades)), "futures")
    return {"etf": etf_rows, "futures": futures_rows}


# ---- the bar ----


def bar_part(rule: str, value, passed: bool) -> dict:
    """Bundle one part of the bar: its wording, its number and whether it passed."""
    return {"rule": rule, "value": value, "passed": bool(passed)}


def adjusted_interval(values: pd.Series, n_boot: int) -> list:
    """The bootstrap interval for the average at the level adjusted for 12 tries: [low, high].

    Percentile method, seed 0. Gives [None, None] when there are no trades.
    """
    low, high = bootstrap_mean_ci(values.to_numpy(), n_boot=n_boot, ci=BAR_LEVEL, seed=BAR_SEED)
    if pd.isna(low) or pd.isna(high):
        return [None, None]
    return [low, high]


def part_a(net_1x: pd.Series, net_bp: pd.Series) -> dict:
    """(a) The average trade at 1x costs makes money in dollars AND in basis points of the first leg."""
    rule = "(a) mean net per trade at 1x costs is above zero in dollars and in basis points of the first leg."
    if len(net_1x) == 0:
        return bar_part(rule, {"dollars": None, "bp": None}, False)
    dollars, bp = float(net_1x.mean()), float(net_bp.mean())
    return bar_part(rule, {"dollars": dollars, "bp": bp}, dollars > 0 and bp > 0)


def part_b(interval_dollars: list) -> dict:
    """(b) The adjusted interval for the average trade in dollars lies wholly above zero."""
    rule = (
        f"(b) the bootstrap interval for mean net dollars at 1x costs lies wholly above zero "
        f"at the {BAR_LEVEL:.5%} level (adjusted for {BAR_TRIES} tries)."
    )
    low = interval_dollars[0]
    return bar_part(rule, interval_dollars, low is not None and low > 0)


def part_c(net_2x: pd.Series) -> dict:
    """(c) There is still a profit in total when costs are doubled."""
    total = float(net_2x.sum())
    return bar_part("(c) total net at 2x costs is above zero.", total, total > 0)


def part_d(net_1x: pd.Series) -> dict:
    """(d) The best 5% of trades make at most half of the total profit (worked out as in the primary)."""
    rule = "(d) the best 5% of trades make at most half of total net profit at 1x costs."
    share = top5_share(net_1x)
    if pd.isna(share):  # no total profit, so there is nothing to take a share of
        return bar_part(rule, None, False)
    return bar_part(rule, share, share <= MAX_TOP5_SHARE)


def part_e(net_1x: pd.Series) -> dict:
    """(e) There are at least 100 trades."""
    count = int(len(net_1x))
    return bar_part(f"(e) at least {MIN_TRADES} trades.", count, count >= MIN_TRADES)


def clears_bar(ledger_1x: pd.DataFrame, ledger_2x: pd.DataFrame, n_boot: int | None = None) -> dict:
    """Judge one set of trades against the five-part bar from the log entry.

    ledger_1x and ledger_2x are the same trades at 1x and 2x costs; each needs
    the columns net and nq_notional (the first leg's dollar size).
    Gives back every part with its number and pass or fail, the adjusted
    interval in dollars and in basis points, and "cleared": True only if all
    five parts pass. n_boot is only for tests; left out, it is 100,000.
    """
    n_boot = n_boot or BAR_RESAMPLES
    net_1x = numbers(ledger_1x, "net")
    net_2x = numbers(ledger_2x, "net")
    net_bp = in_bp(net_1x, numbers(ledger_1x, "nq_notional"))
    interval_dollars = adjusted_interval(net_1x, n_boot)
    interval_bp = adjusted_interval(net_bp, n_boot)

    parts = {
        "a_mean_net_above_zero_in_dollars_and_bp": part_a(net_1x, net_bp),
        "b_adjusted_interval_above_zero": part_b(interval_dollars),
        "c_total_net_2x_above_zero": part_c(net_2x),
        "d_best_5pct_at_most_half_of_profit": part_d(net_1x),
        "e_at_least_100_trades": part_e(net_1x),
    }
    return {
        "parts": parts,
        "level": BAR_LEVEL,
        "resamples": n_boot,
        "seed": BAR_SEED,
        "adjusted_interval_dollars": interval_dollars,
        "adjusted_interval_bp": interval_bp,
        "cleared": all(part["passed"] for part in parts.values()),
    }


def rank_candidates(rows: list[dict]) -> list[str]:
    """Names of the variants that cleared the bar, best first, at most three.

    "Best" is the highest lower end of the adjusted interval in basis points.
    The primary is shown in the table for comparison but is not a variant.
    """
    cleared = [row for row in rows if row["cleared"] and row["name"] != PRIMARY.name]
    ranked = sorted(cleared, key=lambda row: row["adjusted_interval_low_bp"], reverse=True)
    return [row["name"] for row in ranked[:MAX_CANDIDATES]]


# ---- one summary row per variant ----


def split_at_micro_launch(table: pd.DataFrame) -> dict:
    """Total net at 1x and 2x for trades entered before 2019-05-01 and for trades entered from then on."""
    entered_before = pd.to_datetime(table["entry_time"]) < pd.Timestamp(MICRO_LAUNCH)
    split = {}
    for costs in ["1x", "2x"]:
        net = numbers(table, f"net_{costs}")
        split[f"total_net_{costs}_before_2019_05_01"] = float(net[entered_before].sum())
        split[f"total_net_{costs}_from_2019_05_01"] = float(net[~entered_before].sum())
    return split


def summary_row(variant: Variant, panel: pd.DataFrame, result: dict) -> dict:
    """Everything reported about one variant: what it is, its headline numbers and the bar."""
    table = result["table"]
    params = params_for(variant)
    bar = clears_bar(result["ledger_1x"], result["ledger_2x"])
    years = years_of_data(panel, params)
    reasons = exit_reason_counts(table)
    notional = numbers(table, "nq_notional")
    passed = [part["passed"] for part in bar["parts"].values()]

    row = {
        "code": variant.code,
        "name": variant.name,
        "changes": variant.changes,
        "window": variant.window,
        "pct": variant.pct,
        "exits": exits_in_words(variant),
        "pair": variant.pair,
        "first_leg": params.first_leg,
        "first_usable_signal_day": panel_facts(panel, params)["first_usable_signal_day"],
        "trades": int(len(table)),
        "trades_per_year": len(table) / years if years > 0 else None,
        "first_trade_entry": date_text(table["entry_time"].min() if len(table) else None),
        "last_trade_exit": date_text(table["exit_time"].max() if len(table) else None),
        "exits_target": reasons["target"],
        "exits_stop": reasons["stop"],
        "exits_time": reasons["time"],
        "mean_net_1x": mean_median_total(numbers(table, "net_1x"))["mean"],
        "total_net_1x": float(numbers(table, "net_1x").sum()),
        "mean_net_2x": mean_median_total(numbers(table, "net_2x"))["mean"],
        "total_net_2x": float(numbers(table, "net_2x").sum()),
        "mean_net_bp_1x": mean_median_total(in_bp(numbers(table, "net_1x"), notional))["mean"],
        "mean_net_bp_2x": mean_median_total(in_bp(numbers(table, "net_2x"), notional))["mean"],
        "adjusted_interval_low": bar["adjusted_interval_dollars"][0],
        "adjusted_interval_high": bar["adjusted_interval_dollars"][1],
        "adjusted_interval_low_bp": bar["adjusted_interval_bp"][0],
        "adjusted_interval_high_bp": bar["adjusted_interval_bp"][1],
        "bar_a": passed[0],
        "bar_b": passed[1],
        "bar_c": passed[2],
        "bar_d": passed[3],
        "bar_e": passed[4],
        "cleared": bar["cleared"],
    }
    row.update(split_at_micro_launch(table))
    row.update(result["counts"])
    row["bar"] = bar  # the full detail; kept in the summary file, left out of the table
    return row


# ---- running everything ----


def run_everything() -> list[tuple[Variant, pd.DataFrame, dict]]:
    """Run the primary and then each of the 11 variants once, all in memory."""
    loaded = {}  # prices for each pair are loaded once and shared
    finished = []
    for variant in [PRIMARY] + VARIANTS:
        if variant.pair not in loaded:
            loaded[variant.pair] = inputs_for(variant)
        panel, ref = loaded[variant.pair]
        finished.append((variant, panel, table_for(variant, panel, ref)))
    return finished


def refuse_second_run(summary_path: Path, rerun_reason: str | None) -> None:
    """Stop if the variants were already run, unless a reason for running again was given."""
    if summary_path.exists() and not rerun_reason:
        raise SystemExit(
            f"The variants were already run ({summary_path} exists). Each is meant to run exactly once. "
            'To run again, say why: --rerun "reason". The reason is written into the research log.'
        )


def output_paths(out_dir: Path) -> dict[str, Path]:
    """Where the summary, the table and the chart go."""
    return {
        "summary": out_dir / "variants_summary.json",
        "table": out_dir / "variants_table.csv",
        "chart": out_dir / "variants_mean_bp.png",
    }


def trades_path(variant: Variant, out_dir: Path) -> Path:
    """Where one variant's trade ledger goes."""
    return out_dir / f"dev_{variant.name}_trades.csv"


def build_summary(rows: list[dict], primary_rows: dict, rerun_reason: str | None) -> dict:
    """Everything that goes into the summary file."""
    return {
        "what": "Track A: the committed primary and the 11 pre-registered variants, development data only.",
        "period": "dev",
        "rerun_reason": rerun_reason or None,
        "primary_check": {
            "what": "the primary re-run in memory equals the committed trade files row for row",
            "etf_rows_matched": primary_rows["etf"],
            "futures_rows_matched": primary_rows["futures"],
        },
        "bar": {
            "tries": BAR_TRIES,
            "level": BAR_LEVEL,
            "resamples": BAR_RESAMPLES,
            "seed": BAR_SEED,
            "method": "percentile bootstrap over trades",
            "max_candidates": MAX_CANDIDATES,
        },
        "readings": READINGS,
        "rows": rows,
        "candidates": rank_candidates(rows),
    }


def table_frame(rows: list[dict]) -> pd.DataFrame:
    """The rows as a flat table for the CSV file (without each row's nested bar detail)."""
    flat_rows = [{key: value for key, value in row.items() if key != "bar"} for row in rows]
    return pd.DataFrame(flat_rows)


def chart_mean_bp(rows: list[dict], path: Path) -> None:
    """One dot per row: mean net per trade at 1x costs in basis points, with the adjusted interval as a bar."""
    figure, axes = new_chart(
        "Track A primary and variants, development data: mean net per trade at 1x costs",
        "basis points of the first leg",
    )
    for position, row in enumerate(rows):
        mean, low, high = row["mean_net_bp_1x"], row["adjusted_interval_low_bp"], row["adjusted_interval_high_bp"]
        if mean is None or low is None:
            continue
        below, above = max(0.0, mean - low), max(0.0, high - mean)
        axes.errorbar(
            position, mean, yerr=[[below], [above]], fmt="o", color=BLUE, ecolor=BLUE, elinewidth=2, capsize=4, markersize=8
        )
    axes.set_xticks(range(len(rows)))
    axes.set_xticklabels([f"{row['code']} {row['name']}" for row in rows], rotation=45, ha="right")
    axes.set_xlabel(
        f"dot = mean; line = bootstrap interval at the {BAR_LEVEL:.2%} level (adjusted for {BAR_TRIES} tries)",
        color=SOFT_TEXT,
    )
    save_chart(figure, path)


def write_files(finished: list, rows: list[dict], summary: dict, out_dir: Path, paths: dict[str, Path]) -> None:
    """Write each variant's ledger, then the summary, the table and the chart."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for variant, _, result in finished:
        if variant.name != PRIMARY.name:  # the primary's ledger is already committed one folder up
            result["table"].to_csv(trades_path(variant, out_dir), index=False)
    paths["summary"].write_text(json.dumps(to_plain(summary), indent=2, allow_nan=False), encoding="utf-8")
    table_frame(rows).to_csv(paths["table"], index=False)
    chart_mean_bp(rows, paths["chart"])


# ---- the research-log entry ----

READINGS = [
    "V09 and V10 run the primary's code with the time exit at 1 or 5 days and the target and stop switched off, "
    "so every exit is labelled time.",
    "The variants were run on the ETF prices only; no futures cross-check was run for them.",
    "Basis points are of the first leg's notional: 10 contracts x its dollars per point x its index level on "
    "the signal day (MNQ and NQ=F; for V11, M2K and ^RUT). The trade files keep the column name nq_notional "
    "for it, also for V11.",
    "Part (d) is marked failed when total net profit at 1x is zero or negative (the share is not defined); "
    "part (a) fails in every such case anyway.",
    "The interval's lower end in basis points comes from bootstrapping the basis-points-per-trade values with "
    "the same level, resamples and seed as the dollar interval.",
    "Candidates are ranked among the 11 variants only; the primary row is there for comparison.",
    "The split at 2019-05-01 goes by entry date.",
    "Trades per year = trades / years from the variant's first usable signal day (row window+1) to the last "
    "day of data.",
]


def yes_no(passed: bool) -> str:
    """A pass or fail flag as a word."""
    return "pass" if passed else "fail"


def row_sentence(row: dict) -> str:
    """One row of the table as a plain sentence for the log, with no opinion in it."""
    return (
        f"{row['code']} {row['name']} ({row['changes']}): {row['trades']} trades, "
        f"{plain_number(row['trades_per_year'])} a year "
        f"(target {row['exits_target']}, stop {row['exits_stop']}, time {row['exits_time']}); "
        f"mean net {money(row['mean_net_1x'])} at 1x and {money(row['mean_net_2x'])} at 2x; "
        f"total net {money(row['total_net_1x'])} at 1x and {money(row['total_net_2x'])} at 2x; "
        f"mean net {plain_number(row['mean_net_bp_1x'])} bp at 1x and {plain_number(row['mean_net_bp_2x'])} bp at 2x; "
        f"adjusted interval {money(row['adjusted_interval_low'])} to {money(row['adjusted_interval_high'])}, "
        f"lower end {plain_number(row['adjusted_interval_low_bp'])} bp; "
        f"bar a {yes_no(row['bar_a'])}, b {yes_no(row['bar_b'])}, c {yes_no(row['bar_c'])}, "
        f"d {yes_no(row['bar_d'])}, e {yes_no(row['bar_e'])}; cleared: {'yes' if row['cleared'] else 'no'}; "
        f"total net at 1x {money(row['total_net_1x_before_2019_05_01'])} before 2019-05-01 "
        f"and {money(row['total_net_1x_from_2019_05_01'])} from then."
    )


def candidates_sentence(candidates: list[str]) -> str:
    """Say which variants cleared the bar, in rank order, or that none did."""
    if not candidates:
        return "Variants that cleared all five parts of the bar: none."
    return (
        "Variants that cleared all five parts of the bar, ranked by the lower end of the adjusted interval "
        "in basis points (at most three go forward): " + ", ".join(candidates) + "."
    )


def result_text(summary: dict, finished: list, out_dir: Path, paths: dict[str, Path]) -> str:
    """The Result field of the log entry: all 12 rows, the candidates and the file paths."""
    check = summary["primary_check"]
    lines = [
        "Development data only. Before the variants ran, the primary was re-run in memory through the same "
        f"code and matched the committed trade files row for row ({check['etf_rows_matched']} ETF rows, "
        f"{check['futures_rows_matched']} futures rows). All 12 rows, winners and losers alike:"
    ]
    lines += [f"  - {row_sentence(row)}" for row in summary["rows"]]
    ledgers = ", ".join(shown(trades_path(variant, out_dir)) for variant, _, _ in finished if variant.name != PRIMARY.name)
    lines.append(
        f"  - {candidates_sentence(summary['candidates'])} "
        f"Files: {shown(paths['summary'])}, {shown(paths['table'])}, {shown(paths['chart'])}; ledgers: {ledgers}."
    )
    return "\n".join(lines)


def rule_text(rerun_reason: str | None) -> str:
    """The Exact rule field of the log entry: what was run, how it was read, and any re-run reason."""
    text = (
        "As pre-registered in the entry 'Pre-registration of 11 Track A variants' (2026-12-17), each variant "
        "run once, with the bar fixed there. Code: src/quantdesk/track_a/variants.py. "
        "Readings made when coding it: " + " ".join(f"({i}) {reading}" for i, reading in enumerate(READINGS, start=1))
    )
    if rerun_reason:
        text += f" THIS IS A RE-RUN. Reason given: {rerun_reason}"
    return text


def data_text(finished: list) -> str:
    """The Data field of the log entry: what was loaded for each pair and the dates it covers."""
    seen = {}
    for variant, panel, _ in finished:
        if variant.pair not in seen:
            pair = PAIRS[variant.pair]
            seen[variant.pair] = (
                f"{', '.join(pair.tickers.values())} daily bars ({len(panel)} days, {date_text(panel.index[0])} to "
                f"{date_text(panel.index[-1])}) with {pair.level_ticker} and {FUT_TICKERS['es']} closes for sizing"
            )
    return (
        "Yahoo, development period only. " + "; ".join(seen.values()) + ". "
        f"No price dated after {DEV_END} was read. Costs: $1.00 plus one tick per contract per side, at 1x and 2x."
    )


# ---- the run ----


def run_all(out_dir: Path = VARIANTS_DIR, log_path: Path = LOG_PATH, rerun_reason: str | None = None) -> dict[str, Path]:
    """Run the primary and the 11 variants once, write every file, then add one research-log entry."""
    out_dir = Path(out_dir)
    paths = output_paths(out_dir)
    refuse_second_run(paths["summary"], rerun_reason)
    primary_rows = check_primary_unmoved()  # stops here, before anything is written, if the primary moved

    finished = run_everything()
    rows = [summary_row(variant, panel, result) for variant, panel, result in finished]
    summary = build_summary(rows, primary_rows, rerun_reason)

    write_files(finished, rows, summary, out_dir, paths)
    append_entry(
        title="Track A: the 11 pre-registered variants, development data",
        hypothesis="Unchanged from the variants pre-registration entry of 2026-12-17.",
        rule=rule_text(rerun_reason),
        data=data_text(finished),
        result=result_text(summary, finished, out_dir, paths),
        skeptic="pending",
        log_path=log_path,
    )
    return paths


def parse_arguments() -> argparse.Namespace:
    """Read the optional --rerun reason from the command line."""
    parser = argparse.ArgumentParser(description="Run the 11 pre-registered Track A variants on development data, once.")
    parser.add_argument("--rerun", default=None, metavar="REASON", help="why the variants are being run a second time")
    return parser.parse_args()


def main() -> None:
    """Run everything and print where the files went (not the numbers)."""
    arguments = parse_arguments()
    paths = run_all(rerun_reason=arguments.rerun)
    print("Done. One research-log entry has been added. Files:")
    for path in paths.values():
        print(f"  {path}")
    print(f"  {VARIANTS_DIR}/dev_<name>_trades.csv for each of the {len(VARIANTS)} variants")


if __name__ == "__main__":
    main()
