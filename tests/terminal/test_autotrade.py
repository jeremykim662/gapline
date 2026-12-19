"""Tests for the headless auto-trading script. No web server, no waiting, and files go to tmp_path only."""

import ast
import csv
from pathlib import Path

import pytest

import quantdesk.terminal as terminal_package
from quantdesk.config import DATA_DIR
from quantdesk.terminal import autotrade
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk

BARS = 300


def read_rows(path):
    """The rows of a trades CSV as dictionaries."""
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def desk_rows(desk):
    """The desk's finished trades in the same shape as the CSV's key columns."""
    rows = []
    for trade in desk.book.trades:
        nq_leg, es_leg = trade.legs
        rows.append((trade.entry_time, trade.exit_time, trade.meta["side"], nq_leg.entry_price, nq_leg.exit_price,
                     es_leg.contracts, es_leg.entry_price, es_leg.exit_price))
    return rows


def csv_key_rows(rows):
    """The same key columns read back from the CSV."""
    return [(row["entry_time"], row["exit_time"], row["side"], float(row["nq_entry"]), float(row["nq_exit"]),
             int(row["es_contracts"]), float(row["es_entry"]), float(row["es_exit"])) for row in rows]


# ---- the run ----


def test_the_headless_run_makes_the_same_trades_as_a_desk_with_auto_on(tmp_path, capsys):
    out = tmp_path / "trades.csv"

    summary = autotrade.run(bars=BARS, seed=1, out=out)

    desk = Desk(Simulator(seed=1), auto=True)
    desk.step_many(BARS)
    assert summary["trades"] == len(desk.book.trades) >= 5
    assert csv_key_rows(read_rows(out)) == desk_rows(desk)
    assert summary["bars"] == BARS


def test_the_same_seed_gives_the_same_run_every_time(tmp_path, capsys):
    first = autotrade.run(bars=BARS, seed=3, out=tmp_path / "one.csv")
    first_printed = capsys.readouterr().out
    second = autotrade.run(bars=BARS, seed=3, out=tmp_path / "two.csv")
    second_printed = capsys.readouterr().out

    def without_file_name(printed):
        """Everything printed except the one line that names the CSV file."""
        return [line for line in printed.splitlines() if not line.startswith("Trades added to")]

    assert first == second
    assert without_file_name(first_printed) == without_file_name(second_printed)
    assert len(without_file_name(first_printed)) == len(first_printed.splitlines()) - 1
    assert read_rows(tmp_path / "one.csv") == read_rows(tmp_path / "two.csv")
    assert autotrade.run(bars=BARS, seed=4, out=tmp_path / "three.csv") != first


def test_it_prints_one_line_per_trade_and_then_a_summary(tmp_path, capsys):
    summary = autotrade.run(bars=BARS, seed=1, out=tmp_path / "trades.csv")
    printed = capsys.readouterr().out
    lines = printed.strip().splitlines()

    trade_lines = [line for line in lines if " gross " in line and " net " in line and "->" in line]
    assert len(trade_lines) == summary["trades"]
    for line in trade_lines:
        assert ("BUY " in line) != ("SELL " in line)  # exactly one direction, in capitals
        assert "costs" in line
    for words in ("Bars run", "Signals seen", "Trades", "Win rate", "gross", "net", "twice"):
        assert words in printed
    assert "simulated" in lines[-1].lower()
    assert "says nothing about real markets" in lines[-1]


def test_the_summary_numbers_add_up(tmp_path, capsys):
    summary = autotrade.run(bars=BARS, seed=1, out=tmp_path / "trades.csv")
    rows = read_rows(tmp_path / "trades.csv")

    gross = sum(float(row["gross"]) for row in rows)
    cost = sum(float(row["cost"]) for row in rows)
    wins = sum(float(row["net"]) > 0 for row in rows)

    assert summary["total_gross"] == pytest.approx(gross)
    assert summary["total_net"] == pytest.approx(gross - cost)
    assert summary["total_net_double_cost"] == pytest.approx(gross - 2 * cost)
    assert summary["mean_net"] == pytest.approx((gross - cost) / len(rows))
    assert summary["win_rate"] == pytest.approx(wins / len(rows))
    assert summary["signals"] >= summary["trades"]
    for row in rows:
        assert float(row["net"]) == pytest.approx(float(row["gross"]) - float(row["cost"]))
        assert row["source"] == "auto"


def test_trades_are_appended_to_the_csv_with_one_header(tmp_path, capsys):
    out = tmp_path / "deep" / "folder" / "trades.csv"  # the folder does not exist yet

    first = autotrade.run(bars=BARS, seed=1, out=out)
    second = autotrade.run(bars=BARS, seed=2, out=out)

    rows = read_rows(out)
    assert len(rows) == first["trades"] + second["trades"]
    assert {row["seed"] for row in rows} == {"1", "2"}
    assert out.read_text().count("entry_time") == 1


def test_micro_and_no_depth_options(tmp_path, capsys):
    micro = autotrade.run(bars=BARS, seed=1, size="micro", start_balance=1_000_000.0, out=tmp_path / "micro.csv")
    no_depth = autotrade.run(bars=BARS, seed=1, with_depth=False, out=tmp_path / "no_depth.csv")
    printed = capsys.readouterr().out

    assert {row["nq_symbol"] for row in read_rows(tmp_path / "micro.csv")} == {"MNQ"}
    assert micro["trades"] > 0
    assert no_depth["trades"] > micro["trades"]  # check 1 alone lets more bars through
    assert {row["depth"] for row in read_rows(tmp_path / "no_depth.csv")} == {"no"}
    assert "check 1 alone" in printed


def test_a_run_with_no_bars_makes_no_trades_and_still_ends_with_the_warning(tmp_path, capsys):
    summary = autotrade.run(bars=0, seed=1, out=tmp_path / "trades.csv")
    printed = capsys.readouterr().out

    assert summary["trades"] == 0
    assert summary["win_rate"] is None
    assert "says nothing about real markets" in printed.strip().splitlines()[-1]


# ---- the $1,000 account in the headless run ----


def test_the_default_run_trades_the_smallest_size_on_a_1000_dollar_account(tmp_path, capsys):
    summary = autotrade.run(bars=BARS, seed=1, out=tmp_path / "trades.csv")
    rows = read_rows(tmp_path / "trades.csv")

    assert {(row["size"], row["nq_symbol"], abs(int(row["nq_contracts"]))) for row in rows} == {("smallest", "MNQ", 1)}
    assert summary["start_balance"] == 1000.0
    assert summary["end_balance"] == pytest.approx(1000.0 + sum(float(row["net"]) for row in rows))
    assert summary["generated"] == pytest.approx(summary["end_balance"] - 1000.0)
    assert summary["generated_percent"] == pytest.approx(summary["generated"] / 10)
    assert summary["max_drawdown"] > 0
    assert summary["stopped_early"] is False


def test_the_csv_has_the_balance_after_each_trade(tmp_path, capsys):
    summary = autotrade.run(bars=BARS, seed=1, out=tmp_path / "trades.csv")
    rows = read_rows(tmp_path / "trades.csv")

    balance = 1000.0
    for row in rows:
        balance += float(row["net"])
        assert float(row["balance_after"]) == pytest.approx(balance)
    assert float(rows[-1]["balance_after"]) == pytest.approx(summary["end_balance"])


def test_the_summary_prints_the_account(tmp_path, capsys):
    autotrade.run(bars=BARS, seed=1, out=tmp_path / "trades.csv")
    printed = capsys.readouterr().out

    for words in ("Starting balance", "Ending balance", "Money generated", "Max drawdown", "%"):
        assert words in printed
    assert "$1,000.00" in printed
    assert "says nothing about real markets" in printed.strip().splitlines()[-1]


def test_the_run_stops_when_the_account_empties(tmp_path, capsys):
    out = tmp_path / "trades.csv"

    summary = autotrade.run(bars=2000, seed=1, start_balance=30.0, out=out)
    printed = capsys.readouterr().out
    rows = read_rows(out)

    assert summary["stopped_early"] is True
    assert summary["bars"] < 2000  # it did not carry on
    assert summary["end_balance"] <= 0
    assert summary["end_balance"] == pytest.approx(30.0 + sum(float(row["net"]) for row in rows))
    assert summary["trades"] == len(rows)
    assert "the paper account is empty" in printed
    assert f"after {summary['bars']} bars" in printed
    assert "says nothing about real markets" in printed.strip().splitlines()[-1]


def test_a_csv_from_before_the_balance_column_is_kept_and_a_new_file_started(tmp_path, capsys):
    out = tmp_path / "trades.csv"
    out.write_text("seed,depth,size\n1,yes,full\n")  # an older file with other columns

    autotrade.run(bars=BARS, seed=1, out=out)
    printed = capsys.readouterr().out

    kept = [path for path in tmp_path.iterdir() if path != out]
    assert len(kept) == 1
    assert kept[0].read_text() == "seed,depth,size\n1,yes,full\n"
    assert "balance_after" in out.read_text().splitlines()[0]
    assert kept[0].name in printed


# ---- the command line ----


def test_the_command_line_passes_its_options_through(tmp_path, capsys):
    out = tmp_path / "cli.csv"

    autotrade.main(["--bars", "120", "--seed", "1", "--micro", "--no-depth", "--out", str(out)])

    rows = read_rows(out)
    assert len(rows) > 0
    assert {row["nq_symbol"] for row in rows} == {"MNQ"}
    assert {row["depth"] for row in rows} == {"no"}


def test_the_default_csv_lives_in_the_git_ignored_data_folder():
    assert autotrade.DEFAULT_OUT == DATA_DIR / "paper" / "gapline_auto_trades.csv"


def test_a_negative_number_of_bars_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        autotrade.main(["--bars", "-5", "--out", str(tmp_path / "x.csv")])
    assert not (tmp_path / "x.csv").exists()


# ---- paper only: no way to reach a network ----

NETWORK_MODULES = {"requests", "httpx", "urllib", "urllib3", "socket", "http", "aiohttp", "websocket",
                   "websockets", "ftplib", "smtplib", "telnetlib", "ssl", "xmlrpc", "yfinance"}
WEB_SERVER_MODULES = {"fastapi", "uvicorn", "starlette"}
WEB_SERVER_FILES = {"server.py", "__main__.py"}  # the only files allowed to serve the local page


def imported_modules(path: Path) -> set[str]:
    """The top-level names of everything a Python file imports."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def terminal_files() -> list[Path]:
    return sorted(Path(terminal_package.__file__).parent.glob("*.py"))


def test_nothing_in_the_terminal_imports_a_networking_library():
    assert len(terminal_files()) >= 9
    for path in terminal_files():
        assert imported_modules(path) & NETWORK_MODULES == set(), f"{path.name} imports a networking library"


def test_only_the_web_server_files_import_the_web_server():
    for path in terminal_files():
        if path.name not in WEB_SERVER_FILES:
            assert imported_modules(path) & WEB_SERVER_MODULES == set(), f"{path.name} imports the web server"
    assert "fastapi" in imported_modules(Path(terminal_package.__file__).parent / "server.py")


def test_the_size_option_and_its_micro_alias(tmp_path, capsys):
    autotrade.main(["--bars", "150", "--seed", "1", "--size", "full", "--start-balance", "100000",
                    "--out", str(tmp_path / "full.csv")])
    autotrade.main(["--bars", "150", "--seed", "1", "--micro", "--start-balance", "100000",
                    "--out", str(tmp_path / "micro.csv")])
    autotrade.main(["--bars", "150", "--seed", "1", "--out", str(tmp_path / "default.csv")])

    assert {row["nq_symbol"] for row in read_rows(tmp_path / "full.csv")} == {"NQ"}
    assert {row["size"] for row in read_rows(tmp_path / "micro.csv")} == {"micro"}
    assert {row["size"] for row in read_rows(tmp_path / "default.csv")} == {"smallest"}
    assert float(read_rows(tmp_path / "full.csv")[0]["balance_after"]) == pytest.approx(
        100_000 + float(read_rows(tmp_path / "full.csv")[0]["net"]))


@pytest.mark.parametrize("bad", ["0", "-5", "nan", "inf", "lots"])
def test_a_starting_balance_that_cannot_work_is_refused_on_the_command_line(tmp_path, bad):
    with pytest.raises(SystemExit):
        autotrade.main([f"--start-balance={bad}", "--out", str(tmp_path / "x.csv")])
    assert not (tmp_path / "x.csv").exists()
