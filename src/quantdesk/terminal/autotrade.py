"""Automatic paper trading with no screen: `.venv/bin/python -m quantdesk.terminal.autotrade --bars 500 --seed 1`

This runs the made-up market bar by bar as fast as the computer can, with no
web server and no waiting. It uses the very same Desk as the terminal with
auto-trading switched on, so the rule here and the rule on the screen cannot
differ: at each bar close, if the entry checks pass and nothing is open, it
opens the paper pair at that close and closes it at the next bar's close.

The trades run a paper account that starts at $1,000. Each closed trade is
added to it after costs, and the run stops early if the account empties.

It prints one line per trade as it happens, then a summary, and adds the trades
to a CSV file. Nothing here talks to a broker or to the internet. The prices are
simulated, so the result says nothing about real markets.

Options:
  --bars N            how many 5-minute bars to run (default 500)
  --seed N            which made-up market (same seed, same bars, same trades)
  --size NAME         smallest (1 MNQ, the default), micro (10 MNQ) or full (1 NQ)
  --micro             the same as --size micro
  --start-balance N   paper dollars the account starts with (default 1000)
  --no-depth          run without order-book data: check 1 alone decides
  --out PATH          the CSV file to add the trades to
"""

import argparse
import csv
from pathlib import Path

from quantdesk.config import DATA_DIR
from quantdesk.terminal.account import START_BALANCE, Account, checked_balance
from quantdesk.terminal.paper import DEFAULT_SIZE, SIZES
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk

DEFAULT_OUT = DATA_DIR / "paper" / "gapline_auto_trades.csv"
COLUMNS = [
    "seed", "depth", "size", "source", "entry_bar", "exit_bar", "entry_time", "exit_time", "side",
    "nq_symbol", "nq_contracts", "nq_entry", "nq_exit", "es_symbol", "es_contracts", "es_entry", "es_exit",
    "gross", "cost", "net", "net_double_cost", "balance_after",
]
WARNING = "These prices are simulated, so this result says nothing about real markets."


def trade_row(desk: Desk, trade, seed: int) -> dict:
    """One finished trade as a row for the CSV file. Dollars are rounded to cents."""
    nq_leg, es_leg = trade.legs
    cost, double_cost = desk.book.costs(trade)
    return {
        "seed": seed,
        "depth": "yes" if desk.sim.with_depth else "no",
        "size": trade.meta["size"],
        "source": trade.meta["source"],
        "entry_bar": trade.meta["entry_bar"],
        "exit_bar": trade.meta["exit_bar"],
        "entry_time": trade.entry_time,
        "exit_time": trade.exit_time,
        "side": trade.meta["side"],
        "nq_symbol": nq_leg.symbol,
        "nq_contracts": nq_leg.contracts,
        "nq_entry": nq_leg.entry_price,
        "nq_exit": nq_leg.exit_price,
        "es_symbol": es_leg.symbol,
        "es_contracts": es_leg.contracts,
        "es_entry": es_leg.entry_price,
        "es_exit": es_leg.exit_price,
        "gross": round(trade.gross, 2),
        "cost": round(cost, 2),
        "net": round(trade.gross - cost, 2),
        "net_double_cost": round(trade.gross - double_cost, 2),
        "balance_after": trade.meta["balance_after"],
    }


def trade_line(row: dict) -> str:
    """One plain line for a finished trade: when, which way, the prices in and out, and the dollars."""
    nq_way, es_way = ("BUY", "sell") if row["side"] == "buy" else ("SELL", "buy")
    return (
        f"bar {row['entry_bar']} {row['entry_time']} -> {row['exit_time']}  "
        f"{nq_way} {abs(row['nq_contracts'])} {row['nq_symbol']} {row['nq_entry']:.2f} -> {row['nq_exit']:.2f}, "
        f"{es_way} {abs(row['es_contracts'])} {row['es_symbol']} {row['es_entry']:.2f} -> {row['es_exit']:.2f}  "
        f"gross {row['gross']:+.2f}  costs {row['cost']:.2f}  net {row['net']:+.2f}"
    )


def summarise(bars: int, signals: int, rows: list[dict], account: Account, stopped_early: bool) -> dict:
    """Add the trades up: how many, how often they made money, the totals, and where the account ended."""
    count = len(rows)
    gross = sum(row["gross"] for row in rows)
    net = sum(row["net"] for row in rows)
    wins = sum(1 for row in rows if row["net"] > 0)
    return {
        "bars": bars,
        "signals": signals,
        "trades": count,
        "win_rate": wins / count if count else None,
        "total_gross": gross,
        "mean_gross": gross / count if count else None,
        "total_net": net,
        "mean_net": net / count if count else None,
        "total_net_double_cost": sum(row["net_double_cost"] for row in rows),
        "start_balance": account.start_balance,
        "end_balance": account.balance,
        "generated": account.money_generated,
        "generated_percent": account.money_generated_percent,
        "max_drawdown": account.max_drawdown,
        "max_drawdown_percent": account.max_drawdown_percent,
        "stopped_early": stopped_early,
    }


def dollars(value: float | None) -> str:
    """A dollar amount with its sign, or a dash when there is nothing to show."""
    return "-" if value is None else f"{value:+,.2f}"


def cash(value: float, sign: bool = False) -> str:
    """Dollars for the account lines, e.g. 1000 -> '$1,000.00', -42.5 -> '-$42.50', and '+$8.00' with sign=True."""
    mark = "-" if value < 0 else ("+" if sign and value > 0 else "")
    return f"{mark}${abs(value):,.2f}"


def print_account(summary: dict) -> None:
    """Print where the paper account started, where it ended, and its worst fall on the way."""
    print(f"Starting balance: {cash(summary['start_balance'])}")
    print(f"Ending balance:   {cash(summary['end_balance'])}")
    print(f"Money generated:  {cash(summary['generated'], sign=True)} ({summary['generated_percent']:+.2f}%)")
    print(f"Max drawdown:     {cash(-summary['max_drawdown'])} ({-summary['max_drawdown_percent']:.2f}% from a high)")


def print_summary(summary: dict, desk: Desk, out: Path) -> None:
    """Print the end-of-run summary. The last line is always the warning about simulated prices."""
    win_rate = "-" if summary["win_rate"] is None else f"{summary['win_rate']:.1%} of trades made money after costs"
    rule = "all three checks" if desk.sim.with_depth else "check 1 alone (no depth data)"
    print()
    print(f"Rule: enter at the close of a bar that passes {rule}; exit one full bar later.")
    print(f"Bars run:      {summary['bars']}")
    print(f"Signals seen:  {summary['signals']}")
    print(f"Trades:        {summary['trades']}")
    print(f"Win rate:      {win_rate}")
    print(f"Total gross:   {dollars(summary['total_gross'])}   (mean per trade {dollars(summary['mean_gross'])})")
    print(f"Total net:     {dollars(summary['total_net'])}   (mean per trade {dollars(summary['mean_net'])}), "
          "after normal costs")
    print(f"Net at twice the costs: {dollars(summary['total_net_double_cost'])}")
    print_account(summary)
    if desk.book.position is not None:
        print("One position was still open when the run ended; it is not counted.")
    print(f"Trades added to {out}")
    print(WARNING)


def set_aside(out: Path) -> Path:
    """Rename an existing CSV to a free name next to it (trades.old-1.csv, ...) and return that name."""
    number = 1
    while out.with_name(f"{out.stem}.old-{number}{out.suffix}").exists():
        number += 1
    kept = out.with_name(f"{out.stem}.old-{number}{out.suffix}")
    out.rename(kept)
    return kept


def needs_header(out: Path) -> bool:
    """Get the CSV ready to be added to. Returns True when it is a new file that needs its header line.

    The folder is made if missing. A file an older version wrote with other
    columns is not mixed with new rows: it is kept under a new name instead.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        return True
    with open(out, newline="") as handle:
        first_line = handle.readline().strip()
    if first_line == ",".join(COLUMNS):
        return False
    kept = set_aside(out)
    print(f"{out.name} had different columns, so it was kept as {kept.name} and a new file was started.")
    return True


def run(bars: int = 500, seed: int = 1, size: str = DEFAULT_SIZE, with_depth: bool = True,
        out: Path = DEFAULT_OUT, start_balance: float = START_BALANCE) -> dict:
    """Run the simulated market for up to `bars` bars with auto-trading on. Returns the summary numbers.

    Prints a line per trade as it closes and adds each one to the CSV at `out`.
    Stops early, and says so, if the paper account empties.
    """
    desk = Desk(Simulator(seed=seed, with_depth=with_depth), auto=True, size=size, start_balance=start_balance)
    out = Path(out)
    write_header = needs_header(out)
    rows = []
    bars_run = 0
    with open(out, "a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if write_header:
            writer.writeheader()
        while bars_run < bars and not desk.account.is_empty:
            trades_before = len(desk.book.trades)
            desk.step()
            bars_run += 1
            for trade in desk.book.trades[trades_before:]:
                row = trade_row(desk, trade, seed)
                writer.writerow(row)
                rows.append(row)
                print(trade_line(row))
    stopped_early = desk.account.is_empty
    if stopped_early:
        print(f"Stopped after {bars_run} bars: the paper account is empty (balance {cash(desk.account.balance)}).")
    summary = summarise(bars_run, desk.signals_seen, rows, desk.account, stopped_early)
    print_summary(summary, desk, out)
    return summary


def whole_number_from_zero(text: str) -> int:
    """Read a count of bars from the command line: a whole number, zero or more."""
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be zero or more")
    return value


def balance_above_zero(text: str) -> float:
    """Read a starting balance from the command line: a finite number above zero."""
    try:
        return checked_balance(float(text))
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be a number above zero, not {text}")


def read_options(arguments: list[str] | None = None) -> argparse.Namespace:
    """Read the command-line options (from `arguments` if given, else from the real command line)."""
    parser = argparse.ArgumentParser(prog="quantdesk.terminal.autotrade",
                                     description="Automatic paper trading on simulated prices, with no screen.")
    parser.add_argument("--bars", type=whole_number_from_zero, default=500, help="how many 5-minute bars to run")
    parser.add_argument("--seed", type=int, default=1, help="seed for the made-up market")
    parser.add_argument("--size", choices=list(SIZES), default=DEFAULT_SIZE, help="contract size to trade")
    parser.add_argument("--micro", action="store_true", help="the same as --size micro")
    parser.add_argument("--start-balance", type=balance_above_zero, default=START_BALANCE,
                        help="paper dollars the account starts with")
    parser.add_argument("--no-depth", action="store_true", help="run without order-book data")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="CSV file to add the trades to")
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> None:
    """Read the options and do the run."""
    options = read_options(arguments)
    run(bars=options.bars, seed=options.seed, size="micro" if options.micro else options.size,
        with_depth=not options.no_depth, out=options.out, start_balance=options.start_balance)


if __name__ == "__main__":
    main()
