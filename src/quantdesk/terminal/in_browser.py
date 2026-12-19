"""Gapline with no server, for the website. The visitor's own browser runs this Python code.

A website on GitHub Pages can only hand out files; it cannot run Python. So the page loads Python into
the browser (with a tool called Pyodide), starts the same two desks as the terminal, and this file answers
the questions the pages normally send to server.py. The trading code is exactly the same.
"""

import json
import time

from quantdesk.how_far.desk import HowFarDesk
from quantdesk.terminal.paper import OrderError
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk


class BrowserGapline:
    """Both paper accounts, and the answers to everything the pages ask."""

    def __init__(self, feed: dict, seed: int, clock=time.monotonic):
        """`feed` is the How far tab's hours; `seed` picks which made-up market the first tab gets."""
        self.clock = clock
        self.gap = Desk(Simulator(seed=seed), auto=True)
        self.how_far = HowFarDesk(feed)

    def tick(self) -> None:
        """Bring both desks up to the current time. The page calls this twice a second."""
        self.gap.advance(self.clock())
        self.how_far.advance(self.clock())

    def answer(self, path: str, body: str = "{}") -> str:
        """Answer one question. Returns JSON text: {"status": 200, "body": ...}, like a web server would."""
        self.tick()
        try:
            return json.dumps({"status": 200, "body": self._route(path, json.loads(body))}, allow_nan=False)
        except OrderError as refused:
            status, problem = 409, str(refused)
        except (KeyError, TypeError, ValueError) as unusable:
            status, problem = 422, str(unusable)
        return json.dumps({"status": status, "body": {"detail": problem}})

    def _route(self, path: str, sent: dict) -> dict:
        """Find what the page asked for. The paths are the same as in server.py and how_far/routes.py."""
        gap, how_far = self.gap, self.how_far
        if path == "/api/state":
            return gap.snapshot()
        if path == "/api/accounts":
            return {"gap": totals(gap), "how_far": totals(how_far)}
        if path == "/api/order":
            return {"message": gap.order(sent["side"], sent["size"], sent["auto_exit"])}
        if path == "/api/speed":
            gap.set_speed(sent["seconds_per_bar"], self.clock())
            return {"seconds_per_bar": gap.seconds_per_bar}
        if path == "/api/auto":
            gap.set_auto(sent["on"], sent["size"])
            return {"on": gap.auto, "size": gap.size}
        if path == "/api/account/reset":
            return {"message": gap.reset_account()}

        if path == "/api/how-far/speed":
            how_far.set_speed(sent["seconds_per_hour"], self.clock())
        elif path == "/api/how-far/pause":
            how_far.paused = sent["on"]
        elif path == "/api/how-far/auto":
            how_far.set_auto(sent["on"])
        elif path == "/api/how-far/restart":
            how_far.start_over()
        elif path != "/api/how-far/state":
            raise ValueError(f"Nothing answers at {path}")
        return how_far.snapshot()


def totals(desk: Desk | HowFarDesk) -> dict:
    """The money one paper account has made or lost, for the tabs."""
    account = desk.account
    return {"start": account.start_balance, "made": round(account.money_generated, 2), "trades": account.trades}
