"""The web addresses of the How Far tab. Local machine only, like the rest of the terminal.

GET  /how-far               the tab's page
GET  /api/how-far/state     everything the page draws
POST /api/how-far/speed     {"seconds_per_hour": 5}
POST /api/how-far/pause     {"on": true}
POST /api/how-far/auto      {"on": true}
POST /api/how-far/restart   put $1,000 back and start from the first hour
"""

from typing import Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, StrictBool

from quantdesk.how_far.desk import HowFarDesk
from quantdesk.terminal.paper import OrderError

NOT_READY = "The How Far forecasts are not saved on this computer yet."


class HourSpeed(BaseModel):
    """What the speed control sends."""

    seconds_per_hour: float


class Switch(BaseModel):
    """What an on/off control sends. It must be a real true or false."""

    on: StrictBool


def add_how_far(app: FastAPI, desk: HowFarDesk | None, clock: Callable[[], float], problem: str = NOT_READY) -> None:
    """Add the tab's data addresses. With no desk they answer 503 and say what is missing."""

    def ready() -> HowFarDesk:
        """The desk, brought up to the current time."""
        if desk is None:
            raise HTTPException(status_code=503, detail=problem)
        desk.advance(clock())
        return desk

    @app.get("/api/how-far/state")
    async def how_far_state():
        return ready().snapshot()

    @app.post("/api/how-far/speed")
    async def how_far_speed(request: HourSpeed):
        try:
            ready().set_speed(request.seconds_per_hour, clock())
        except ValueError as unusable:
            raise HTTPException(status_code=422, detail=str(unusable))
        return desk.snapshot()

    @app.post("/api/how-far/pause")
    async def how_far_pause(request: Switch):
        ready().paused = request.on
        return desk.snapshot()

    @app.post("/api/how-far/auto")
    async def how_far_auto(request: Switch):
        try:
            ready().set_auto(request.on)
        except OrderError as refused:
            raise HTTPException(status_code=409, detail=str(refused))
        return desk.snapshot()

    @app.post("/api/how-far/restart")
    async def how_far_restart():
        ready().start_over()
        return desk.snapshot()
