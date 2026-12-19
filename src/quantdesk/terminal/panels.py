"""Turns Gapline's numbers into the plain dictionaries the web page draws, one function per panel.

Nothing is calculated in the browser. Every number and every line of text the
page shows is prepared here (or in analysis.py) and sent as JSON.
"""

from dataclasses import asdict
from decimal import Decimal

import numpy as np

from quantdesk.backtest.trades import Leg, Trade
from quantdesk.config import CONTRACTS
from quantdesk.terminal.analysis import NO_DEPTH_TEXT, PERCENTILE, BarAnalysis
from quantdesk.terminal.formats import bracketed, money, num, shown, signed, signed_money, whole_or_cents
from quantdesk.terminal.paper import SIZES, PaperBook, hedge_quantity
from quantdesk.terminal.simulator import EXACT_PRICE_DECIMALS, PRICE_DECIMALS, SYMBOLS, Simulator, bar_label

HISTOGRAM_BINS = 31

# Decimals used where a sum is printed in full (the hedge calculator and the math
# band). The answer of each printed sum is worked out from the numbers as printed,
# so a reader checking a line with a calculator gets the same last digit. The
# trading decisions always use the full, unrounded numbers.
MOVE_DECIMALS = 4
COEFFICIENT_DECIMALS = 6
RATIO_DECIMALS = 4
Q_DECIMALS = 4

DEPTH_NOTE = "Depth is invented here: pass rates say nothing about real markets."


def rounded(value, decimals: int = 2):
    """A plain Python number rounded for sending to the page. None stays None."""
    if value is None:
        return None
    return round(float(value), decimals)


# ---- panel 1: the price charts ----


def candle(bar, marker: str | None) -> dict:
    """One bar for the chart. marker is "buy" or "sell" on a bar where a signal fired."""
    return {
        "label": bar_label(bar.index),
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "marker": marker,
    }


def charts_panel(sim: Simulator, markers: dict, chart_bars: int) -> dict:
    """The last `chart_bars` finished bars plus the forming one, for each symbol.

    `markers` maps a bar's index to "buy" or "sell" where a signal fired. Signals
    come from the NQ/ES/ZN model as a whole, so the same bars are marked on NQ and ES.
    """
    charts = {}
    for symbol in SYMBOLS:
        bars = sim.closed_bars(symbol)[-chart_bars:]
        show_markers = symbol in ("NQ", "ES")
        candles = []
        for bar in bars:
            candles.append(candle(bar, markers.get(bar.index) if show_markers else None))
        forming = sim.forming_bar(symbol)
        candles.append(candle(forming, None))
        charts[symbol] = {
            "candles": candles,
            "last": forming.close,
            "change": rounded(forming.close - forming.open, PRICE_DECIMALS[symbol]),
            "decimals": PRICE_DECIMALS[symbol],
        }
    return charts


# ---- panel 2: the price ladders ----


def ladders_panel(sim: Simulator) -> dict:
    """The order book for each symbol, or None for each when there is no depth data."""
    ladders = {}
    for symbol in SYMBOLS:
        ladder = sim.ladder(symbol)
        if ladder is not None:
            ladder["decimals"] = PRICE_DECIMALS[symbol]
            ladder["bid_total"] = sum(size for _, size in ladder["bids"])
            ladder["ask_total"] = sum(size for _, size in ladder["asks"])
        ladders[symbol] = ladder
    return ladders


# ---- panel 3: the three strips over time ----


def strips_panel(history: list[BarAnalysis], slots: int) -> dict:
    """The gap with its threshold, Depth Q, and the two errors, one value per recent bar.

    Q and the errors are None when there is no depth data.
    """
    has_depth = len(history) > 0 and history[-1].q is not None
    strips = {
        "slots": slots,
        "labels": [bar_label(a.index) for a in history],
        "gap": [rounded(a.gap) for a in history],
        "threshold": [rounded(a.fit.threshold) for a in history],
        "signal": [a.signal for a in history],
        "q": None,
        "error_with": None,
        "error_without": None,
        "no_depth_text": NO_DEPTH_TEXT,
    }
    if has_depth:
        strips["q"] = [rounded(a.q, 4) for a in history]
        strips["error_with"] = [rounded(a.error_with) for a in history]
        strips["error_without"] = [rounded(a.error_without) for a in history]
    return strips


# ---- panel 4: the scatter ----


def scatter_panel(analysis: BarAnalysis, window_nq_moves: np.ndarray) -> dict:
    """NQ's actual move against the move the rule predicted, for every bar in the window.

    A bar the rule explains perfectly sits on the line actual = predicted. The
    latest bar is drawn where it landed, with a marker on the line where the rule
    says it should have been. The distance between the two is the gap.
    """
    predicted = window_nq_moves - analysis.fit.residuals
    points = []
    for x, y in zip(predicted, window_nq_moves):
        points.append([rounded(x), rounded(y)])
    low = rounded(min(predicted.min(), analysis.predicted))
    high = rounded(max(predicted.max(), analysis.predicted))
    return {
        "points": points,
        "line": [[low, low], [high, high]],
        "latest": [rounded(analysis.predicted), rounded(analysis.nq_move)],
        "expected": [rounded(analysis.predicted), rounded(analysis.predicted)],
        "gap": rounded(analysis.gap),
    }


# ---- panel 5: the histogram ----


def histogram_panel(analysis: BarAnalysis) -> dict:
    """How the window's past gaps are spread out, with the threshold and the current gap to mark on it."""
    gaps = analysis.fit.residuals
    reach = max(float(np.abs(gaps).max()), abs(analysis.gap)) * 1.05
    counts, edges = np.histogram(gaps, bins=HISTOGRAM_BINS, range=(-reach, reach))
    return {
        "edges": [rounded(edge, 3) for edge in edges],
        "counts": [int(count) for count in counts],
        "threshold": rounded(analysis.fit.threshold),
        "gap": rounded(analysis.gap),
        "percentile": PERCENTILE,
    }


# ---- panel 6: the checklist and the signal ----


def checks_panel(analysis: BarAnalysis) -> list[dict]:
    """The three entry checks as plain dictionaries."""
    return [asdict(check) for check in analysis.checks]


def capital(text: str) -> str:
    """The same text with its first letter in upper case."""
    return text[:1].upper() + text[1:]


def pair_text(side: str, size: str, es_contracts: int) -> str:
    """Words for the pair, e.g. 'buy 1 NQ, sell 2 ES'."""
    spec = SIZES[size]
    other = "sell" if side == "buy" else "buy"
    return f"{side} {spec['nq_contracts']} {spec['nq_symbol']}, {other} {es_contracts} {spec['es_symbol']}"


def signal_panel(analysis: BarAnalysis, hedge: dict, depth_available: bool) -> dict:
    """Whether the latest finished bar fired a signal, and what the trade would be."""
    label = bar_label(analysis.index)
    if analysis.signal:
        text = f"Signal on bar {label}: {pair_text(analysis.side, 'full', hedge['rounded'])}"
    else:
        text = f"No signal on bar {label}"
    basis = "all three checks" if depth_available else "check 1 alone (no depth data)"
    return {"fired": analysis.signal, "side": analysis.side, "bar_label": label, "text": text, "basis": basis}


# ---- panel 7: the hedge calculator ----


def hedge_panel(analysis: BarAnalysis, nq_price: float, es_price: float) -> dict:
    """How many ES contracts offset one NQ, with the formula written out in numbers.

    The printed ratio is worked out from the printed b1 and dollar values, so the
    line adds up exactly. The whole contract counts come from the unrounded ratio.
    """
    b1 = analysis.fit.b1
    nq_mult = CONTRACTS["NQ"]["multiplier"]
    es_mult = CONTRACTS["ES"]["multiplier"]
    nq_dollars = nq_price * nq_mult
    es_dollars = es_price * es_mult
    exact, whole = hedge_quantity("full", b1, nq_price, es_price)
    micro_exact, micro_whole = hedge_quantity("micro", b1, nq_price, es_price)
    smallest_exact, smallest_whole = hedge_quantity("smallest", b1, nq_price, es_price)
    micro_nq = SIZES["micro"]["nq_contracts"]

    b1_printed = shown(b1, RATIO_DECIMALS)
    ratio_printed = shown(b1_printed * Decimal(str(nq_dollars)) / Decimal(str(es_dollars)), RATIO_DECIMALS)
    micro_printed = micro_nq * ratio_printed
    return {
        "formula": f"b1 × (NQ price × {money(nq_mult, 0)}) ÷ (ES price × {money(es_mult, 0)})",
        "numbers": (
            f"{num(b1_printed, RATIO_DECIMALS)} × {whole_or_cents(nq_dollars)} ÷ {whole_or_cents(es_dollars)}"
            f" = {num(ratio_printed, RATIO_DECIMALS)} ES per NQ"
        ),
        "result": f"1 NQ against {whole} ES (rounded from {num(ratio_printed, RATIO_DECIMALS)})",
        "micro_result": (
            f"{micro_nq} MNQ against {micro_whole} MES (rounded from {num(micro_printed, RATIO_DECIMALS - 1)})"
        ),
        "b1": rounded(b1, 4),
        "nq_price": nq_price,
        "es_price": es_price,
        "nq_dollars": rounded(nq_dollars),
        "es_dollars": rounded(es_dollars),
        "raw": rounded(exact, 4),
        "rounded": whole,
        "micro_raw": rounded(micro_exact, 4),
        "micro_rounded": micro_whole,
        "smallest_raw": rounded(smallest_exact, 4),
        "smallest_rounded": smallest_whole,
        "micro_line": f"Micros: 1 MNQ against {smallest_whole} MES, or {micro_nq} MNQ against {micro_whole} MES",
    }


# ---- panel 8: the order ticket and the P&L ----


def round_trip_cost(book: PaperBook, size: str, es_contracts: int) -> float:
    """Dollars the cost model charges to get in and out of one pair of this size."""
    spec = SIZES[size]
    legs = [
        Leg(spec["nq_symbol"], spec["nq_contracts"], 0.0, 0.0, CONTRACTS[spec["nq_symbol"]]["multiplier"]),
        Leg(spec["es_symbol"], -es_contracts, 0.0, 0.0, CONTRACTS[spec["es_symbol"]]["multiplier"]),
    ]
    return book.costs(Trade(None, None, legs, "quote"))[0]


def size_notes(es_by_size: dict, nq_price: float, start_balance: float) -> dict:
    """One line per contract choice saying what it is and how large it is next to the account.

    The dollar figure is the value of the NQ side (contracts x dollars a point x
    the NQ price). Even the smallest choice is many times the account, which is
    why the account panel says margin is ignored.
    """
    def how_large(size: str) -> str:
        spec = SIZES[size]
        value = spec["nq_contracts"] * CONTRACTS[spec["nq_symbol"]]["multiplier"] * nq_price
        times = num(round(value / start_balance), 0)
        return f"About {money(round(value, -2), 0)} of NQ, {times} times the {money(start_balance, 0)} account."

    micro_nq = SIZES["micro"]["nq_contracts"]
    return {
        "smallest": f"1 MNQ × $2 a point against {es_by_size['smallest']} MES × $5 a point. {how_large('smallest')}",
        "micro": (
            f"Not smaller: {micro_nq} MNQ × $2 = 1 NQ × $20 a point. {how_large('micro')}"
            " Finer hedge, higher costs."
        ),
        "full": f"1 NQ × $20 a point against {es_by_size['full']} ES × $50 a point. {how_large('full')}",
    }


def ticket_panel(book: PaperBook, hedge: dict) -> dict:
    """What each ticket button would do, for the three contract choices, and what the round trip costs."""
    ticket = {}
    es_by_size = {"smallest": hedge["smallest_rounded"], "micro": hedge["micro_rounded"], "full": hedge["rounded"]}
    notes = size_notes(es_by_size, hedge["nq_price"], book.account.start_balance)
    for size, es_contracts in es_by_size.items():
        cost = round_trip_cost(book, size, es_contracts)
        ticket[size] = {
            "buy_label": capital(pair_text("buy", size, es_contracts)),
            "sell_label": capital(pair_text("sell", size, es_contracts)),
            "cost_text": f"Costs in and out: {money(cost)}",
            "note": notes[size],
        }
    return ticket


def position_text(trade: Trade, status: str, exit_bar: int | None) -> str:
    """One line saying what the P&L table is showing.

    `exit_bar` is the bar at whose close an open position exits by itself, or None if it is held.
    """
    side = trade.meta["side"]
    es_contracts = abs(trade.legs[1].contracts)
    pair = pair_text(side, trade.meta["size"], es_contracts)
    who = "auto" if trade.meta["source"] == "auto" else "by hand"
    if status == "open":
        ending = "held until you flatten"
        if exit_bar is not None:
            ending = f"exits at the close of bar {bar_label(exit_bar)}"
        return f"Open since {trade.entry_time} ({who}): {pair}; {ending}"
    return f"Last trade {trade.entry_time} to {trade.exit_time} ({who}): {pair}; closed by {trade.exit_reason}"


def pnl_panel(book: PaperBook) -> dict:
    """P&L per leg and in total, before and after costs, for the open position or else the last trade."""
    trade = book.open_trade()
    status = "open"
    if trade is None and book.trades:
        trade = book.trades[-1]
        status = "closed"
    if trade is None:
        return {"status": "none", "text": "No paper trade yet", "legs": [],
                "gross": None, "cost": None, "net": None, "net_double_cost": None}

    legs = []
    for leg in trade.legs:
        legs.append({
            "symbol": leg.symbol,
            "contracts": leg.contracts,
            "entry": leg.entry_price,
            "last": leg.exit_price,
            "pnl": rounded(leg.pnl),
        })
    cost, double_cost = book.costs(trade)
    exit_bar = book.position.exit_bar if book.position is not None else None
    return {
        "status": status,
        "text": position_text(trade, status, exit_bar),
        "legs": legs,
        "gross": rounded(trade.gross),
        "cost": rounded(cost),
        "net": rounded(trade.gross - cost),
        "net_double_cost": rounded(trade.gross - double_cost),
    }


def session_panel(book: PaperBook) -> dict:
    """Totals over every finished paper trade since the program started."""
    totals = book.session_totals()
    return {
        "trades": totals["trades"],
        "gross": rounded(totals["gross"]),
        "cost": rounded(totals["cost"]),
        "net": rounded(totals["net"]),
    }


def trades_panel(book: PaperBook, limit: int = 20) -> list[dict]:
    """The most recent finished paper trades, newest first, with dollars before and after costs."""
    rows = []
    for trade in reversed(book.trades[-limit:]):
        cost = book.costs(trade)[0]
        es_contracts = abs(trade.legs[1].contracts)
        rows.append({
            "entry": trade.entry_time,
            "exit": trade.exit_time,
            "pair": pair_text(trade.meta["side"], trade.meta["size"], es_contracts),
            "source": trade.meta["source"],
            "reason": trade.exit_reason,
            "gross": rounded(trade.gross),
            "net": rounded(trade.gross - cost),
        })
    return rows


# ---- the paper account ----

ACCOUNT_CHART_POINTS = 500  # the balance chart shows at most this many of the latest points


def account_status(empty: bool, auto_on: bool, auto_stopped: bool) -> str:
    """One line saying who is running the account right now, or why nobody is."""
    if empty and auto_stopped:
        return "Account empty: auto-trade switched itself off and new orders are refused. Reset the account to continue."
    if empty:
        return "Account empty: new orders are refused. Reset the account to continue."
    if auto_on:
        return "Auto-trade is on: the program trades this account by itself."
    return "Auto-trade is off: the account only changes when you place an order."


def account_panel(book: PaperBook, auto_on: bool, auto_stopped: bool) -> dict:
    """The paper account: what it started with, what it holds now, and how it got there.

    The open trade is shown separately (after the costs of getting in and out)
    and is not part of the balance until it closes. `history` is the balance
    after each closed trade, starting from the starting balance, for the chart.
    """
    account = book.account
    open_trade = book.open_trade()
    open_pnl = None if open_trade is None else open_trade.gross - book.costs(open_trade)[0]
    equity = account.equity(open_pnl)
    history = ([account.start_balance] + account.history)[-ACCOUNT_CHART_POINTS:]
    start_words = money(account.start_balance, 0)
    return {
        "start": account.start_balance,
        "balance": account.balance,
        "generated": rounded(account.money_generated),
        "generated_percent": rounded(account.money_generated_percent),
        "open_pnl": rounded(open_pnl),
        "equity": rounded(equity),
        "high": account.high,
        "max_drawdown": rounded(account.max_drawdown),
        "max_drawdown_percent": rounded(account.max_drawdown_percent),
        "trades": account.trades,
        "wins": account.wins,
        "losses": account.losses,
        "history": history,
        "empty": account.is_empty,
        "start_text": money(account.start_balance),
        "balance_text": money(account.balance),
        "generated_text": f"{signed_money(account.money_generated)} ({signed(account.money_generated_percent)}%)",
        "open_text": "none open" if open_pnl is None else f"{signed_money(open_pnl)}, not in the balance yet",
        "equity_text": money(equity),
        "drawdown_text": f"{money(-account.max_drawdown)} ({num(-account.max_drawdown_percent)}%)",
        "trades_text": f"{account.trades}: {account.wins} won, {account.losses} lost",
        "status": account_status(account.is_empty, auto_on, auto_stopped),
        "note": (
            "Paper account on simulated prices. Margin is ignored: a real broker would need far more than "
            f"{start_words} to hold these positions."
        ),
    }


AUTO_BADGE = "AUTO-TRADE ON · PAPER"


def auto_panel(on: bool, size: str, depth_available: bool, book: PaperBook, signals: int, skipped: int) -> dict:
    """Whether automatic paper trading is on, what rule it follows, and what it has done so far."""
    auto_trades = sum(1 for trade in book.trades if trade.meta["source"] == "auto")
    manual_trades = len(book.trades) - auto_trades
    checks = "all three checks" if depth_available else "check 1 alone (no depth data)"
    rule = f"Enters at the close of a bar that passes {checks}; exits one full bar later."
    seen = "1 signal seen" if signals == 1 else f"{signals} signals seen"
    status = f"On: {auto_trades} closed, {seen}" if on else f"Off: {seen}"
    return {
        "on": on,
        "size": size,
        "signals": signals,
        "skipped": skipped,
        "auto_trades": auto_trades,
        "manual_trades": manual_trades,
        "badge": AUTO_BADGE,
        "rule": rule,
        "status": status,
    }


# ---- panel 10: show the math ----


def math_block(title: str, formula: str, lines: list[str]) -> dict:
    """One entry of the math readout: a name, the formula, and the formula with numbers put in."""
    return {"title": title, "formula": formula, "lines": lines}


def printed_numbers(analysis: BarAnalysis) -> dict:
    """The fit, the moves, the prediction and the gap exactly as the math band prints them.

    The moves and coefficients are the real ones, rounded for printing. The
    prediction and the gap are then worked out from those printed values, so each
    printed sum adds up to its last digit. (They can differ from the unrounded gap
    used for decisions by a hair in the last decimal place.)
    """
    fit = analysis.fit
    a = shown(fit.a, COEFFICIENT_DECIMALS)
    b1 = shown(fit.b1, COEFFICIENT_DECIMALS)
    b2 = shown(fit.b2, COEFFICIENT_DECIMALS)
    nq = shown(analysis.nq_move, MOVE_DECIMALS)
    es = shown(analysis.es_move, MOVE_DECIMALS)
    zn = shown(analysis.zn_move, MOVE_DECIMALS)
    predicted = shown(a + b1 * es + b2 * zn, MOVE_DECIMALS)
    return {"a": a, "b1": b1, "b2": b2, "NQ": nq, "ES": es, "ZN": zn, "predicted": predicted, "gap": nq - predicted}


def move_lines(printed: dict, before: dict, now: dict) -> list[str]:
    """The move formula with each symbol's two closing prices put in, printed in full."""
    lines = []
    for symbol in SYMBOLS:
        decimals = EXACT_PRICE_DECIMALS[symbol]
        lines.append(
            f"{symbol}: 10,000 × ln({num(now[symbol], decimals)} ÷ {num(before[symbol], decimals)})"
            f" = {num(printed[symbol], MOVE_DECIMALS)} bp"
        )
    return lines


def printed_q(analysis: BarAnalysis) -> Decimal:
    """Depth Q worked out exactly from the whole-number bid and ask depth, rounded for printing."""
    bid = Decimal(int(analysis.bid_depth))
    ask = Decimal(int(analysis.ask_depth))
    return shown((Decimal("1.59") * bid - Decimal("3.36") * ask) / 100_000, Q_DECIMALS)


def depth_line(analysis: BarAnalysis) -> str:
    """The Depth Q formula with the bid and ask depth put in, or 'no depth data'."""
    if analysis.q is None:
        return NO_DEPTH_TEXT
    return (
        f"(1.59 × {num(analysis.bid_depth, 0)} − 3.36 × {num(analysis.ask_depth, 0)})"
        f" ÷ 100,000 = {num(printed_q(analysis), Q_DECIMALS)}"
    )


def q_inputs_panel(analysis: BarAnalysis) -> dict | None:
    """The bid and ask depth that went into Depth Q, or None when there is no depth data.

    These are NQ's book at the close of the latest finished bar. The ladder on
    the screen shows the book right now, inside the forming bar, so its totals
    are different numbers.
    """
    if analysis.q is None:
        return None
    label = bar_label(analysis.index)
    text = (
        f"bar {label} close: bid depth {num(analysis.bid_depth, 0)}, ask depth {num(analysis.ask_depth, 0)},"
        f" Q {num(printed_q(analysis), Q_DECIMALS)}"
    )
    return {
        "bar_label": label,
        "bid_depth": analysis.bid_depth,
        "ask_depth": analysis.ask_depth,
        "q": rounded(analysis.q, Q_DECIMALS),
        "text": text,
    }


def check_lines(analysis: BarAnalysis) -> list[str]:
    """Each entry check on one line: its numbers and how it came out."""
    words = {"pass": "pass", "fail": "fail", "no_data": ""}
    lines = []
    for position, check in enumerate(analysis.checks, start=1):
        line = f"{position}. {check.name.lower()}: {check.numbers}"
        if words[check.status]:
            line += f", {words[check.status]}"
        lines.append(line)
    return lines


def math_panel(analysis: BarAnalysis, before: dict, now: dict, hedge: dict) -> list[dict]:
    """Every formula for the latest finished bar with its numbers put in.

    `before` and `now` are the closing prices of the bar before and of the bar itself.
    """
    window = len(analysis.fit.residuals)
    label = bar_label(analysis.index)
    printed = printed_numbers(analysis)
    rule = "a + b1 × ES move + b2 × ZN move"
    checks_rule = "all three must pass" if analysis.q is not None else "check 1 alone, no depth data"
    coefficients = (
        f"a = {num(printed['a'], COEFFICIENT_DECIMALS)}, b1 = {num(printed['b1'], COEFFICIENT_DECIMALS)},"
        f" b2 = {num(printed['b2'], COEFFICIENT_DECIMALS)}"
    )
    predicted_sum = (
        f"{num(printed['a'], COEFFICIENT_DECIMALS)} + {num(printed['b1'], COEFFICIENT_DECIMALS)}"
        f" × {bracketed(printed['ES'], MOVE_DECIMALS)} + {bracketed(printed['b2'], COEFFICIENT_DECIMALS)}"
        f" × {bracketed(printed['ZN'], MOVE_DECIMALS)} = {num(printed['predicted'], MOVE_DECIMALS)} bp"
    )
    gap_sum = (
        f"{num(printed['NQ'], MOVE_DECIMALS)} − {bracketed(printed['predicted'], MOVE_DECIMALS)}"
        f" = {num(printed['gap'], MOVE_DECIMALS)} bp"
    )
    return [
        math_block("Move", "10,000 × ln(close ÷ previous close)", move_lines(printed, before, now)),
        math_block("Fitted rule", f"NQ move = {rule}",
                   [f"fitted on the {window} closed bars before this bar", coefficients]),
        math_block("Predicted NQ move", rule, [predicted_sum]),
        math_block("Gap", "actual NQ move − predicted NQ move", [gap_sum]),
        math_block("Threshold", f"{PERCENTILE}th percentile of |gap|, same {window} bars",
                   [f"{num(analysis.fit.threshold)} bp"]),
        math_block("Depth Q", f"(1.59 × bid − 3.36 × ask) ÷ 100,000, depth at the close of bar {label}",
                   [depth_line(analysis)]),
        math_block("Entry checks", checks_rule, check_lines(analysis)),
        math_block("Hedge", hedge["formula"], [hedge["numbers"], hedge["result"]]),
    ]


def pnl_math_block(book: PaperBook) -> dict:
    """The P&L formula with the open position's (or last trade's) numbers put in."""
    formula = "contracts × price change × multiplier"
    trade = book.open_trade() or (book.trades[-1] if book.trades else None)
    if trade is None:
        return math_block("P&L", formula, ["no paper trade yet"])

    lines = []
    for leg in trade.legs:
        lines.append(
            f"{leg.symbol}: {num(leg.contracts, 0)} × ({num(leg.exit_price, 2)} − {num(leg.entry_price, 2)})"
            f" × {money(leg.multiplier, 0)} = {signed_money(leg.pnl)}"
        )
    cost = book.costs(trade)[0]
    lines.append(f"total {signed_money(trade.gross)} − costs {money(cost)} = {signed_money(trade.gross - cost)}")
    return math_block("P&L", formula, lines)
