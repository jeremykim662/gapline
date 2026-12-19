"""Gapline's web server: serves the page and answers its questions. Local machine only.

GET  /            the page
GET  /api/state   everything the page draws, as JSON
POST /api/order   a paper order: {"side": "buy" | "sell" | "flatten"}
POST /api/speed   how many real seconds one bar takes: {"seconds_per_bar": 10}
POST /api/auto    automatic paper trading on or off: {"on": true, "size": "smallest" | "micro" | "full"}
POST /api/account/reset   put the paper account back to its starting money: {} or {"start_balance": 1000}

GET  /api/accounts  both paper accounts' totals, for the tabs
GET  /how-far     the second tab; its own addresses are listed in quantdesk/how_far/routes.py

Nothing here connects to a broker or to the internet. Orders only change
numbers held in this program's memory.

While the server runs, a small background job (keep_time) moves the desk's
clock twice a second. That is what lets auto-trading work with no page open.
"""

import asyncio
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool, StrictFloat, StrictInt

from quantdesk.how_far.desk import HowFarDesk
from quantdesk.how_far.routes import NOT_READY, add_how_far
from quantdesk.terminal.state import Desk, OrderError

HOST = "127.0.0.1"  # this computer only; never reachable from the network
PORT = 8765
STATIC_DIR = Path(__file__).parent / "static"
TICK_SECONDS = 0.5  # how often the server moves the desk's clock by itself; the fastest bar is 1 second


NO_CACHE = {"Cache-Control": "no-cache"}  # "check with the server before reusing your copy"


class FreshStaticFiles(StaticFiles):
    """The page's files, served so that the browser re-checks them on every load.

    Without this a browser can keep an old script and pair it with a newer page.
    """

    def file_response(self, *args, **kwargs):
        """Send the file as usual, with the instruction to re-check it next time."""
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_CACHE)
        return response


def page_with_versions(page: str = "index.html") -> str:
    """Return a page with "?v=<when the file last changed>" added to each script and style link.

    A browser that kept an old copy of a script sees a new address after any change,
    so it can never pair a new page with an old script.
    """
    html = (STATIC_DIR / page).read_text(encoding="utf-8")
    for name in ("style.css", "charts.js", "app.js", "tabs.js", "how-far.css", "bars.js", "how-far.js"):
        version = int((STATIC_DIR / name).stat().st_mtime)
        html = html.replace(f"/static/{name}", f"/static/{name}?v={version}")
    return html


class OrderRequest(BaseModel):
    """What the order ticket sends. Anything else is refused before it reaches the desk."""

    side: Literal["buy", "sell", "flatten"]
    size: Literal["smallest", "micro", "full"] = "smallest"
    auto_exit: bool = True


class SpeedRequest(BaseModel):
    """What the speed control sends. The desk checks that the number is a usable speed."""

    seconds_per_bar: float


class AutoRequest(BaseModel):
    """What the auto-trade switch sends. `on` must be a real true or false, not a word or a number."""

    on: StrictBool
    size: Literal["smallest", "micro", "full"] | None = None  # left out = keep the size already chosen


class ResetRequest(BaseModel):
    """What the Reset account button sends. The starting balance must be a real number, not text or true/false."""

    start_balance: StrictFloat | StrictInt | None = None  # left out = the same starting money as before


async def keep_time(desk: Desk | HowFarDesk, clock: Callable[[], float], sleep=asyncio.sleep, rounds: int | None = None) -> None:
    """Tell the desk the time every half second, so bars close even when no page is asking.

    Without this the simulated market would only move while a browser was open.
    `sleep` and `rounds` exist for the tests: a pretend sleep and a fixed number of
    turns, so nothing really waits. In normal use it runs until the server stops.
    """
    turn = 0
    while rounds is None or turn < rounds:
        desk.advance(clock())
        await sleep(TICK_SECONDS)
        turn += 1


def plain_problem(error: RequestValidationError) -> str:
    """Turn FastAPI's list of what was wrong with a request into one plain sentence.

    The value that was sent is left out on purpose: echoing back something like
    "not a number" or infinity cannot be written as JSON and would crash the reply.
    """
    parts = []
    for problem in error.errors():
        field = ".".join(str(step) for step in problem["loc"] if step != "body")
        parts.append(f"{field}: {problem['msg']}" if field else problem["msg"])
    return "Request refused. " + "; ".join(parts)


def account_totals(desk: Desk | HowFarDesk) -> dict:
    """The money one desk's paper account has made or lost on closed trades."""
    account = desk.account
    return {"start": account.start_balance, "made": round(account.money_generated, 2), "trades": account.trades}


def create_app(desk: Desk | None = None, clock: Callable[[], float] = time.monotonic,
               how_far: HowFarDesk | None = None, how_far_problem: str = NOT_READY) -> FastAPI:
    """Build the web app around one desk, plus the How Far tab's desk if there is one.

    `clock` returns the time in seconds. Tests pass a fake one so they can move
    time forward without waiting. The handlers are `async` so that requests are
    handled one at a time and never touch the desk at the same moment.
    """
    desk = desk or Desk()

    @asynccontextmanager
    async def lifespan(app):
        """Run the time keeper for as long as the server is up, and stop it on the way out."""
        app.state.time_keeper = asyncio.create_task(keep_time(desk, clock))
        second = asyncio.create_task(keep_time(how_far, clock)) if how_far else None
        yield
        if second:
            second.cancel()
            with suppress(asyncio.CancelledError):
                await second
        app.state.time_keeper.cancel()
        with suppress(asyncio.CancelledError):
            await app.state.time_keeper

    app = FastAPI(title="Gapline", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.desk = desk
    app.state.time_keeper = None
    app.mount("/static", FreshStaticFiles(directory=STATIC_DIR), name="static")

    @app.exception_handler(RequestValidationError)
    async def refuse(request, error):
        """Answer a request that makes no sense with a 422 and a sentence, never a crash."""
        return JSONResponse(status_code=422, content={"detail": plain_problem(error)})

    @app.get("/")
    async def page():
        """Send the one page of the terminal, with each file link stamped with that file's version."""
        return HTMLResponse(page_with_versions(), headers=NO_CACHE)

    @app.get("/how-far")
    async def how_far_page():
        """Send the second tab's page."""
        return HTMLResponse(page_with_versions("how-far.html"), headers=NO_CACHE)

    add_how_far(app, how_far, clock, how_far_problem)

    @app.get("/api/accounts")
    async def accounts():
        """Send both strategies' paper results. They are two separate accounts that never share money."""
        return {"gap": account_totals(desk), "how_far": account_totals(how_far) if how_far else None}

    @app.get("/api/state")
    async def state():
        """Bring the desk up to the current time and send everything the page draws."""
        desk.advance(clock())
        return desk.snapshot()

    @app.post("/api/order")
    async def order(request: OrderRequest):
        """Take a paper order. A second buy or sell while a position is open is refused."""
        desk.advance(clock())
        try:
            message = desk.order(request.side, request.size, request.auto_exit)
        except OrderError as problem:
            raise HTTPException(status_code=409, detail=str(problem))
        return {"message": message}

    @app.post("/api/speed")
    async def speed(request: SpeedRequest):
        """Change how many real seconds one simulated bar takes. An unusable speed gets a 422."""
        now = clock()
        desk.advance(now)
        try:
            desk.set_speed(request.seconds_per_bar, now)
        except ValueError as problem:
            raise HTTPException(status_code=422, detail=str(problem))
        return {"seconds_per_bar": desk.seconds_per_bar}

    @app.post("/api/auto")
    async def auto(request: AutoRequest):
        """Switch automatic paper trading on or off, and optionally pick the size it trades."""
        desk.advance(clock())
        try:
            desk.set_auto(request.on, request.size)
        except OrderError as problem:  # asked to switch on while the paper account is empty
            raise HTTPException(status_code=409, detail=str(problem))
        return {"on": desk.auto, "size": desk.size}

    @app.post("/api/account/reset")
    async def reset_account(request: ResetRequest | None = None):
        """Put the paper account back to its starting money and clear the trade history.

        Refused with a 409 while a position is open, and with a 422 for a starting
        balance that is not a finite number above zero.
        """
        desk.advance(clock())
        start_balance = None if request is None else request.start_balance
        try:
            message = desk.reset_account(start_balance)
        except OrderError as problem:
            raise HTTPException(status_code=409, detail=str(problem))
        except ValueError as problem:
            raise HTTPException(status_code=422, detail=str(problem))
        return {"message": message, "balance": desk.account.balance,
                "start_balance": desk.account.start_balance, "auto": desk.auto}

    return app
