"""Tests for the website's no-server version. It must give the same answers as the real local server."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantdesk.how_far.desk import HowFarDesk
from quantdesk.terminal.in_browser import BrowserGapline
from quantdesk.terminal.server import create_app
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk

FEED = json.loads((Path(__file__).resolve().parents[2] / "web" / "made_up_hours.json").read_text())


class FakeClock:
    """A clock the test moves by hand."""

    now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def site(clock):
    return BrowserGapline(FEED, seed=7, clock=clock)


def ask(site, path, **sent):
    """Ask like the page does, and return the status and the answer."""
    answer = json.loads(site.answer(path, json.dumps(sent)))
    return answer["status"], answer["body"]


def test_it_gives_the_same_numbers_as_the_local_server(site, clock):
    server = TestClient(create_app(Desk(Simulator(seed=7), auto=True), clock, how_far=HowFarDesk(FEED)))
    paths = ["/api/state", "/api/how-far/state", "/api/accounts"]
    for path in paths:
        ask(site, path), server.get(path)
    for _ in range(40):
        clock.now += 10
        for path in paths:
            assert ask(site, path) == (200, server.get(path).json())
    assert site.gap.account.trades > 0 and site.how_far.account.trades > 0


def test_a_paper_order_opens_and_closes(site):
    assert ask(site, "/api/order", side="buy", size="smallest", auto_exit=True)[0] == 200
    assert ask(site, "/api/order", side="buy", size="smallest", auto_exit=True)[0] == 409  # one at a time
    assert ask(site, "/api/order", side="flatten", size="smallest", auto_exit=True)[0] == 200
    assert ask(site, "/api/account/reset")[0] == 200
    assert site.gap.account.trades == 0


def test_the_how_far_controls_work(site):
    assert ask(site, "/api/how-far/pause", on=True)[1]["clock"]["paused"] is True
    assert ask(site, "/api/how-far/auto", on=False)[1]["account"]["auto"] is False
    assert ask(site, "/api/how-far/speed", seconds_per_hour=1)[1]["clock"]["seconds_per_hour"] == 1
    assert ask(site, "/api/how-far/restart")[1]["clock"]["played"] == 0


@pytest.mark.parametrize("path, sent", [("/api/speed", {"seconds_per_bar": -1}), ("/api/speed", {}), ("/api/nothing", {})])
def test_a_request_that_makes_no_sense_is_refused_with_words(site, path, sent):
    status, body = ask(site, path, **sent)
    assert status == 422 and body["detail"]


def test_the_website_hours_are_clearly_made_up():
    assert min(bar["session"] for bar in FEED["bars"]) >= "2030-01-01"
