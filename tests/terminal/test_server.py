"""Tests for the web server, using FastAPI's test client. No real network and no real clock."""

import asyncio
import re

import pytest
from fastapi.testclient import TestClient

import quantdesk.terminal.__main__ as launcher
from quantdesk.terminal.server import STATIC_DIR, TICK_SECONDS, create_app, keep_time
from quantdesk.terminal.simulator import Simulator
from quantdesk.terminal.state import Desk


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def desk():
    return Desk(Simulator(seed=7))


@pytest.fixture
def client(desk, clock):
    return TestClient(create_app(desk, clock))


def keys_the_page_reads() -> set[str]:
    """Every top-level key of the state that app.js uses, found by reading the file for `state.name`."""
    script = (STATIC_DIR / "app.js").read_text()
    return set(re.findall(r"\bstate\.([a-z_]+)", script))


# ---- the page ----


def test_the_page_is_served_with_its_name_and_the_paper_only_banner(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Gapline" in response.text
    assert "SIMULATED DATA · PAPER ONLY" in response.text


def test_replay_and_live_are_offered_but_disabled(client):
    page = client.get("/").text

    assert re.search(r'<option value="replay"[^>]*disabled[^>]*>[^<]*needs data', page)
    assert re.search(r'<option value="live"[^>]*disabled[^>]*>[^<]*needs data', page)


def test_the_static_files_are_served(client):
    for name in ("style.css", "charts.js", "app.js"):
        assert client.get(f"/static/{name}").status_code == 200


def test_the_page_loads_nothing_from_the_internet():
    for path in STATIC_DIR.iterdir():
        text = path.read_text()
        assert "http://" not in text and "https://" not in text, f"{path.name} links to the outside"
        assert "@import" not in text


def test_the_launcher_tells_the_web_server_to_listen_on_this_computer_only(monkeypatch):
    started = {}

    def fake_run(app, **settings):
        started.update(settings)

    monkeypatch.setattr(launcher.uvicorn, "run", fake_run)

    launcher.main(["--seed", "3"])

    assert started["host"] == "127.0.0.1"
    assert started["port"] == 8765


@pytest.mark.parametrize("bad_speed", ["0", "-3", "nan", "inf"])
def test_the_launcher_refuses_a_speed_that_cannot_work_before_starting(monkeypatch, bad_speed):
    def fake_run(app, **settings):
        raise AssertionError("the server must not start")

    monkeypatch.setattr(launcher.uvicorn, "run", fake_run)

    with pytest.raises(SystemExit) as stopped:
        launcher.main([f"--seconds-per-bar={bad_speed}"])

    assert "Seconds per bar must be" in str(stopped.value)


# ---- GET /api/state ----


def test_state_has_every_key_the_page_uses(client):
    state = client.get("/api/state").json()
    used = keys_the_page_reads()

    assert len(used) >= 15  # the search really did find the page's keys
    assert used <= set(state.keys()), f"missing: {used - set(state.keys())}"


def test_state_has_all_ten_panels_worth_of_data(client):
    state = client.get("/api/state").json()

    for symbol in ("NQ", "ES", "ZN"):
        assert len(state["charts"][symbol]["candles"]) == 61  # panel 1
        assert len(state["ladders"][symbol]["bids"]) == 5  # panel 2
    assert len(state["strips"]["gap"]) == len(state["strips"]["threshold"]) > 0  # panel 3
    assert len(state["strips"]["q"]) == len(state["strips"]["error_with"]) == len(state["strips"]["gap"])
    assert len(state["scatter"]["points"]) == 663  # panel 4
    assert len(state["histogram"]["counts"]) + 1 == len(state["histogram"]["edges"])  # panel 5
    assert len(state["checks"]) == 3  # panel 6
    assert state["hedge"]["rounded"] == round(state["hedge"]["raw"])  # panel 7
    assert set(state["ticket"]) == {"smallest", "micro", "full"}  # panel 8
    assert state["pnl"]["status"] == "none"
    assert state["clock"]["countdown"] == "5:00"  # panel 9
    assert len(state["math"]) == 9  # panel 10
    assert state["banner"] == "SIMULATED DATA · PAPER ONLY"
    assert [mode["enabled"] for mode in state["modes"]] == [True, False, False]


def test_time_passes_only_when_the_clock_moves(client, clock, desk):
    bars = len(desk.sim.closed_bars("NQ"))
    client.get("/api/state")
    client.get("/api/state")
    assert len(desk.sim.closed_bars("NQ")) == bars

    clock.now += 10.0
    state = client.get("/api/state").json()

    assert len(desk.sim.closed_bars("NQ")) == bars + 1
    assert state["clock"]["fraction"] == 0.0


def test_state_without_depth_says_no_depth_data(clock):
    quiet = TestClient(create_app(Desk(Simulator(seed=7, with_depth=False)), clock))

    state = quiet.get("/api/state").json()

    assert state["ladders"]["NQ"] is None
    assert state["checks"][1]["numbers"] == "no depth data"
    assert state["checks"][2]["numbers"] == "no depth data"
    assert "check 1 alone" in state["notice"]


# ---- POST /api/order ----


def test_buy_opens_long_nq_short_es(client):
    response = client.post("/api/order", json={"side": "buy", "size": "full"})
    legs = client.get("/api/state").json()["pnl"]["legs"]

    assert response.status_code == 200
    assert (legs[0]["symbol"], legs[0]["contracts"]) == ("NQ", 1)
    assert (legs[1]["symbol"], legs[1]["contracts"]) == ("ES", -2)


def test_sell_opens_short_nq_long_es(client):
    client.post("/api/order", json={"side": "sell", "size": "full"})
    legs = client.get("/api/state").json()["pnl"]["legs"]

    assert (legs[0]["symbol"], legs[0]["contracts"]) == ("NQ", -1)
    assert (legs[1]["symbol"], legs[1]["contracts"]) == ("ES", 2)


def test_flatten_closes_the_position(client, clock):
    client.post("/api/order", json={"side": "buy"})
    clock.now += 4.0

    response = client.post("/api/order", json={"side": "flatten"})
    state = client.get("/api/state").json()

    assert response.status_code == 200
    assert state["pnl"]["status"] == "closed"
    assert state["session"]["trades"] == 1


def test_a_position_exits_by_itself_after_one_full_bar(client, clock):
    client.get("/api/state")  # starts the clock
    clock.now += 9.0
    client.post("/api/order", json={"side": "buy"})

    clock.now += 2.0  # the bar the order was placed in has closed
    assert client.get("/api/state").json()["pnl"]["status"] == "open"

    clock.now += 10.0  # one full bar later
    state = client.get("/api/state").json()

    assert state["pnl"]["status"] == "closed"
    assert state["pnl"]["net"] == pytest.approx(state["pnl"]["gross"] - state["pnl"]["cost"])


def test_micro_orders_are_accepted(client):
    client.post("/api/order", json={"side": "buy", "size": "micro"})
    legs = client.get("/api/state").json()["pnl"]["legs"]

    assert [leg["symbol"] for leg in legs] == ["MNQ", "MES"]


@pytest.mark.parametrize(
    "body",
    [{"side": "hold"}, {"side": "BUY"}, {"side": ""}, {}, {"side": "buy", "size": "huge"}, {"side": 5}],
)
def test_anything_else_is_rejected_and_changes_nothing(client, desk, body):
    response = client.post("/api/order", json=body)

    assert 400 <= response.status_code < 500
    assert isinstance(response.json()["detail"], str)  # a sentence the page can show as it is
    assert desk.book.position is None


@pytest.mark.parametrize("second_side", ["buy", "sell"])
def test_a_second_order_while_in_a_position_is_rejected(client, desk, second_side):
    client.post("/api/order", json={"side": "buy"})
    legs_before = [(leg.symbol, leg.contracts, leg.entry_price) for leg in desk.book.position.legs]

    response = client.post("/api/order", json={"side": second_side})

    assert response.status_code == 409
    assert "Flatten" in response.json()["detail"]
    assert desk.book.position.side == "buy"
    assert [(leg.symbol, leg.contracts, leg.entry_price) for leg in desk.book.position.legs] == legs_before


# ---- POST /api/speed ----


def test_speed_changes_how_long_a_bar_takes(client, clock, desk):
    bars = len(desk.sim.closed_bars("NQ"))
    client.get("/api/state")

    response = client.post("/api/speed", json={"seconds_per_bar": 2})
    clock.now += 2.0
    state = client.get("/api/state").json()

    assert response.json() == {"seconds_per_bar": 2.0}
    assert state["clock"]["seconds_per_bar"] == 2.0
    assert len(desk.sim.closed_bars("NQ")) == bars + 1


@pytest.mark.parametrize("body", [{"seconds_per_bar": 0}, {"seconds_per_bar": -5}, {"seconds_per_bar": 99999},
                                  {"seconds_per_bar": "fast"}, {}])
def test_a_silly_speed_is_rejected(client, desk, body):
    response = client.post("/api/speed", json=body)

    assert 400 <= response.status_code < 500
    assert desk.seconds_per_bar == 10.0


@pytest.mark.parametrize("raw_body", ['{"seconds_per_bar": NaN}', '{"seconds_per_bar": 1e999}',
                                      '{"seconds_per_bar": -1e999}', '{"seconds_per_bar": Infinity}',
                                      "not json at all"])
def test_a_speed_that_is_not_a_real_number_gets_a_clean_refusal_not_a_crash(desk, clock, raw_body):
    # raise_server_exceptions=False: a crash inside the server shows up here as a 500, as it would in a browser.
    careful = TestClient(create_app(desk, clock), raise_server_exceptions=False)

    response = careful.post("/api/speed", content=raw_body, headers={"Content-Type": "application/json"})

    assert 400 <= response.status_code < 500
    assert isinstance(response.json()["detail"], str)
    assert desk.seconds_per_bar == 10.0
    assert careful.get("/api/state").status_code == 200  # and the terminal carries on


def test_the_speed_refusal_says_what_is_allowed(client):
    response = client.post("/api/speed", json={"seconds_per_bar": 0})

    assert response.status_code == 422
    assert "Seconds per bar must be" in response.json()["detail"]


# ---- POST /api/auto ----


def test_auto_can_be_switched_on_and_off_over_the_api(client, desk):
    assert client.get("/api/state").json()["auto"]["on"] is False

    response = client.post("/api/auto", json={"on": True})
    state = client.get("/api/state").json()

    assert response.status_code == 200
    assert response.json() == {"on": True, "size": "smallest"}
    assert desk.auto is True
    assert state["auto"]["on"] is True
    assert "AUTO" in state["auto"]["badge"]

    client.post("/api/auto", json={"on": False})
    assert desk.auto is False
    assert client.get("/api/state").json()["auto"]["on"] is False


def test_the_auto_call_can_carry_the_selected_size(client, desk):
    response = client.post("/api/auto", json={"on": True, "size": "micro"})

    assert response.json() == {"on": True, "size": "micro"}
    assert desk.size == "micro"
    assert client.get("/api/state").json()["auto"]["size"] == "micro"


@pytest.mark.parametrize("body", [{}, {"on": "yes"}, {"on": 1}, {"on": None}, {"on": True, "size": "huge"},
                                  {"size": "micro"}, [True]])
def test_a_bad_auto_request_is_refused_cleanly_and_changes_nothing(client, desk, body):
    response = client.post("/api/auto", json=body)

    assert 400 <= response.status_code < 500
    assert isinstance(response.json()["detail"], str)
    assert (desk.auto, desk.size) == (False, "smallest")


def test_with_auto_on_trades_appear_in_the_state_as_time_passes(client, clock, desk):
    client.post("/api/speed", json={"seconds_per_bar": 1})
    client.post("/api/auto", json={"on": True})

    for _ in range(300):
        clock.now += 1.0
        state = client.get("/api/state").json()

    assert state["auto"]["auto_trades"] == len(desk.book.trades) > 0
    assert {row["source"] for row in state["trades"]} == {"auto"}


def test_the_page_has_the_auto_toggle_and_a_place_for_the_badge(client):
    page = client.get("/").text

    assert "Auto-trade on signal (paper)" in page
    assert 'id="auto"' in page and 'id="auto-badge"' in page


def test_the_launcher_can_start_with_auto_on(monkeypatch):
    captured = {}

    def fake_run(app, **settings):
        captured["desk"] = app.state.desk

    monkeypatch.setattr(launcher.uvicorn, "run", fake_run)

    launcher.main(["--micro", "--no-depth"])

    assert captured["desk"].auto is True
    assert captured["desk"].size == "micro"
    assert captured["desk"].sim.with_depth is False


# ---- time passes without a browser ----


def test_the_server_keeps_time_itself_so_auto_trades_happen_with_no_page_open(clock):
    desk = Desk(Simulator(seed=5), seconds_per_bar=1.0, auto=True)
    twin = Desk(Simulator(seed=5), auto=True)
    bars_before = len(desk.sim.closed_bars("NQ"))

    async def fake_sleep(seconds):
        clock.now += seconds  # no real waiting: the pretend clock jumps instead

    rounds = int(300 / TICK_SECONDS)  # 300 pretend seconds, so 300 bars at one second a bar
    asyncio.run(keep_time(desk, clock, sleep=fake_sleep, rounds=rounds))  # note: no request is ever made

    bars_closed = len(desk.sim.closed_bars("NQ")) - bars_before
    twin.step_many(bars_closed)
    assert bars_closed >= 299
    assert len(desk.book.trades) > 0
    assert [t.meta["entry_bar"] for t in desk.book.trades] == [t.meta["entry_bar"] for t in twin.book.trades]


def test_the_time_keeper_runs_while_the_server_is_up(desk, clock):
    app = create_app(desk, clock)

    with TestClient(app) as running:  # entering starts the server's background work
        assert running.get("/api/state").status_code == 200
        assert app.state.time_keeper is not None and not app.state.time_keeper.done()

    assert app.state.time_keeper.done()  # and leaving stops it


# ---- the $1,000 paper account ----


def keys_the_account_panel_reads() -> set[str]:
    """Every `account.something` the page's script reads."""
    script = (STATIC_DIR / "app.js").read_text()
    return set(re.findall(r"\baccount\.([a-z_]+)", script))


def test_the_state_carries_every_key_the_account_panel_uses(client):
    account = client.get("/api/state").json()["account"]
    wanted = keys_the_account_panel_reads()

    assert len(wanted) >= 8  # the panel really does read the account
    assert wanted <= set(account)
    for key in ("start", "balance", "generated", "generated_percent", "open_pnl", "equity", "high",
                "max_drawdown", "max_drawdown_percent", "trades", "wins", "losses", "history", "empty"):
        assert key in account


def test_the_page_has_the_account_panel_its_chart_and_the_reset_control(client):
    page = client.get("/").text

    assert "Paper account" in page
    assert 'id="account-chart"' in page
    assert 'id="reset-account"' in page and "Reset account" in page
    for words in ("Started with", "Balance now", "Money generated", "Open trade", "Max drawdown", "Trades"):
        assert words in page


def test_a_manual_trade_over_the_api_changes_the_balance_by_its_net(client, clock, desk):
    client.post("/api/order", json={"side": "buy"})  # no size given: the smallest
    clock.now += 25.0  # two and a half bars later it has exited
    state = client.get("/api/state").json()

    trade = desk.book.trades[0]
    net = trade.gross - desk.book.costs(trade)[0]
    assert [leg.symbol for leg in trade.legs] == ["MNQ", "MES"]
    assert state["account"]["balance"] == pytest.approx(1000.0 + net)
    assert state["account"]["generated"] == pytest.approx(net)
    assert state["trades"][0]["net"] == pytest.approx(net)


def test_reset_over_the_api_puts_the_account_back(client, clock, desk):
    client.post("/api/order", json={"side": "buy"})
    clock.now += 25.0
    assert client.get("/api/state").json()["account"]["trades"] == 1

    response = client.post("/api/account/reset", json={})
    state = client.get("/api/state").json()

    assert response.status_code == 200
    assert response.json()["balance"] == 1000.0
    assert (state["account"]["balance"], state["account"]["trades"], state["trades"]) == (1000.0, 0, [])


def test_reset_works_with_no_body_at_all_and_with_a_new_starting_balance(client, desk):
    assert client.post("/api/account/reset").status_code == 200
    assert desk.account.start_balance == 1000.0

    response = client.post("/api/account/reset", json={"start_balance": 250})

    assert response.status_code == 200
    assert response.json()["start_balance"] == 250.0
    assert client.get("/api/state").json()["account"]["start"] == 250.0


@pytest.mark.parametrize("body", ['{"start_balance": 0}', '{"start_balance": -5}', '{"start_balance": "lots"}',
                                  '{"start_balance": NaN}', '{"start_balance": 1e999}', '{"start_balance": true}',
                                  '{"start_balance": [1000]}', '[1000]'])
def test_a_reset_with_a_balance_that_cannot_work_is_refused_cleanly(client, desk, body):
    client.post("/api/order", json={"side": "buy"})
    client.post("/api/order", json={"side": "flatten"})

    response = client.post("/api/account/reset", content=body, headers={"Content-Type": "application/json"})

    assert 400 <= response.status_code < 500
    assert isinstance(response.json()["detail"], str)
    assert desk.account.start_balance == 1000.0
    assert len(desk.book.trades) == 1  # nothing was cleared


def test_reset_is_refused_over_the_api_while_a_position_is_open(client, desk):
    client.post("/api/order", json={"side": "buy", "auto_exit": False})

    response = client.post("/api/account/reset", json={})

    assert response.status_code == 409
    assert "latten" in response.json()["detail"]
    assert desk.book.position is not None


def test_an_empty_account_refuses_orders_and_auto_over_the_api(clock):
    desk = Desk(Simulator(seed=7), start_balance=1.0)
    client = TestClient(create_app(desk, clock))
    client.post("/api/order", json={"side": "buy"})
    client.post("/api/order", json={"side": "flatten"})  # the $12 of costs empties a $1 account

    order = client.post("/api/order", json={"side": "buy"})
    auto = client.post("/api/auto", json={"on": True})
    state = client.get("/api/state").json()

    assert order.status_code == 409
    assert "the paper account is empty; reset it to continue" in order.json()["detail"]
    assert auto.status_code == 409
    assert "the paper account is empty" in auto.json()["detail"]
    assert state["account"]["empty"] is True and state["auto"]["on"] is False

    assert client.post("/api/account/reset", json={}).status_code == 200
    assert client.post("/api/order", json={"side": "buy"}).status_code == 200


def test_the_account_follows_auto_trades_with_no_page_open(clock):
    desk = Desk(Simulator(seed=5), seconds_per_bar=1.0, auto=True)

    async def fake_sleep(seconds):
        clock.now += seconds

    asyncio.run(keep_time(desk, clock, sleep=fake_sleep, rounds=int(400 / TICK_SECONDS)))  # no request is made

    nets = [trade.gross - desk.book.costs(trade)[0] for trade in desk.book.trades]
    account = desk.snapshot()["account"]  # what the first page to open would be shown
    assert len(nets) >= 5
    assert account["balance"] == pytest.approx(1000.0 + sum(nets))
    assert account["generated"] == pytest.approx(sum(nets))
    assert account["trades"] == len(nets)
    assert len(account["history"]) == len(nets) + 1
    assert account["max_drawdown"] > 0


def test_with_no_page_open_an_emptied_account_stops_auto_and_says_why(clock):
    desk = Desk(Simulator(seed=5), seconds_per_bar=1.0, auto=True, start_balance=20.0)

    async def fake_sleep(seconds):
        clock.now += seconds

    asyncio.run(keep_time(desk, clock, sleep=fake_sleep, rounds=int(2000 / TICK_SECONDS)))

    account = desk.snapshot()["account"]
    assert account["empty"] is True and account["balance"] <= 0
    assert desk.auto is False
    assert "auto-trade switched itself off" in account["status"]


# ---- the launcher: automated unless told otherwise ----


def started_desk(monkeypatch, arguments):
    """Run the launcher with these options, without really serving, and return the desk it built."""
    captured = {}
    monkeypatch.setattr(launcher.uvicorn, "run", lambda app, **settings: captured.update(desk=app.state.desk))
    launcher.main(arguments)
    return captured["desk"]


def test_the_terminal_starts_with_auto_on_the_smallest_size_and_1000_dollars(monkeypatch):
    desk = started_desk(monkeypatch, [])

    assert desk.auto is True
    assert desk.size == "smallest"
    assert desk.account.start_balance == 1000.0


def test_manual_starts_with_auto_off_and_auto_is_still_accepted(monkeypatch):
    assert started_desk(monkeypatch, ["--manual"]).auto is False
    assert started_desk(monkeypatch, ["--auto"]).auto is True


def test_the_launcher_takes_a_starting_balance_and_a_size(monkeypatch):
    desk = started_desk(monkeypatch, ["--start-balance", "250", "--size", "full"])

    assert desk.account.start_balance == 250.0
    assert desk.size == "full"


@pytest.mark.parametrize("bad", ["0", "-5", "nan", "inf"])
def test_the_launcher_refuses_a_starting_balance_that_cannot_work(monkeypatch, bad):
    with pytest.raises(SystemExit) as stop:
        started_desk(monkeypatch, [f"--start-balance={bad}"])

    assert "above zero" in str(stop.value)


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/static/charts.js", "/static/style.css"])
def test_the_browser_is_told_to_recheck_the_pages_files_every_time(client, path):
    # Otherwise, after an update, a browser can pair the new page with an old script it kept.
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"


def test_the_page_links_each_file_with_its_version_so_an_old_copy_is_never_reused(client):
    # A browser that kept an old charts.js once drew a blank account chart next to a new page.
    html = client.get("/").text

    for name in ("style.css", "charts.js", "app.js"):
        assert f"/static/{name}?v=" in html
        link = html.split(f"/static/{name}")[1].split('"')[0]
        assert client.get(f"/static/{name}{link}").status_code == 200
