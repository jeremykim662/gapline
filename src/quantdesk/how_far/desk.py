"""The How Far desk: plays past hours one after another and trades a paper account on them.

One step is one hour: its bar is revealed and the next hour's forecast appears. Trading happens once a
day. At the close, the straddle bought the day before is settled, and the rule decides whether to buy a
new one for the next day. No page has to be open. "Paper" means the money is a number in this program's
memory and nothing else.
"""

from quantdesk.how_far.straddle import DOLLARS_PER_POINT, finish, pays, total_cost, worth_buying
from quantdesk.terminal.account import START_BALANCE, Account
from quantdesk.terminal.state import checked_speed

SECONDS_PER_HOUR = 5.0  # real seconds one past hour takes, to begin with
BARS_SHOWN = 24  # a little over three days
TRADES_SHOWN = 40
MAX_CATCH_UP = 5  # after a long sleep, play at most this many hours at once


class HowFarDesk:
    """Everything behind the How Far tab."""

    def __init__(self, feed: dict, seconds_per_hour: float = SECONDS_PER_HOUR, auto: bool = True,
                 start_balance: float = START_BALANCE):
        """Start at the first forecast with a fresh paper account."""
        self.bars = feed["bars"]
        self.forecasts = feed["forecasts"]
        self.day_at = {day["session"]: day for day in feed["days"]}
        self.place = {(bar["session"], bar["clock_hour"]): i for i, bar in enumerate(self.bars)}
        self.width_of = {(f["session"], f["next_hour"]): f["w"] for f in self.forecasts}
        self.seconds_per_hour = checked_speed(seconds_per_hour)
        self.auto, self.paused = bool(auto), False
        self.account = Account(start_balance)
        self.test = feed.get("test")
        self._hour_started_at = None
        self.fraction = 0.0
        self._start_from_the_beginning()

    def _start_from_the_beginning(self) -> None:
        """Go back to the first forecast with no trades."""
        self.now = 0  # which forecast is being played
        self.day = None  # the last finished day, which the rule has decided on
        self.held = None  # the day whose straddle we hold
        self.trades, self.flags = [], 0

    # ---- time ----

    @property
    def finished(self) -> bool:
        """True once every hour in the file has been played."""
        return self.now >= len(self.forecasts)

    def step(self) -> None:
        """Let the hour end and reveal its bar. If that was the day's last hour, trade at the close."""
        if self.finished:
            return
        session = self.forecasts[self.now]["session"]
        self.now += 1
        self.fraction = 0.0
        if self.finished or self.forecasts[self.now]["session"] != session:
            self._close_of_day(session)

    def advance(self, now: float) -> None:
        """Bring the desk up to real time `now`, in seconds. While paused, no time passes."""
        if self._hour_started_at is None or self.paused:
            self._hour_started_at = now - self.fraction * self.seconds_per_hour
            return
        due = int((now - self._hour_started_at) // self.seconds_per_hour)
        for _ in range(min(due, MAX_CATCH_UP)):
            self.step()
        self._hour_started_at = now if due > MAX_CATCH_UP else self._hour_started_at + due * self.seconds_per_hour
        self.fraction = 0.0 if self.finished else (now - self._hour_started_at) / self.seconds_per_hour

    def set_speed(self, seconds_per_hour: float, now: float) -> None:
        """Change how long one hour takes. The hour being played keeps its place."""
        self.seconds_per_hour = checked_speed(seconds_per_hour)
        self._hour_started_at = now - self.fraction * self.seconds_per_hour

    # ---- trading ----

    def _close_of_day(self, session: str) -> None:
        """Settle the straddle that ends today, then decide whether to buy one for tomorrow."""
        if self.held is not None and session >= self.held["next_session"]:
            trade = finish(self.held)
            self.account.record(trade["net"])
            self.trades.append({**trade, "balance_after": self.account.balance})
            self.held = None
        self.day = self.day_at.get(session)
        if self.day is None or not worth_buying(self.day):
            return
        self.flags += 1
        if self.auto and self.held is None and self._can_afford(self.day):
            self.held = self.day

    def _can_afford(self, day: dict) -> bool:
        """Options are paid for in full, so the account must hold the whole price."""
        return self.account.balance >= total_cost(day)

    def set_auto(self, on: bool) -> None:
        """Switch automatic trading on or off. A straddle already bought still runs to its close."""
        self.auto = bool(on)

    def start_over(self) -> None:
        """Put the money back and replay from the first hour."""
        self.account.reset()
        self.fraction, self._hour_started_at = 0.0, None
        self._start_from_the_beginning()

    # ---- the screen ----

    def snapshot(self) -> dict:
        """Everything the page draws, ready for JSON."""
        forecast = None if self.finished else self.forecasts[self.now]
        return {
            "clock": {"fraction": round(self.fraction, 3), "seconds_per_hour": self.seconds_per_hour,
                      "paused": self.paused, "finished": self.finished,
                      "played": self.now, "total": len(self.forecasts)},
            "forecast": forecast,
            "bars": self._bars_view(),
            "decision": self._decision_view(),
            "account": self._account_view(),
            "trades": self.trades[:-TRADES_SHOWN - 1:-1],
            "test": self.test,
        }

    def _bars_view(self) -> list[dict]:
        """The latest finished bars, each with the width the model gave it beforehand.

        `bought` marks the bars at whose close a straddle was bought.
        """
        last = self.forecasts[min(self.now, len(self.forecasts) - 1)]
        hour = last["next_hour"] if self.finished else last["clock_hour"]
        end = self.place[(last["session"], hour)] + 1
        bought = {trade["session"] for trade in self.trades[-BARS_SHOWN:]}
        if self.held is not None:
            bought.add(self.held["session"])
        shown = []
        for i in range(max(0, end - BARS_SHOWN), end):
            bar = self.bars[i]
            last_of_day = i + 1 == len(self.bars) or self.bars[i + 1]["session"] != bar["session"]
            shown.append({**bar, "w": self.width_of.get((bar["session"], bar["clock_hour"])),
                          "bought": last_of_day and bar["session"] in bought})
        return shown

    def _decision_view(self) -> dict:
        """What the rule decided at the last close, and why. The next close is never sent to the page."""
        day = self.held or self.day
        if day is None:
            return {"state": "finished" if self.finished else "waiting"}
        if self.held is not None:
            state = "open"
        elif not worth_buying(day):
            state = "none"
        else:
            state = "short" if not self._can_afford(day) else "off"
        reach = total_cost(day) / DOLLARS_PER_POINT
        view = {"state": state, "session": day["session"], "until": day["next_session"], "close": day["close"],
                "cost": total_cost(day), "expected": day["expected"], "vix1d": day["vix1d"],
                "below": day["close"] - reach, "above": day["close"] + reach}
        if state == "open" and not self.finished:
            view["pays_now"] = pays(day, self.forecasts[self.now]["price"])
        return view

    def _account_view(self) -> dict:
        """The paper account's totals and its balance after each trade."""
        account = self.account
        return {
            "start": account.start_balance, "balance": account.balance, "made": round(account.money_generated, 2),
            "made_percent": account.money_generated_percent, "trades": account.trades, "wins": account.wins,
            "flags": self.flags, "max_drawdown": account.max_drawdown, "auto": self.auto,
            "history": account.history,
        }
