// Gapline's page logic: ask the server for the state once a second and fill the ten panels
// and the paper account.
//
// The server (Python) works out every number. This file only puts them on the page:
// text into elements, lists into rows, series into the canvas helpers in charts.js.
// The order ticket posts to this same local server and nowhere else.

(function () {
  "use strict";

  const POLL_EVERY_MS = 1000;
  const SYMBOLS = ["NQ", "ES", "ZN"];
  const MINUS = "−";

  let latest = null; // the most recent state from the server, kept for redrawing on resize
  let sendingAuto = false; // true while the auto switch or size choice is on its way to the server
  const drawnBefore = {}; // what each slow-changing panel last showed, to skip needless redraws

  // ---- small helpers ----

  function el(id) {
    return document.getElementById(id);
  }

  // A number as text, e.g. 25031.25 -> "25,031.25" and -5 -> "−5.00".
  function num(value, decimals) {
    return Charts.text(value, decimals);
  }

  // Dollars with a sign on gains and losses, e.g. 175 -> "+$175.00".
  function dollars(value) {
    if (value === null || value === undefined) return "";
    const body = "$" + num(Math.abs(value), 2);
    if (value > 0) return "+" + body;
    if (value < 0) return MINUS + body;
    return body;
  }

  // Put a number in an element and colour it green above zero, red below.
  function showSigned(element, value, words) {
    element.textContent = words;
    element.classList.toggle("up", value > 0);
    element.classList.toggle("down", value < 0);
  }

  // Make an element with a class and some text.
  function make(tag, className, words) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (words !== undefined) element.textContent = words;
    return element;
  }

  // True when this panel's data differs from what it last drew. Remembers the new data.
  function changed(panel, data) {
    const snapshot = JSON.stringify(data);
    if (drawnBefore[panel] === snapshot) return false;
    drawnBefore[panel] = snapshot;
    return true;
  }

  // ---- top bar: mode, speed, countdown (panel 9), notices ----

  function renderTopBar(state) {
    el("banner").textContent = state.banner;
    el("mode").value = state.mode;
    el("clock-bar").textContent = state.clock.bar_label;
    el("clock-countdown").textContent = state.clock.countdown;
    el("clock-progress").style.width = state.clock.fraction * 100 + "%";

    const notice = el("notice");
    notice.textContent = state.notice;
    notice.hidden = state.notice === "";

    // The badge that says the desk is placing paper trades by itself.
    const badge = el("auto-badge");
    badge.textContent = state.auto.badge;
    badge.hidden = !state.auto.on;

    const speed = el("speed");
    if (document.activeElement !== speed) speed.value = String(state.clock.seconds_per_bar);
  }

  // ---- panels 1 and 2: price charts and ladders ----

  function renderMarkets(state) {
    SYMBOLS.forEach(function (symbol) {
      const chart = state.charts[symbol];
      Charts.candles(el(symbol + "-chart"), chart.candles, chart.decimals);
      el(symbol + "-last").textContent = num(chart.last, chart.decimals);
      const sign = chart.change > 0 ? "+" : "";
      showSigned(el(symbol + "-change"), chart.change, sign + num(chart.change, chart.decimals));
      renderLadder(el(symbol + "-ladder"), state.ladders[symbol]);
    });
  }

  // One ladder: asks on top (furthest first), bids below, sizes drawn as quiet bars.
  // The first and last rows add up each side of the book as it is right now, inside the
  // forming bar. These are NOT the numbers Depth Q used: Q is worked out once, from the
  // book at the close of the latest finished bar, and those two numbers are printed in
  // the Depth Q strip's heading and in the math band.
  function renderLadder(box, ladder) {
    box.textContent = "";
    if (ladder === null) {
      box.appendChild(make("div", "empty-note", "no depth data"));
      return;
    }
    const biggest = Math.max.apply(null, ladder.bids.concat(ladder.asks).map((level) => level[1]));
    box.appendChild(ladderTotal("asks now", ladder.ask_total));
    ladder.asks.slice().reverse().forEach((level) => box.appendChild(ladderRow(level, biggest, ladder.decimals)));
    box.appendChild(make("div", "ladder-middle"));
    ladder.bids.forEach((level) => box.appendChild(ladderRow(level, biggest, ladder.decimals)));
    box.appendChild(ladderTotal("bids now", ladder.bid_total));
  }

  // The total size waiting on one side of the book.
  function ladderTotal(words, total) {
    const row = make("div", "ladder-row ladder-total");
    row.appendChild(make("span", "ladder-side", words));
    row.appendChild(make("span", "", num(total, 0)));
    return row;
  }

  function ladderRow(level, biggest, decimals) {
    const row = make("div", "ladder-row");
    const bar = make("i", "ladder-bar");
    bar.style.width = Math.round((level[1] / biggest) * 60) + "%";
    row.appendChild(bar);
    row.appendChild(make("span", "ladder-price", num(level[0], decimals)));
    row.appendChild(make("span", "ladder-size", num(level[1], 0)));
    return row;
  }

  // ---- panel 3: the three strips ----

  function renderStrips(state) {
    const strips = state.strips;
    const last = strips.gap.length - 1;
    Charts.gapStrip(el("gap-strip"), strips, state.forming);
    el("gap-readout").textContent =
      "bar " + strips.labels[last] + ": " + num(strips.gap[last], 2) + " bp" +
      "   forming " + state.forming.label + ": " + num(state.forming.gap, 2) + " bp";

    if (!state.depth_available) {
      Charts.message(el("q-strip"), strips.no_depth_text);
      Charts.message(el("error-strip"), strips.no_depth_text);
      el("q-readout").textContent = "";
      el("error-readout").textContent = "";
      return;
    }
    Charts.lineStrip(el("q-strip"), {
      series: [{ values: strips.q, color: Charts.COLORS.text }],
      slots: strips.slots, decimals: 3, zero: true,
    });
    Charts.lineStrip(el("error-strip"), {
      series: [
        { values: strips.error_without, color: Charts.COLORS.faint },
        { values: strips.error_with, color: Charts.COLORS.text },
      ],
      slots: strips.slots, decimals: 1, zero: true,
    });
    // The bid and ask depth that went into the latest Q, at that bar's close.
    el("q-readout").textContent = state.q_inputs.text;
    el("error-readout").textContent =
      num(strips.error_with[last], 2) + " with, " + num(strips.error_without[last], 2) + " without";
  }

  // ---- panels 4 and 5: scatter and histogram (they only change when a bar closes) ----

  function renderScatter(state) {
    if (!changed("scatter", state.scatter)) return;
    Charts.scatter(el("scatter"), state.scatter);
    el("scatter-readout").textContent =
      state.params.window + " bars, b1 " + num(state.fit.b1, 3) + ", b2 " + num(state.fit.b2, 3);
  }

  function renderHistogram(state) {
    if (!changed("histogram", state.histogram)) return;
    Charts.histogram(el("histogram"), state.histogram);
    el("histogram-readout").textContent =
      state.histogram.percentile + "th percentile: " + num(state.histogram.threshold, 2) + " bp";
  }

  // ---- panel 6: the checklist ----

  function renderChecks(state) {
    if (!changed("checks", [state.checks, state.signal])) return;
    const signal = el("signal-text");
    signal.textContent = state.signal.text;
    signal.classList.toggle("fired", state.signal.fired);
    el("signal-basis").textContent = "decided on " + state.signal.basis;

    const words = { pass: "Pass", fail: "Fail", no_data: "No data" };
    el("depth-note").textContent = state.depth_note;
    const box = el("checks");
    box.textContent = "";
    state.checks.forEach(function (check, index) {
      const row = make("div", "check");
      row.appendChild(make("span", "check-status " + check.status, words[check.status]));
      const title = make("span", "check-name", index + 1 + ". " + check.name + "  ");
      title.appendChild(make("span", "check-rule", check.rule));
      row.appendChild(title);
      row.appendChild(make("span", "check-numbers", check.numbers));
      box.appendChild(row);
    });
  }

  // ---- panel 7: the hedge calculator ----

  function renderHedge(state) {
    if (!changed("hedge", state.hedge)) return;
    el("hedge-formula").textContent = "ES per NQ = " + state.hedge.formula;
    el("hedge-numbers").textContent = state.hedge.numbers;
    el("hedge-result").textContent = state.hedge.result;
    el("hedge-micro").textContent = state.hedge.micro_line;
  }

  // ---- panel 8: the order ticket and P&L ----

  function chosenSize() {
    return document.querySelector('input[name="size"]:checked').value;
  }

  // The auto-trade switch and the size choice show what the server holds. The
  // program trades by itself, so the server is the one that knows: it may have
  // been started with auto on, or have switched auto off because the account emptied.
  function renderAuto(state) {
    const auto = state.auto;
    if (!sendingAuto) {
      el("auto").checked = auto.on;
      document.querySelectorAll('input[name="size"]').forEach(function (radio) {
        radio.checked = radio.value === auto.size;
      });
    }
    el("auto-label").title = auto.rule;
    const status = el("auto-status");
    status.textContent = auto.status;
    status.classList.toggle("on", auto.on);
  }

  function renderTicket(state) {
    renderAuto(state);
    const offer = state.ticket[chosenSize()];
    const open = state.pnl.status === "open";
    const empty = state.account.empty; // an empty account takes no new orders
    const buy = el("buy");
    const sell = el("sell");
    buy.textContent = offer.buy_label;
    sell.textContent = offer.sell_label;
    buy.disabled = open || empty;
    sell.disabled = open || empty;
    el("auto").disabled = empty;
    el("flatten").disabled = !open;
    buy.classList.toggle("suggested", state.signal.side === "buy");
    sell.classList.toggle("suggested", state.signal.side === "sell");
    el("ticket-cost").textContent = offer.cost_text;
    el("ticket-note").textContent = offer.note;

    const message = el("ticket-message");
    if (!message.classList.contains("problem")) message.textContent = state.message;
    renderPnl(state);
  }

  function renderPnl(state) {
    const pnl = state.pnl;
    el("pnl-text").textContent = pnl.text;
    const body = el("pnl-legs");
    body.textContent = "";
    pnl.legs.forEach(function (leg) {
      const row = make("tr");
      row.appendChild(make("td", "", leg.symbol));
      row.appendChild(make("td", "", (leg.contracts > 0 ? "+" : "") + num(leg.contracts, 0)));
      row.appendChild(make("td", "", num(leg.entry, 2)));
      row.appendChild(make("td", "", num(leg.last, 2)));
      const cell = make("td");
      showSigned(cell, leg.pnl, dollars(leg.pnl));
      row.appendChild(cell);
      body.appendChild(row);
    });
    showSigned(el("pnl-gross"), pnl.gross, dollars(pnl.gross));
    el("pnl-cost").textContent = pnl.cost === null ? "" : MINUS + "$" + num(pnl.cost, 2);
    showSigned(el("pnl-net"), pnl.net, dollars(pnl.net));
    showSigned(el("pnl-net-double"), pnl.net_double_cost, dollars(pnl.net_double_cost));
  }

  // ---- the paper account: what it started with, what it holds, how much it has made ----

  function renderAccount(state) {
    const account = state.account;
    showSigned(el("account-generated"), account.generated, account.generated_text);
    el("account-balance").textContent = account.balance_text;
    el("account-start").textContent = account.start_text;
    showSigned(el("account-open"), account.open_pnl || 0, account.open_text);
    showSigned(el("account-drawdown"), -account.max_drawdown, account.drawdown_text);
    el("account-trades").textContent = account.trades_text;
    el("account-note").textContent = account.note;

    const status = el("account-status");
    status.textContent = account.status;
    status.classList.toggle("problem", account.empty);
    status.classList.toggle("on", state.auto.on);

    const series = { history: account.history, start: account.start };
    if (changed("account-chart", series)) Charts.balance(el("account-chart"), series);
  }

  // The list of finished paper trades under the ticket, newest first.
  function renderTrades(state) {
    if (!changed("trades", state.trades)) return;
    const body = el("trades");
    body.textContent = "";
    if (state.trades.length === 0) {
      const row = make("tr");
      row.appendChild(make("td", "", "none yet"));
      body.appendChild(row);
    }
    state.trades.forEach(function (trade) {
      const row = make("tr");
      row.appendChild(make("td", "", trade.pair));
      row.appendChild(make("td", "by " + trade.source, trade.source));
      row.appendChild(make("td", "", trade.entry));
      row.appendChild(make("td", "", trade.exit));
      const gross = make("td");
      showSigned(gross, trade.gross, dollars(trade.gross));
      row.appendChild(gross);
      const net = make("td");
      showSigned(net, trade.net, dollars(trade.net));
      row.appendChild(net);
      body.appendChild(row);
    });
  }

  // ---- panel 10: show the math ----

  function renderMath(state) {
    if (!changed("math", state.math)) return;
    el("math-bar").textContent = "for bar " + state.signal.bar_label + ", the latest one to close";
    const box = el("math");
    box.textContent = "";
    state.math.forEach(function (block) {
      const part = make("div", "math-block");
      const head = make("div");
      head.appendChild(make("span", "math-title", block.title + "  "));
      head.appendChild(make("span", "math-formula", block.formula));
      part.appendChild(head);
      block.lines.forEach((words) => part.appendChild(make("div", "math-line", words)));
      box.appendChild(part);
    });
  }

  // ---- drawing everything, and talking to the server ----

  function render(state) {
    renderTopBar(state);
    renderMarkets(state);
    renderStrips(state);
    renderScatter(state);
    renderHistogram(state);
    renderChecks(state);
    renderHedge(state);
    renderTicket(state);
    renderAccount(state);
    renderTrades(state);
    renderMath(state);
  }

  // Ask the server for the latest state and draw it. Shows a note if the server is not there.
  async function poll() {
    try {
      const response = await fetch("/api/state", { cache: "no-store" });
      latest = await response.json();
      el("connection").hidden = true;
      render(latest);
    } catch (problem) {
      el("connection").hidden = false;
    }
  }

  // Send JSON to the local server and return its answer.
  async function post(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return { ok: response.ok, body: await response.json() };
  }

  // Send a paper order from the ticket, then show what the server said.
  async function sendOrder(side) {
    const answer = await post("/api/order", {
      side: side,
      size: chosenSize(),
      auto_exit: el("auto-exit").checked,
    });
    showAnswer(answer);
    poll();
  }

  // Show what the server said about a request on the ticket's status line.
  // A refusal stays up for a few seconds, then the normal status line returns.
  function showAnswer(answer) {
    const message = el("ticket-message");
    message.classList.toggle("problem", !answer.ok);
    message.textContent = answer.ok ? answer.body.message || "" : String(answer.body.detail);
    setTimeout(() => message.classList.remove("problem"), 4000);
  }

  // Tell the server whether auto-trading is on and which size is chosen, then redraw.
  async function sendAuto() {
    sendingAuto = true;
    const answer = await post("/api/auto", { on: el("auto").checked, size: chosenSize() });
    sendingAuto = false;
    if (!answer.ok) showAnswer(answer);
    poll();
  }

  // Put the paper account back to its starting money. The server refuses while a position is open.
  async function resetAccount() {
    showAnswer(await post("/api/account/reset", {}));
    poll();
  }

  function start() {
    el("buy").addEventListener("click", () => sendOrder("buy"));
    el("sell").addEventListener("click", () => sendOrder("sell"));
    el("flatten").addEventListener("click", () => sendOrder("flatten"));
    el("speed").addEventListener("change", function () {
      post("/api/speed", { seconds_per_bar: Number(el("speed").value) }).then(poll);
    });
    el("auto").addEventListener("change", sendAuto);
    el("reset-account").addEventListener("click", resetAccount);
    document.querySelectorAll('input[name="size"]').forEach(function (radio) {
      radio.addEventListener("change", sendAuto);
    });
    // A resized window needs every canvas drawn again at its new size.
    window.addEventListener("resize", function () {
      Object.keys(drawnBefore).forEach((panel) => delete drawnBefore[panel]);
      if (latest) render(latest);
    });
    poll();
    setInterval(poll, POLL_EVERY_MS);
  }

  start();
})();
