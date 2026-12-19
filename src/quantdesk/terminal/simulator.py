"""Made-up market data for Gapline: 5-minute bars for NQ, ES and ZN, plus an order book.

Nothing here is a real price. The simulator invents bars where NQ's move is about
1.3 x the ES move minus 0.085 x the ZN move, plus a bit of NQ-only noise that
drifts back toward zero. That gives the terminal a realistic relationship to
measure without any data feed.

The same seed always produces the same bars. Each bar is drawn as a short path of
small steps, so the bar that is still forming can be shown part-way through.
"""

from dataclasses import dataclass

import numpy as np

SYMBOLS = ["NQ", "ES", "ZN"]
BAR_MINUTES = 5

# The smallest price step each contract can move, and a starting price for each.
TICK_SIZE = {"NQ": 0.25, "ES": 0.25, "ZN": 1 / 64}
START_PRICE = {"NQ": 25030.75, "ES": 6907.00, "ZN": 112.50}
PRICE_DECIMALS = {"NQ": 2, "ES": 2, "ZN": 3}  # decimals shown on charts and ladders
EXACT_PRICE_DECIMALS = {"NQ": 2, "ES": 2, "ZN": 6}  # decimals needed to print a price in full (1/64 = 0.015625)

# The rule the made-up market follows (the video's fitted numbers, rounded).
TRUE_B1 = 1.3
TRUE_B2 = -0.085

# How big a typical 5-minute move is, in basis points (1 bp = 0.01%).
ES_MOVE_SD = 7.0
ZN_MOVE_SD = 4.0
# NQ's own noise: the size of each bar's fresh shock, and the share of the
# leftover drift that is undone every bar (this is what "drifts back" means).
SHOCK_SD = 2.7
PULL_BACK = 0.10

# The order book: how many price levels a side, and a typical size per level.
LADDER_LEVELS = 5
LADDER_BASE_SIZE = {"NQ": 200, "ES": 450, "ZN": 1500}
LEVEL_WEIGHTS = np.array([0.6, 0.8, 1.0, 1.2, 1.4])  # less size at the best price, more further away
SIZE_WOBBLE = 0.3  # how much each level's size jitters from one moment to the next
SIDE_WOBBLE = 0.45  # how much a whole side of a book is thicker or thinner for one bar
# How strongly NQ's book leans the same way as NQ's own shock. This link is
# invented for the simulation and kept weak on purpose: knowing the depth makes
# the gap only a few percent easier to explain, so most of what the depth
# checks see here is noise. Nothing about it was measured on a real market.
DEPTH_TILT = 0.08

BID = 0
ASK = 1


@dataclass
class Bar:
    """One 5-minute bar: where the price started, its highest and lowest points, and where it ended."""

    index: int
    open: float
    high: float
    low: float
    close: float


@dataclass
class _FormingBar:
    """The bar being drawn right now: every price step and every order-book snapshot inside it."""

    index: int
    opens: dict
    paths: dict  # symbol -> array of prices, one per step
    sizes: np.ndarray  # [step, symbol, bid or ask, level] -> contracts waiting


def round_to_tick(price, symbol: str):
    """Snap a price (or an array of prices) to the nearest price the contract can actually trade at."""
    tick = TICK_SIZE[symbol]
    return np.round(np.asarray(price) / tick) * tick


def bar_label(index: int) -> str:
    """The simulated clock time a bar starts at, as HH:MM. Bar 0 starts at 00:00."""
    minutes = (index * BAR_MINUTES) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


class Simulator:
    """Generates the bars and the order book. Call step() to let one 5-minute bar pass."""

    def __init__(self, seed: int = 7, history_bars: int = 760, with_depth: bool = True, steps_per_bar: int = 30):
        """Build `history_bars` finished bars, then start drawing the next one.

        with_depth=False hides the order book, so the terminal's "no depth data"
        path can be run and tested. The prices are the same either way.
        """
        self.seed = seed
        self.with_depth = with_depth
        self.steps_per_bar = steps_per_bar

        self._rng = np.random.default_rng(seed)
        self._true_price = dict(START_PRICE)  # exact prices, before snapping to ticks
        self._last_close = {symbol: float(round_to_tick(START_PRICE[symbol], symbol)) for symbol in SYMBOLS}
        self._drift = 0.0  # how far NQ has wandered from the rule so far, in bp
        self._bars = {symbol: [] for symbol in SYMBOLS}
        self._depths = []  # (bid depth, ask depth) of NQ at each finished bar's close
        self._step_now = 0

        self._forming = self._draw_bar(0)
        for _ in range(history_bars):
            self.step()

    # ---- moving time forward ----

    def step(self) -> None:
        """Finish the bar that is forming and start drawing the next one."""
        self._step_now = self.steps_per_bar - 1
        for symbol in SYMBOLS:
            finished = self.forming_bar(symbol)
            self._bars[symbol].append(finished)
            self._last_close[symbol] = finished.close
        self._depths.append(self._depth_totals())

        self._forming = self._draw_bar(self._forming.index + 1)
        self._step_now = 0

    def set_progress(self, fraction: float) -> None:
        """Say how far through the forming bar we are: 0.0 is just opened, 1.0 is about to close."""
        fraction = min(max(fraction, 0.0), 1.0)
        last_step = self.steps_per_bar - 1
        self._step_now = min(last_step, int(fraction * self.steps_per_bar))

    # ---- reading prices ----

    def closed_bars(self, symbol: str) -> list[Bar]:
        """Every finished bar for this symbol, oldest first."""
        return self._bars[symbol]

    def closes(self, symbol: str) -> np.ndarray:
        """The closing price of every finished bar for this symbol, oldest first."""
        return np.array([bar.close for bar in self._bars[symbol]])

    def forming_bar(self, symbol: str) -> Bar:
        """The unfinished bar as it looks right now."""
        seen = self._forming.paths[symbol][: self._step_now + 1]
        opened = self._forming.opens[symbol]
        high = max(opened, float(seen.max()))
        low = min(opened, float(seen.min()))
        return Bar(self._forming.index, opened, high, low, float(seen[-1]))

    def price(self, symbol: str) -> float:
        """The latest price of this symbol."""
        return float(self._forming.paths[symbol][self._step_now])

    # ---- reading the order book ----

    def ladder(self, symbol: str) -> dict | None:
        """The order book for this symbol right now, best prices first. None when depth is switched off."""
        if not self.with_depth:
            return None
        price = self.price(symbol)
        tick = TICK_SIZE[symbol]
        sizes = self._forming.sizes[self._step_now, SYMBOLS.index(symbol)]
        bids = []
        asks = []
        for level in range(LADDER_LEVELS):
            bids.append([price - level * tick, int(sizes[BID, level])])
            asks.append([price + (level + 1) * tick, int(sizes[ASK, level])])
        return {"bids": bids, "asks": asks}

    def depth_now(self) -> tuple[int, int] | None:
        """NQ's total (bid depth, ask depth) right now. None when depth is switched off."""
        if not self.with_depth:
            return None
        return self._depth_totals()

    def depth_history(self) -> np.ndarray | None:
        """NQ's (bid depth, ask depth) at the close of every finished bar. None when depth is switched off."""
        if not self.with_depth:
            return None
        return np.array(self._depths, dtype=float)

    # ---- drawing a new bar ----

    def _draw_bar(self, index: int) -> _FormingBar:
        """Invent every price step of the next bar for all three symbols, plus its order book."""
        steps = self.steps_per_bar
        step_scale = 1 / np.sqrt(steps)  # many small steps that add up to one bar-sized move

        es_steps = self._rng.normal(0.0, ES_MOVE_SD * step_scale, steps)
        zn_steps = self._rng.normal(0.0, ZN_MOVE_SD * step_scale, steps)
        shock_steps = self._rng.normal(0.0, SHOCK_SD * step_scale, steps)

        # NQ's own part: a fresh shock, minus a pull back toward where the rule says it belongs.
        pull_per_step = -PULL_BACK * self._drift / steps
        own_steps = shock_steps + pull_per_step
        nq_steps = TRUE_B1 * es_steps + TRUE_B2 * zn_steps + own_steps
        self._drift += float(own_steps.sum())

        moves = {"NQ": nq_steps, "ES": es_steps, "ZN": zn_steps}
        paths = {}
        for symbol in SYMBOLS:
            exact = self._true_price[symbol] * np.exp(np.cumsum(moves[symbol]) / 10_000)
            self._true_price[symbol] = float(exact[-1])
            paths[symbol] = round_to_tick(exact, symbol)

        sizes = self._draw_sizes(shock_steps)
        return _FormingBar(index, dict(self._last_close), paths, sizes)

    def _draw_sizes(self, shock_steps: np.ndarray) -> np.ndarray:
        """Invent the contracts waiting at each level of each book, for every step of the bar.

        NQ's book leans with NQ's own shock: when NQ has jumped more than the rule
        says, more is waiting to buy and less to sell, and the other way round.
        """
        shape = (self.steps_per_bar, len(SYMBOLS), 2, LADDER_LEVELS)
        sizes = np.exp(self._rng.normal(0.0, SIZE_WOBBLE, shape))
        side_mood = np.exp(self._rng.normal(0.0, SIDE_WOBBLE, (len(SYMBOLS), 2)))
        sizes *= side_mood[None, :, :, None]
        for position, symbol in enumerate(SYMBOLS):
            sizes[:, position] *= LADDER_BASE_SIZE[symbol] * LEVEL_WEIGHTS

        lean = DEPTH_TILT * np.cumsum(shock_steps) / SHOCK_SD
        nq = SYMBOLS.index("NQ")
        sizes[:, nq, BID] *= np.exp(lean)[:, None]
        sizes[:, nq, ASK] *= np.exp(-lean)[:, None]
        return np.maximum(1, np.round(sizes)).astype(int)

    def _depth_totals(self) -> tuple[int, int]:
        """Add up NQ's book right now: (contracts waiting to buy, contracts waiting to sell)."""
        sizes = self._forming.sizes[self._step_now, SYMBOLS.index("NQ")]
        return (int(sizes[BID].sum()), int(sizes[ASK].sum()))
