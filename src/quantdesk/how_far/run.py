"""The one test of the How Far tab's direction rule, over every development hour.

Run it with: .venv/bin/python -m quantdesk.how_far.run

The rule, the costs and what counts as passing were fixed in RESEARCH_LOG.md first. The result is
added to the log before it is printed. It refuses to run twice.
"""

import json

import numpy as np
import pandas as pd

from quantdesk.backtest.costs import CostModel
from quantdesk.backtest.trades import ledger
from quantdesk.config import REPORTS_DIR
from quantdesk.how_far.feed import bars_by_hour, load_feed
from quantdesk.how_far.rule import finish_trade, plan_trade
from quantdesk.research_log import append_entry
from quantdesk.terminal.account import Account

FOLDER = REPORTS_DIR / "how_far"
DRAWS = 10_000


def all_trades(feed: dict, multiple: float = 1.0) -> pd.DataFrame:
    """Every trade the rule flags, one row each, with costs taken off."""
    bar_at = bars_by_hour(feed)
    trades = []
    for forecast in feed["forecasts"]:
        plan = plan_trade(forecast)
        if plan is not None:
            trades.append(finish_trade(plan, forecast, bar_at[(forecast["session"], forecast["next_hour"])]))
    return ledger(trades, CostModel(multiple=multiple))


def interval_by_day(trades: pd.DataFrame, column: str, draws: int = DRAWS, seed: int = 0) -> list[float]:
    """The 95% interval for the mean per trade, redrawing whole days so linked trades stay together."""
    days = trades.groupby("session")[column].agg(["sum", "count"]).to_numpy()
    picks = np.random.default_rng(seed).integers(0, len(days), size=(draws, len(days)))
    totals = days[picks].sum(axis=1)
    return np.percentile(totals[:, 0] / totals[:, 1], [2.5, 97.5]).round(2).tolist()


def paper_account(nets) -> dict:
    """What a $1,000 account would have done, stopping when it is empty."""
    account = Account()
    for net in nets:
        if account.is_empty:
            break
        account.record(net)
    return {"balance": account.balance, "trades": account.trades, "emptied": account.is_empty,
            "max_drawdown": round(account.max_drawdown, 2)}


def summarise(feed: dict) -> tuple[dict, pd.DataFrame]:
    """Every number the report needs, and the list of trades behind it."""
    trades = all_trades(feed)
    net, double = trades["net"], all_trades(feed, multiple=2.0)["net"]
    low, high = interval_by_day(trades, "net")
    by = lambda keys: {str(name): {"trades": len(rows), "mean_net": round(rows["net"].mean(), 2)}
                       for name, rows in trades.groupby(keys)}
    return {
        "first_day": feed["forecasts"][0]["session"], "last_day": feed["forecasts"][-1]["session"],
        "days": len({f["session"] for f in feed["forecasts"]}), "hours": len(feed["forecasts"]),
        "trades": len(trades), "win_share": round((net > 0).mean(), 4),
        "mean_gross": round(trades["gross"].mean(), 2), "gross_interval": interval_by_day(trades, "gross"),
        "mean_net": round(net.mean(), 2), "net_interval": [low, high], "total_net": round(net.sum(), 2),
        "mean_net_double_costs": round(double.mean(), 2), "supported": bool(net.mean() > 0 and low > 0),
        "by_side": by("side"), "by_exit": by("exit_reason"), "by_year": by(trades["session"].str[:4]),
        "account": paper_account(net),
    }, trades


def main() -> None:
    """Run the test once, log it, then print it."""
    path = FOLDER / "dev_summary.json"
    if path.exists():
        raise SystemExit(f"This test has already been run: see {path}. It is run once.")
    summary, trades = summarise(load_feed())
    FOLDER.mkdir(parents=True, exist_ok=True)
    trades.to_csv(FOLDER / "dev_trades.csv", index=False)
    path.write_text(json.dumps(summary, indent=2))
    append_entry(
        title="How Far tab: the direction rule, run once on development days",
        hypothesis="Unchanged from the pre-registration entry of 2026-12-18.",
        rule="As pre-registered, no changes. Code: src/quantdesk/how_far/rule.py and run.py.",
        data=f"{summary['hours']} forecast hours on {summary['days']} days, {summary['first_day']} to {summary['last_day']}.",
        result=f"{'SUPPORTED' if summary['supported'] else 'NO EDGE SHOWN'} by the pre-registered kill rule. {json.dumps(summary)}",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
