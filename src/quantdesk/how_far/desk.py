"""The How Far desk: plays past hours one after another and trades a paper account on them.

One step is one hour. At the start of a step the forecast for that hour is known and the rule decides
whether to trade. When the hour is over, its bar is revealed and any trade is settled. No page has to
be open. "Paper" means the money is a number in this program's memory and nothing else.
"""

import json
from pathlib import Path

from quantdesk.backtest.costs import CostModel
from quantdesk.config import REPORTS_DIR
from quantdesk.how_far import feed as feeds
from quantdesk.how_far.rule import BIG_MOVE, SYMBOL, WIDE_HOUR, finish_trade, plan_trade
from quantdesk.terminal.account import START_BALANCE, Account
from quantdesk.terminal.paper import EMPTY_ACCOUNT, OrderError
from quantdesk.terminal.state import checked_speed

SECONDS_PER_HOUR = 5.0  # real seconds one past hour takes, to begin with
BARS_SHOWN = 24  # a little over three days
TRADES_SHOWN = 40
MAX_CATCH_UP = 5  # after a long sleep, play at most this many hours at once
SUMMARY_PATH = REPORTS_DIR / "how_far" / "dev_summary.json"


class HowFarDesk:
    """Everything behind the How Far tab."""

    def __init__(self, feed: dict, seconds_per_hour: float = SECONDS_PER_HOUR, auto: bool = True,
                 start_balance: float = START_BALANCE, cost_model: CostModel | None = None,
                 summary_path: Path = SUMMARY_PATH):
        """Start at the first forecast with a fresh paper account."""
        self.bars = feed["bars"]
        self.forecasts = feed["forecasts"]
        self.bar_at = feeds.bars_by_hour(feed)
        self.place = {(bar["session"], bar["clock_hour"]): i for i, bar in enumerate(self.bars)}
        self.width_of = {(f["session"], f["next_hour"]): f["w"] for f in self.forecasts}
        self.cost_model = cost_model or CostModel()
        self.seconds_per_hour = checked_speed(seconds_per_hour)
        self.auto, self.paused = bool(auto), False
        self.account = Account(start_balance)
        self.summary = json.loads(summary_path.read_text()) if summary_path.exists() else None
        self._hour_started_at = None
        self.fraction = 0.0
        self._start_from_the_beginning()

    def _start_from_the_beginning(self) -> None:
        """Go back to the first forecast with no trades."""
        self.now = 0  # which forecast is being played
        self.trades, self.plan, self.flags = [], None, 0
        self._decide()

    # ---- time ----

    @property
    def finished(self) -> bool:
        """True once every hour in the file has been played."""
        return self.now >= len(self.forecasts)

    def step(self) -> None:
        """Let the hour end: reveal its bar, settle the trade, then decide about the next hour."""
        if self.finished:
            return
        forecast = self.forecasts[self.now]
        if self.plan is not None:
            self._settle(forecast)
        self.now += 1
        self.fraction = 0.0
        self._decide()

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

    def _decide(self) -> None:
        """Apply the rule to the forecast now on screen, and open the trade if auto-trading is on."""
        self.plan = None
        if self.finished:
            return
        plan = plan_trade(self.forecasts[self.now])
        if plan is None:
            return
        self.flags += 1
        if self.auto and not self.account.is_empty:
            self.plan = plan

    def _settle(self, forecast: dict) -> None:
        """Close the open trade against the hour that just ended and bank it after costs."""
        trade = finish_trade(self.plan, forecast, self.bar_at[(forecast["session"], forecast["next_hour"])])
        net = trade.gross - self.cost_model.trade_cost(trade)
        self.account.record(net)
        trade.meta.update(net=round(net, 2), balance_after=self.account.balance)
        self.trades.append(trade)
        self.plan = None

    def set_auto(self, on: bool) -> None:
        """Switch automatic trading on or off. A trade already open still runs to the end of its hour."""
        if on and self.account.is_empty:
            raise OrderError(EMPTY_ACCOUNT)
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
            "decision": self._decision_view(forecast),
            "account": self._account_view(),
            "trades": [trade_row(trade) for trade in self.trades[:-TRADES_SHOWN - 1:-1]],
            "test": self.summary,
        }

    def _bars_view(self) -> list[dict]:
        """The latest finished bars, each with the width the model gave it beforehand and any trade on it."""
        last = self.forecasts[min(self.now, len(self.forecasts) - 1)]
        hour = last["next_hour"] if self.finished else last["clock_hour"]
        end = self.place[(last["session"], hour)] + 1
        traded = {(t.meta["session"], t.meta["hour"]): t.meta for t in self.trades[-BARS_SHOWN:]}
        shown = []
        for bar in self.bars[max(0, end - BARS_SHOWN):end]:
            key = (bar["session"], bar["clock_hour"])
            trade = traded.get(key)
            shown.append({**bar, "w": self.width_of.get(key), "side": trade["side"] if trade else None,
                          "net": trade["net"] if trade else None})
        return shown

    def _decision_view(self, forecast: dict | None) -> dict:
        """What the rule said about this hour, and why."""
        if forecast is None:
            return {"state": "finished", "checks": []}
        wanted = plan_trade(forecast)
        state = "none" if wanted is None else "open" if self.plan else "empty" if self.account.is_empty else "off"
        view = {
            "state": state,
            "checks": [
                {"name": "Last hour was big", "value": abs(forecast["m"]), "needs": BIG_MOVE,
                 "pass": abs(forecast["m"]) >= BIG_MOVE},
                {"name": "Next hour looks wide", "value": forecast["w"], "needs": WIDE_HOUR,
                 "pass": forecast["w"] >= WIDE_HOUR},
            ],
        }
        if wanted is not None:
            ends = ("up", "down") if wanted.side == "buy" else ("down", "up")
            view.update(side=wanted.side, symbol=SYMBOL, entry=wanted.entry, target=wanted.target, stop=wanted.stop,
                        target_odds=forecast[ends[0]]["touch"], stop_odds=forecast[ends[1]]["touch"])
        return view

    def _account_view(self) -> dict:
        """The paper account's totals and its balance after each trade."""
        account = self.account
        return {
            "start": account.start_balance, "balance": account.balance, "made": round(account.money_generated, 2),
            "made_percent": account.money_generated_percent, "trades": account.trades, "wins": account.wins,
            "flags": self.flags, "max_drawdown": account.max_drawdown, "empty": account.is_empty, "auto": self.auto,
            "history": account.history,
        }


def trade_row(trade) -> dict:
    """One finished trade for the list on the page."""
    keep = ("session", "hour", "side", "entry", "exit", "net", "balance_after")
    return {**{name: trade.meta[name] for name in keep}, "reason": trade.exit_reason}
