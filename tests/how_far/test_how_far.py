"""Tests for the How Far tab: the rule, the desk and its addresses. Made-up prices, no network."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from quantdesk.how_far import feed as feeds
from quantdesk.how_far.desk import HowFarDesk
from quantdesk.how_far.rule import Plan, how_it_ended, plan_trade
from quantdesk.how_far.straddle import finish, worth_buying
from quantdesk.how_far.run import all_trades, interval_by_day, paper_account, summarise
from quantdesk.terminal.server import create_app

HOURS = ["09:30", "10:30", "11:30", "12:30"]


def forecast(session, hour, following, m=1.5, w=1.2, price=100.0):
    """One forecast whose range runs from 10% below the price to 10% above."""
    edge = lambda level: {"level": level, "touch": 0.4, "finish": 0.2, "k": 1.0, "count": 120, "ratio": 2.0}
    return {"session": session, "clock_hour": hour, "next_hour": following, "minutes": 60, "price": price, "m": m, "w": w,
            "up": edge(price * 1.1), "down": edge(price * 0.9), "levels": [edge(105.0), edge(95.0)]}


def made_up_feed(days=3, m=1.5, w=1.2, close=104.0, high=105.0, low=99.0):
    """A few days of four hourly bars, with three forecasts a day."""
    bars, forecasts = [], []
    for day in range(days):
        session = f"2025-01-{day + 1:02}"
        for hour in HOURS:
            bars.append({"session": session, "clock_hour": hour, "open": 100.0, "high": high, "low": low, "close": close})
        for hour, following in zip(HOURS, HOURS[1:]):
            forecasts.append(forecast(session, hour, following, m, w))
    return {"bars": bars, "forecasts": forecasts, "days": [straddle(day) for day in range(1, days)]}


def straddle(day, price=300.0, expected=400.0, close=5000.0, next_close=5050.0):
    """One day's straddle. Its cost is $7 on top of the price, and it pays $10 for each point moved."""
    return {"session": f"2025-01-{day:02}", "next_session": f"2025-01-{day + 1:02}", "close": close,
            "next_close": next_close, "vix1d": 12.0, "price": price, "cost": 7.0, "expected": expected}


@pytest.fixture
def desk():
    """Three days: it buys at the first close (pays $500) and at the second (pays $500)."""
    return HowFarDesk(made_up_feed(), seconds_per_hour=10)


def play(desk, hours):
    """Let this many hours pass."""
    for _ in range(hours):
        desk.step()
    return desk.snapshot()


# ---- the straddle ----


def test_it_buys_only_when_it_expects_more_than_the_full_cost():
    assert worth_buying(straddle(1, price=300, expected=307.01))
    assert not worth_buying(straddle(1, price=300, expected=307))


@pytest.mark.parametrize("next_close, net", [(5050.0, 193), (4950.0, 193), (5000.0, -307)])
def test_up_and_down_pay_the_same_and_the_cost_is_the_most_it_can_lose(next_close, net):
    assert finish(straddle(1, next_close=next_close))["net"] == net


# ---- the first version: the direction rule, kept as the record of its test ----


def test_the_rule_follows_the_last_hour_only_when_both_checks_pass():
    assert plan_trade(forecast("d", "09:30", "10:30", m=1.0, w=1.0)).side == "buy"
    assert plan_trade(forecast("d", "09:30", "10:30", m=-1.0, w=1.0)).side == "sell"
    assert plan_trade(forecast("d", "09:30", "10:30", m=0.99, w=3)) is None
    assert plan_trade(forecast("d", "09:30", "10:30", m=3, w=0.99)) is None


def test_a_sell_has_its_target_below_and_its_stop_above():
    plan = plan_trade(forecast("d", "09:30", "10:30", m=-2))
    assert plan.target < plan.entry < plan.stop


@pytest.mark.parametrize("side, high, low, expected", [
    ("buy", 111, 99, (110, "target")), ("buy", 105, 89, (90, "stop")), ("buy", 105, 99, (103, "hour end")),
    ("buy", 111, 89, (90, "stop")), ("sell", 105, 89, (90, "target")), ("sell", 111, 99, (110, "stop")),
    ("sell", 111, 89, (110, "stop")), ("buy", 110, 99, (110, "target")),
])
def test_how_trades_end(side, high, low, expected):
    plan = Plan("buy", 100, 110, 90) if side == "buy" else Plan("sell", 100, 90, 110)
    assert how_it_ended(plan, {"high": high, "low": low, "close": 103}) == expected


# ---- the desk ----


def test_it_buys_at_the_close_and_settles_at_the_next_one(desk):
    assert desk.snapshot()["decision"] == {"state": "waiting"}
    assert play(desk, 2)["decision"]["state"] == "waiting"
    bought = play(desk, 1)
    assert bought["decision"]["state"] == "open" and bought["decision"]["cost"] == 307
    assert (bought["decision"]["below"], bought["decision"]["above"]) == (4969.3, 5030.7)
    assert [bar["bought"] for bar in bought["bars"]][-2:] == [True, False]  # the first day's last bar
    assert play(desk, 2)["account"]["trades"] == 0
    assert play(desk, 1)["account"]["made"] == 193


def test_the_page_is_never_sent_how_a_held_straddle_ends(desk):
    other = made_up_feed()
    other["days"][0]["next_close"] = 1234.5
    changed = HowFarDesk(other, seconds_per_hour=10)
    for _ in range(6):
        assert changed.snapshot() == desk.snapshot()
        changed.step(), desk.step()
    assert changed.snapshot() != desk.snapshot()


def test_it_skips_a_day_that_costs_too_much_and_one_it_cannot_afford():
    feed = made_up_feed(days=4)
    feed["days"][0].update(expected=100.0)
    feed["days"][1].update(price=2000.0, expected=3000.0)
    desk = HowFarDesk(feed, seconds_per_hour=10)
    assert play(desk, 3)["decision"]["state"] == "none"
    assert play(desk, 3)["decision"]["state"] == "short"
    assert play(desk, 3)["decision"]["state"] == "open"
    assert desk.flags == 2 and desk.account.trades == 0


def test_changing_the_coming_hour_changes_nothing_on_screen_now(desk):
    other = made_up_feed()
    other["bars"][1].update(high=999.0, low=1.0, close=500.0)
    assert HowFarDesk(other, seconds_per_hour=10).snapshot() == desk.snapshot()


def test_the_clock_plays_hours_and_pausing_holds_it(desk):
    desk.advance(0)
    desk.advance(25)
    assert desk.now == 2 and desk.fraction == pytest.approx(0.5)
    desk.paused = True
    desk.advance(500)
    assert desk.now == 2
    desk.paused = False
    desk.advance(504)
    assert desk.now == 2 and desk.fraction == pytest.approx(0.9)
    desk.advance(506)
    assert desk.now == 3


def test_it_stops_at_the_last_hour_and_can_start_over(desk):
    for _ in range(20):
        desk.step()
    assert desk.finished and desk.account.trades == 2 and desk.snapshot()["decision"] == {"state": "finished"}
    assert desk.snapshot()["bars"][-1]["clock_hour"] == "12:30"
    desk.start_over()
    assert desk.now == 0 and desk.account.balance == 1000 and desk.held is None and not desk.trades


def test_with_auto_off_a_held_straddle_still_ends_but_no_new_one_is_bought(desk):
    play(desk, 3)
    desk.set_auto(False)
    later = play(desk, 3)
    assert later["account"]["trades"] == 1 and later["account"]["flags"] == 2
    assert later["decision"]["state"] == "off"


# ---- the direction rule's test run ----


def test_the_run_adds_up_the_trades():
    feed = made_up_feed()
    trades = all_trades(feed)
    assert trades["net"].round(2).tolist() == [15.5] * 9
    assert paper_account(trades["net"])["balance"] == 1139.5
    assert summarise(feed)[0]["supported"] is True


def test_the_interval_holds_the_mean_when_every_day_is_the_same():
    trades = all_trades(made_up_feed(days=5))
    assert interval_by_day(trades, "net", draws=50) == [15.5, 15.5]


# ---- the saved forecasts ----


def test_a_missing_file_says_how_to_make_it(tmp_path):
    with pytest.raises(feeds.FeedMissing, match="howfar.export"):
        feeds.load_feed(tmp_path / "feed.json")


def test_days_after_the_allowed_ones_are_refused(tmp_path):
    feed = made_up_feed()
    feed["bars"][-1]["session"] = "2026-06-18"
    (tmp_path / "feed.json").write_text(json.dumps(feed))
    with pytest.raises(ValueError, match="2026-06-17"):
        feeds.load_feed(tmp_path / "feed.json")


def test_a_file_from_before_the_straddles_says_how_to_remake_it(tmp_path):
    feed = made_up_feed()
    del feed["days"]
    (tmp_path / "feed.json").write_text(json.dumps(feed))
    with pytest.raises(feeds.FeedMissing, match="howfar.export"):
        feeds.load_feed(tmp_path / "feed.json")


def test_track_a_never_reads_these_prices():
    for path in (feeds.DATA_DIR.parent / "src" / "quantdesk" / "track_a").glob("*.py"):
        assert "how_far" not in path.read_text()


# ---- the addresses ----


def test_the_tab_is_served_and_its_controls_work(desk):
    client = TestClient(create_app(clock=lambda: 1.0, how_far=desk))
    page = client.get("/how-far").text
    assert "PAPER ONLY" in page and "/static/bars.js?v=" in page and 'href="/"' in page
    assert 'href="/how-far"' in client.get("/").text
    assert client.get("/api/how-far/state").json()["account"]["balance"] == 1000
    assert client.post("/api/how-far/speed", json={"seconds_per_hour": 2}).json()["clock"]["seconds_per_hour"] == 2
    assert client.post("/api/how-far/speed", json={"seconds_per_hour": 0}).status_code == 422
    assert client.post("/api/how-far/pause", json={"on": True}).json()["clock"]["paused"] is True
    assert client.post("/api/how-far/auto", json={"on": False}).json()["account"]["auto"] is False
    assert client.post("/api/how-far/auto", json={"on": "yes"}).status_code == 422
    assert client.post("/api/how-far/restart").status_code == 200


def test_without_forecasts_gapline_still_works_and_the_tab_says_why():
    client = TestClient(create_app(clock=lambda: 1.0, how_far_problem="Make them with: x"))
    assert client.get("/api/state").status_code == 200
    answer = client.get("/api/how-far/state")
    assert answer.status_code == 503 and "Make them" in answer.json()["detail"]


def test_the_two_accounts_are_separate_and_both_totals_are_on_offer(desk):
    client = TestClient(create_app(clock=lambda: 1.0, how_far=desk))
    play(desk, 6)
    both = client.get("/api/accounts").json()
    assert both["how_far"] == {"start": 1000, "made": 193, "trades": 1}
    assert both["gap"] == {"start": 1000, "made": 0, "trades": 0}
    for page in ("/", "/how-far"):
        assert 'data-account="gap"' in client.get(page).text and 'data-account="how_far"' in client.get(page).text
    assert TestClient(create_app(clock=lambda: 1.0)).get("/api/accounts").json()["how_far"] is None
