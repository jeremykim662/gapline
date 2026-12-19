"""Make the website's How far hours: made-up prices, with real forecasts from the How Far model.

The terminal on my computer replays real S&P 500 hours, but those prices come from Yahoo and are not mine
to publish. So the website gets an invented market instead. The forecasts on it are worked out by the
same model, only from earlier made-up days. The dates are in 2030 so nobody takes them for real ones.

Run it from the How Far project, which holds the model:
  cd "../How Far" && .venv/bin/python "../Quant Research/tools/make_web_prices.py"
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from howfar.export import forecast_rows
from howfar.model.normal import CLOCK_HOURS, build_hours

OUT = Path(__file__).resolve().parents[1] / "web" / "made_up_hours.json"
DAYS = 265  # 60 days to learn what is normal, 100 for the bank of 600 hours, and the rest to show
# A normal move for each clock hour: a wild open, a quiet lunch, a short last half hour.
NORMAL = dict(zip(CLOCK_HOURS, [0.0045, 0.0030, 0.0025, 0.0020, 0.0022, 0.0026, 0.0016]))


def made_up_bars(seed: int = 1) -> pd.DataFrame:
    """An invented index, hour by hour. Big hours make the next ones wider; up or down is a coin flip."""
    rng = np.random.default_rng(seed)
    price, last_size, slow, rows = 6000.0, 1.0, 1.0, []
    for day in pd.bdate_range("2030-01-07", periods=DAYS).strftime("%Y-%m-%d"):
        price *= np.exp(rng.normal(0, 0.004))  # the overnight jump
        for hour in CLOCK_HOURS:
            width = np.sqrt(0.25 + 0.25 * min(last_size**2, 9) + 0.5 * slow)
            steps = rng.normal(0, NORMAL[hour] * width / np.sqrt(60), 60).cumsum()
            path = price * np.exp(np.concatenate([[0.0], steps]))
            rows.append([day, hour, path[0], path.max(), path.min(), path[-1]])
            last_size, price = abs(steps[-1]) / NORMAL[hour], path[-1]
            slow = 0.9 * slow + 0.1 * min(last_size**2, 9)
    return pd.DataFrame(rows, columns=["session", "clock_hour", "open", "high", "low", "close"])


def shorter(value):
    """Round every number in the file to 7 figures, which is more than the page shows, to keep it small."""
    if isinstance(value, dict):
        return {key: shorter(item) for key, item in value.items()}
    if isinstance(value, list):
        return [shorter(item) for item in value]
    return float(f"{value:.7g}") if isinstance(value, float) else value


def main() -> None:
    """Build the market, forecast every hour that has enough history, and save both."""
    bars = made_up_bars()
    forecasts = forecast_rows(build_hours(bars, bars))
    shown = bars[bars["session"] >= bars["session"].unique()[-(len(forecasts) // 6 + 5)]]
    OUT.write_text(json.dumps(shorter({"bars": shown.to_dict("records"), "forecasts": forecasts}), allow_nan=False))
    print(f"Wrote {len(shown)} bars and {len(forecasts)} forecasts ({OUT.stat().st_size / 1e6:.1f} MB) to {OUT}")


if __name__ == "__main__":
    main()
