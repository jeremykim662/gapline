"""The How Far tab's trade: one straddle a day, bought only when we expect it to pay more than it costs.

A straddle is two options bought together: one pays if the S&P 500 goes up, the other if it goes down.
So it needs a guess about how far, which is what the model is good at, and none about which way.
The most it can lose is what was paid for it.

The daily forecasts and prices come ready-made from the How Far project (src/howfar/options/). The prices
are worked out from VIX1D, Cboe's index of one-day option prices. They are estimates, not real quotes.
"""

DOLLARS_PER_POINT = 10.0  # one XSP contract: a tenth of the index, times 100


def total_cost(day: dict) -> float:
    """What one straddle costs in all: its price plus fees and the gap between buy and sell prices."""
    return day["price"] + day["cost"]


def worth_buying(day: dict) -> bool:
    """The rule: buy if we expect it to pay out more than it costs."""
    return day["expected"] > total_cost(day)


def pays(day: dict, index_price: float) -> float:
    """What the straddle pays if it ends with the index at this price. Up and down count the same."""
    return abs(index_price - day["close"]) * DOLLARS_PER_POINT


def finish(day: dict) -> dict:
    """The finished trade, settled at the next day's close."""
    paid_out = pays(day, day["next_close"])
    return {"session": day["session"], "ended": day["next_session"], "cost": round(total_cost(day), 2),
            "paid_out": round(paid_out, 2), "net": round(paid_out - total_cost(day), 2)}
