"""Start Gapline: `.venv/bin/python -m quantdesk.terminal`, then open http://127.0.0.1:8765

Options:
  --no-depth          run without order-book data (shows the "no depth data" path)
  --seed N            a different made-up market (same seed, same bars)
  --seconds-per-bar N real seconds one 5-minute bar takes (default 10)
  --port N            port to listen on (default 8765)
  --manual            start with automatic paper trading switched OFF (it is on unless you say this)
  --auto              accepted for old commands; auto-trading is already on by default
  --size NAME         smallest (1 MNQ, the default), micro (10 MNQ) or full (1 NQ)
  --micro             the same as --size micro
  --start-balance N   paper dollars the account starts with (default 1000)

The terminal trades the paper account by itself from the moment it starts: no
page needs to be open. Everything is simulated; nothing leaves this computer.
"""

import argparse

import uvicorn

from quantdesk.how_far.desk import HowFarDesk
from quantdesk.how_far.feed import FeedMissing, load_feed
from quantdesk.terminal.account import START_BALANCE
from quantdesk.terminal.paper import DEFAULT_SIZE, SIZES
from quantdesk.terminal.server import HOST, PORT, create_app
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk


def read_options(arguments: list[str] | None = None) -> argparse.Namespace:
    """Read the command-line options (from `arguments` if given, else from the real command line)."""
    parser = argparse.ArgumentParser(prog="quantdesk.terminal", description="Gapline, a simulated paper-trading terminal.")
    parser.add_argument("--no-depth", action="store_true", help="run without order-book data")
    parser.add_argument("--seed", type=int, default=7, help="seed for the made-up market")
    parser.add_argument("--seconds-per-bar", type=float, default=10.0, help="real seconds per 5-minute bar")
    parser.add_argument("--port", type=int, default=PORT, help="port to listen on")
    parser.add_argument("--manual", action="store_true", help="start with automatic paper trading off")
    parser.add_argument("--auto", action="store_true", help="does nothing now: auto-trading is on by default")
    parser.add_argument("--size", choices=list(SIZES), default=DEFAULT_SIZE, help="contract size to trade")
    parser.add_argument("--micro", action="store_true", help="the same as --size micro")
    parser.add_argument("--start-balance", type=float, default=START_BALANCE, help="paper dollars to start with")
    return parser.parse_args(arguments)


def open_how_far(auto: bool, start_balance: float) -> tuple[HowFarDesk | None, str]:
    """Open the second tab's desk. Without saved forecasts, Gapline still starts and the tab says what to do."""
    try:
        return HowFarDesk(load_feed(), auto=auto, start_balance=start_balance), ""
    except FeedMissing as missing:
        return None, str(missing)


def main(arguments: list[str] | None = None) -> None:
    """Build the desk and serve it on this computer only. Stops with a message if an option is unusable."""
    options = read_options(arguments)
    simulator = Simulator(seed=options.seed, with_depth=not options.no_depth)
    try:
        desk = Desk(simulator, seconds_per_bar=options.seconds_per_bar, auto=not options.manual,
                    size="micro" if options.micro else options.size, start_balance=options.start_balance)
    except ValueError as problem:
        raise SystemExit(f"Cannot start Gapline: {problem}")
    print(f"Gapline (simulated data, paper only): http://{HOST}:{options.port}")
    print(f"Paper account: ${desk.account.start_balance:,.2f}. Simulated prices; nothing leaves this computer.")
    if desk.auto:
        print("Automatic paper trading is ON: it enters and exits by itself, with no page open.")
    else:
        print("Automatic paper trading is OFF (--manual): it trades only when you press a button.")
    how_far, problem = open_how_far(auto=not options.manual, start_balance=options.start_balance)
    print(f"How Far tab: http://{HOST}:{options.port}/how-far" if how_far else f"How Far tab: {problem}")
    uvicorn.run(create_app(desk, how_far=how_far, how_far_problem=problem), host=HOST, port=options.port, log_level="warning")


if __name__ == "__main__":
    main()
