"""The Gapline desk: holds the simulator, the analysis and the paper account, and builds the screen's state.

Two kinds of numbers are on the screen:

- Decision numbers (fit, gap, threshold, checks, hedge, scatter, histogram, the
  math) describe the latest FINISHED bar. They are worked out once when a bar
  closes and then stay still for the whole next bar, so they can be read.
- Live numbers (the forming candle, the ladder, the countdown, open P&L and the
  forming bar's gap so far) change every time the page asks.

Time does not come from the computer's clock in here. Whoever owns the desk
tells it what time it is (advance) or moves it one bar by hand (step), which is
what lets the tests run without waiting.

Auto-trading lives in step(): every time a bar closes, the desk itself checks
the entry rule and, if it passes and nothing is open, opens the paper pair at
that close and closes it one bar later. No person, no browser and no AI is
involved, and nothing ever leaves this program. (A Desk made in code starts with
auto off; the terminal's launcher switches it on unless started with --manual.)

Every closed trade is banked in the paper account, which starts at $1,000. When
the account has nothing left, auto-trading switches itself off and new orders
are refused until the account is reset.
"""

from quantdesk.backtest.costs import CostModel
from quantdesk.terminal import panels
from quantdesk.terminal.analysis import (
    PERCENTILE,
    WINDOW,
    analyse_bar,
    entry_side,
    first_bar_with_full_window,
    move_between,
    moves_table,
)
from quantdesk.terminal.account import START_BALANCE
from quantdesk.terminal.formats import money
from quantdesk.terminal.paper import DEFAULT_SIZE, EMPTY_ACCOUNT, SIZE_NAMES, SIZES, OrderError, PaperBook
from quantdesk.terminal.simulator import BAR_MINUTES, SYMBOLS, Simulator, bar_label
from quantdesk.track_a.model import fit_window, gap

APP_NAME = "Gapline"
BANNER = "SIMULATED DATA · PAPER ONLY"
NO_DEPTH_NOTICE = "No depth data: running on check 1 alone"

CHART_BARS = 60  # finished candles shown on each chart
STRIP_BARS = 90  # finished bars shown on the strips
MAX_CATCH_UP = 3  # if the page was not looking, close at most this many bars at once

MIN_SECONDS_PER_BAR = 1.0
MAX_SECONDS_PER_BAR = 600.0

MODES = [
    {"id": "simulated", "label": "Simulated", "enabled": True},
    {"id": "replay", "label": "Replay (needs data)", "enabled": False},
    {"id": "live", "label": "Live (needs data)", "enabled": False},
]


def checked_speed(seconds_per_bar) -> float:
    """Return the seconds one bar takes as a plain number, or raise ValueError saying what is allowed.

    Zero, negative numbers, "not a number", infinity and text are all refused:
    zero would divide by zero on every request and a negative speed would stop the clock.
    """
    try:
        value = float(seconds_per_bar)
    except (TypeError, ValueError):
        value = float("nan")
    if not MIN_SECONDS_PER_BAR <= value <= MAX_SECONDS_PER_BAR:  # also False for "not a number"
        raise ValueError(
            f"Seconds per bar must be a number from {MIN_SECONDS_PER_BAR:g} to {MAX_SECONDS_PER_BAR:g},"
            f" not {seconds_per_bar}."
        )
    return value


def checked_size(size) -> str:
    """Return the contract choice ("smallest", "micro" or "full"), or raise ValueError if it is none of them."""
    if size not in SIZES:
        raise ValueError(f"Size must be {SIZE_NAMES}, not {size}.")
    return size


class Desk:
    """Everything behind the screen. One Desk is one running terminal."""

    def __init__(self, simulator: Simulator | None = None, cost_model: CostModel | None = None,
                 seconds_per_bar: float = 10.0, auto: bool = False, size: str = DEFAULT_SIZE,
                 start_balance: float = START_BALANCE):
        """Start a desk on a simulator (a default one if none is given) with a fresh paper account.

        auto=True switches automatic paper trading on from the start; `size` is the
        contract choice it trades ("smallest", "micro" or "full"); `start_balance`
        is the paper money the account begins with. Raises ValueError if
        seconds_per_bar, size or start_balance is not usable.
        """
        self.seconds_per_bar = checked_speed(seconds_per_bar)
        self.size = checked_size(size)
        self.auto = bool(auto)
        self.auto_stopped_by_empty = False  # True after an empty account switched auto off by itself
        self.signals_seen = 0  # bars that passed the entry rule since this desk started (or the last reset)
        self.signals_skipped = 0  # of those, bars auto could not trade because a position was open
        self.sim = simulator or Simulator()
        self.book = PaperBook(cost_model, start_balance)
        self.account = self.book.account  # the same account, under a shorter name
        self.fraction = 0.0  # how far through the forming bar we are, 0 to 1
        self.history = []  # the analysis of each recent finished bar, oldest first
        self.last_message = ""
        self._bar_started_at = None  # real time the forming bar opened; set on the first advance()

        bars_so_far = len(self.sim.closed_bars("NQ"))
        if bars_so_far <= first_bar_with_full_window(WINDOW):
            raise ValueError(f"The simulator needs more than {WINDOW + 1} bars of history, it has {bars_so_far}.")
        self._analyse_history()

    # ---- time ----

    def step(self) -> None:
        """Let one 5-minute bar pass.

        In order: the bar closes; a trade whose one full bar is up exits at that
        close; the bar is analysed; and, if auto-trading is on, the entry rule is
        applied to it. All of this happens here, so it does not matter whether
        anyone is watching the screen.
        """
        self.sim.step()
        self.fraction = 0.0
        self._exit_if_due()
        self._analyse_latest_bar()
        self._auto_trade(self.history[-1])

    def step_many(self, bars: int) -> None:
        """Let several bars pass one after another. Each one is checked exactly as step() does."""
        for _ in range(bars):
            self.step()

    def advance(self, now: float) -> None:
        """Bring the desk up to real time `now` (in seconds): close any bars that are due.

        The first call starts the clock. Every bar that falls due is stepped one by
        one, so auto-trading sees each of them. If the program was asleep for a long
        time only a few bars are closed and the clock restarts from now: simulated
        time simply did not pass meanwhile, and no bar is skipped over.
        """
        if self._bar_started_at is None:
            self._bar_started_at = now
        bars_due = int((now - self._bar_started_at) // self.seconds_per_bar)
        for _ in range(min(bars_due, MAX_CATCH_UP)):
            self.step()
        if bars_due > MAX_CATCH_UP:
            self._bar_started_at = now
        else:
            self._bar_started_at += bars_due * self.seconds_per_bar

        self.fraction = (now - self._bar_started_at) / self.seconds_per_bar
        self.sim.set_progress(self.fraction)

    def set_speed(self, seconds_per_bar: float, now: float | None = None) -> None:
        """Change how many real seconds one bar takes. The forming bar keeps its place."""
        self.seconds_per_bar = checked_speed(seconds_per_bar)
        if now is not None:
            self._bar_started_at = now - self.fraction * self.seconds_per_bar

    # ---- automatic paper trading ----

    def set_auto(self, on: bool, size: str | None = None) -> None:
        """Switch automatic paper trading on or off, and optionally choose the contract size it trades.

        Switching it off does not close an open position: that one still exits after its one bar.
        Raises ValueError for a size it does not know, and OrderError when asked to
        switch on while the paper account is empty. Either way nothing is changed.
        """
        new_size = self.size if size is None else checked_size(size)
        if on and self.account.is_empty:
            raise OrderError(EMPTY_ACCOUNT)
        self.size = new_size
        self.auto = bool(on)

    def _auto_trade(self, analysis) -> None:
        """Apply the entry rule to the bar that just closed and, with auto on, act on it.

        Enters at that bar's closing prices and books the exit for the next bar's
        close: one full 5-minute bar, as the rule says. Only one position at a time,
        so a signal that arrives while something is open is counted as skipped.
        """
        side = entry_side(analysis.checks, analysis.gap)
        if side is None:
            return
        self.signals_seen += 1
        if not self.auto:
            return
        if self.book.position is not None:
            self.signals_skipped += 1
            return
        nq_close = self.sim.closed_bars("NQ")[analysis.index].close
        es_close = self.sim.closed_bars("ES")[analysis.index].close
        pair = self._open(side, self.size, nq_close, es_close, analysis.index, analysis.index + 1, "auto")
        self.last_message = f"Auto paper fill at the close of bar {bar_label(analysis.index)}: {pair}"

    def _exit_if_due(self) -> None:
        """Close the open position at the bar that just closed, if that is the bar it was booked to exit on."""
        closed = self.sim.closed_bars("NQ")[-1]
        position = self.book.position
        if position is None or position.exit_bar is None or closed.index < position.exit_bar:
            return
        es_close = self.sim.closed_bars("ES")[-1].close
        self.book.close(closed.close, es_close, bar_label(closed.index), "one full bar", closed.index)
        self.last_message = f"Exited at the close of bar {bar_label(closed.index)}, one full bar after entry"
        self._stop_if_account_is_empty()

    def _stop_if_account_is_empty(self) -> None:
        """After a trade closes: if the account has nothing left, switch auto-trading off and say so.

        The desk remembers that auto was on, so that resetting the account can switch it back on.
        """
        if not self.account.is_empty:
            return
        if self.auto:
            self.auto = False
            self.auto_stopped_by_empty = True
        self.last_message = "The paper account is empty: no new orders until it is reset"

    def reset_account(self, start_balance: float | None = None) -> str:
        """Put the paper account back to its starting money and clear the trade history and counters.

        A new starting balance is optional. If auto-trading had switched itself off
        because the account emptied, it comes back on. Raises OrderError while a
        position is open and ValueError for an unusable balance; then nothing changes.
        """
        self.book.reset(start_balance)
        self.signals_seen = 0
        self.signals_skipped = 0
        self.last_message = f"Paper account reset to {money(self.account.start_balance)}"
        if self.auto_stopped_by_empty:
            self.auto = True
            self.auto_stopped_by_empty = False
            self.last_message += "; auto-trade is back on"
        return self.last_message

    def _open(self, side: str, size: str, nq_price: float, es_price: float,
              entry_bar: int, exit_bar: int | None, source: str) -> str:
        """Open the pair with the hedge quantity shown on the screen. Returns words for it, e.g. 'buy 1 NQ, sell 2 ES'."""
        hedge_keys = {"smallest": "smallest_rounded", "micro": "micro_rounded", "full": "rounded"}
        if size not in hedge_keys:
            raise OrderError(f"Unknown size '{size}'. Use {SIZE_NAMES}.")
        es_contracts = self._hedge[hedge_keys[size]]
        self.book.open(side, size, es_contracts, nq_price, es_price, bar_label(entry_bar), exit_bar, entry_bar, source)
        return panels.pair_text(side, size, es_contracts)

    # ---- paper orders ----

    def order(self, side: str, size: str = DEFAULT_SIZE, auto_exit: bool = True) -> str:
        """Take a paper order: "buy", "sell" or "flatten". Returns a line saying what happened.

        buy = buy NQ and short the hedge quantity of ES; sell = the reverse. Fills
        are at the simulator's latest prices. With auto_exit the pair is held for
        one full 5-minute bar: it exits at the close of the bar AFTER the one the
        order was placed in, however late in that bar the order came. Without it
        the pair is held until flattened. Raises OrderError for anything else,
        and for a buy or sell when the paper account is empty.
        """
        nq_price = self.sim.price("NQ")
        es_price = self.sim.price("ES")
        forming_index = self.sim.forming_bar("NQ").index
        label = bar_label(forming_index)

        if side == "flatten":
            trade = self.book.close(nq_price, es_price, label, "flatten", forming_index)
            message = "Already flat" if trade is None else f"Flattened in bar {label}"
            self.last_message = message
            self._stop_if_account_is_empty()
            return message

        exit_bar = forming_index + 1 if auto_exit else None
        pair = self._open(side, size, nq_price, es_price, forming_index, exit_bar, "manual")
        self.last_message = f"Paper fill in bar {label}: {pair}"
        return self.last_message

    # ---- the screen ----

    def snapshot(self) -> dict:
        """Everything the page needs to draw one frame, as plain JSON-ready data."""
        self.book.mark(self.sim.price("NQ"), self.sim.price("ES"))

        view = dict(self._closed_view)  # the decision numbers, fixed until the next bar closes
        view["math"] = view["math"] + [panels.pnl_math_block(self.book)]
        view.update({
            "app": APP_NAME,
            "banner": BANNER,
            "modes": MODES,
            "mode": "simulated",
            "depth_available": self.sim.with_depth,
            "notice": "" if self.sim.with_depth else NO_DEPTH_NOTICE,
            "depth_note": panels.DEPTH_NOTE if self.sim.with_depth else "",
            "params": {"window": WINDOW, "percentile": PERCENTILE, "bar_minutes": BAR_MINUTES},
            "clock": self._clock_view(),
            "charts": panels.charts_panel(self.sim, self._markers(), CHART_BARS),
            "ladders": panels.ladders_panel(self.sim),
            "forming": self._forming_view(),
            "ticket": panels.ticket_panel(self.book, self._hedge),
            "account": panels.account_panel(self.book, self.auto, self.auto_stopped_by_empty),
            "pnl": panels.pnl_panel(self.book),
            "session": panels.session_panel(self.book),
            "trades": panels.trades_panel(self.book),
            "auto": panels.auto_panel(self.auto, self.size, self.sim.with_depth, self.book,
                                      self.signals_seen, self.signals_skipped),
            "message": self.last_message,
        })
        return view

    # ---- inside ----

    def _tables(self):
        """The moves of every finished bar and, when there is depth data, the depth at each close."""
        moves = moves_table(self.sim.closes("NQ"), self.sim.closes("ES"), self.sim.closes("ZN"))
        return moves, self.sim.depth_history()

    def _analyse_history(self) -> None:
        """At start-up: analyse the most recent finished bars so the strips are not empty."""
        moves, depths = self._tables()
        last = len(moves) - 1
        first = max(first_bar_with_full_window(WINDOW), last - STRIP_BARS + 1)
        for t in range(first, last + 1):
            self.history.append(analyse_bar(moves, depths, t))
        self._after_close(moves)

    def _analyse_latest_bar(self) -> None:
        """After a bar closes: analyse it and add it to the recent history."""
        moves, depths = self._tables()
        self.history.append(analyse_bar(moves, depths, len(moves) - 1))
        self.history = self.history[-STRIP_BARS:]
        self._after_close(moves)

    def _after_close(self, moves) -> None:
        """Rebuild everything that only changes when a bar closes."""
        latest = self.history[-1]
        t = latest.index
        before = {symbol: self.sim.closed_bars(symbol)[t - 1].close for symbol in SYMBOLS}
        now = {symbol: self.sim.closed_bars(symbol)[t].close for symbol in SYMBOLS}

        self._hedge = panels.hedge_panel(latest, now["NQ"], now["ES"])
        self._closed_view = {
            "bar": {"label": bar_label(t), "gap": panels.rounded(latest.gap),
                    "threshold": panels.rounded(latest.fit.threshold)},
            "fit": {"a": panels.rounded(latest.fit.a, 4), "b1": panels.rounded(latest.fit.b1, 4),
                    "b2": panels.rounded(latest.fit.b2, 4), "threshold": panels.rounded(latest.fit.threshold, 3)},
            "strips": panels.strips_panel(self.history, STRIP_BARS),
            "scatter": panels.scatter_panel(latest, moves[t - WINDOW : t, 0]),
            "histogram": panels.histogram_panel(latest),
            "checks": panels.checks_panel(latest),
            "q_inputs": panels.q_inputs_panel(latest),
            "signal": panels.signal_panel(latest, self._hedge, self.sim.with_depth),
            "hedge": self._hedge,
            "math": panels.math_panel(latest, before, now, self._hedge),
        }
        # The rule the forming bar is measured against: the 663 finished bars before it.
        recent = moves[-WINDOW:]
        self._forming_fit = fit_window(recent[:, 0], recent[:, 1], recent[:, 2], PERCENTILE)

    def _markers(self) -> dict:
        """Bar index -> "buy" or "sell" for each recent bar where a signal fired."""
        return {a.index: a.side for a in self.history if a.signal}

    def _forming_view(self) -> dict:
        """The forming bar's gap so far, measured against the rule fitted on the finished bars before it."""
        moves = []
        for symbol in SYMBOLS:
            last_close = self.sim.closed_bars(symbol)[-1].close
            moves.append(move_between(last_close, self.sim.price(symbol)))
        gap_so_far = gap(self._forming_fit, moves[0], moves[1], moves[2])
        return {
            "label": bar_label(self.sim.forming_bar("NQ").index),
            "gap": panels.rounded(gap_so_far),
            "threshold": panels.rounded(self._forming_fit.threshold),
        }

    def _clock_view(self) -> dict:
        """Which bar is forming and how long until it closes, in simulated and in real seconds."""
        left = 1.0 - self.fraction
        sim_seconds_left = int(round(left * BAR_MINUTES * 60))
        return {
            "bar_label": bar_label(self.sim.forming_bar("NQ").index),
            "fraction": panels.rounded(self.fraction, 3),
            "seconds_per_bar": self.seconds_per_bar,
            "sim_seconds_left": sim_seconds_left,
            "countdown": f"{sim_seconds_left // 60}:{sim_seconds_left % 60:02d}",
            "real_seconds_left": panels.rounded(left * self.seconds_per_bar, 1),
        }


__all__ = ["Desk", "OrderError", "APP_NAME", "BANNER", "NO_DEPTH_NOTICE"]
