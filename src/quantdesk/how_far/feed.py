"""Reads the file of forecasts made by the How Far project. No forecasting happens in this project.

The file is data/how_far/feed.json. It holds S&P 500 hourly bars, one forecast per hour, one straddle
price per day and how the straddle rule tested, for How Far's development days only. Some of those days are inside Track A's locked period. That is why this
reader is kept away from Track A: nothing in track_a may import it.
"""

import json
from pathlib import Path

from quantdesk.config import DATA_DIR

FEED_PATH = DATA_DIR / "how_far" / "feed.json"
LAST_DAY = "2026-06-17"  # How Far's test days start after this and have been used up
EXPORT_COMMAND = 'cd "../How Far" && .venv/bin/python -m howfar.export --to "../Quant Research/data/how_far/feed.json"'


class FeedMissing(Exception):
    """Raised when the file is not there yet. The message says how to make it."""


def load_feed(path: Path = FEED_PATH) -> dict:
    """Read the file and check that it stops where it should. Returns {"bars", "forecasts", "days", "test"}."""
    if not path.exists():
        raise FeedMissing(f"No forecasts saved yet. Make them with: {EXPORT_COMMAND}")
    feed = json.loads(path.read_text(encoding="utf-8"))
    if "days" not in feed:
        raise FeedMissing(f"The saved forecasts are from before the daily straddles. Make them again with: {EXPORT_COMMAND}")
    last = max([bar["session"] for bar in feed["bars"]] + [day["next_session"] for day in feed["days"]])
    if last > LAST_DAY:
        raise ValueError(f"The forecasts run to {last}, but nothing after {LAST_DAY} may be used here.")
    return feed


def bars_by_hour(feed: dict) -> dict:
    """Look up any bar by its day and starting hour, such as ("2025-04-09", "10:30")."""
    return {(bar["session"], bar["clock_hour"]): bar for bar in feed["bars"]}
