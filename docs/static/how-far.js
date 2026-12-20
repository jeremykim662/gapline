// The How Far tab's page logic: ask the server for the state and put it on the page.
// The server (Python) works out every number. This file only shows them.

(function () {
  "use strict";

  const MINUS = "−";
  const el = (id) => document.getElementById(id);
  const chart = Bars.create(el("bars"), el("tooltip"));

  let latest = null, shownHour = null, drawnTrades = null, busy = 0;

  // ---- words for numbers ----

  const fixed = (value, places) => Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: places, maximumFractionDigits: places });
  const signed = (value, places) => (value < 0 ? MINUS : value > 0 ? "+" : "") + fixed(value, places);
  const plain = (value, places) => (value < 0 ? MINUS : "") + fixed(value, places);
  const money = (value) => (value < 0 ? MINUS : value > 0 ? "+" : "") + "$" + fixed(value, 2);
  const balance = (value) => (value < 0 ? MINUS : "") + "$" + fixed(value, 2);
  const percent = (share, places = 0) => (share * 100).toFixed(places) + "%";
  const price = (value) => fixed(value, 0);

  function dayWords(session) {
    return new Date(session + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  }
  function endOf(start, minutes) {
    const total = Number(start.slice(0, 2)) * 60 + Number(start.slice(3)) + minutes;
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }

  // ---- building bits of page ----

  function put(id, words, className) {
    el(id).textContent = words;
    if (className !== undefined) el(id).className = className;
  }
  function facts(id, rows) {
    el(id).replaceChildren(...rows.map(function ([name, value]) {
      const row = document.createElement("div"), term = document.createElement("dt"), detail = document.createElement("dd");
      term.textContent = name;
      detail.textContent = value;
      row.append(term, detail);
      return row;
    }));
  }
  // Each cell is words, or [words, class].
  function tableRow(cells) {
    const row = document.createElement("tr");
    cells.forEach(function (cell) {
      const box = document.createElement("td");
      [box.textContent, box.className] = Array.isArray(cell) ? cell : [cell, ""];
      row.append(box);
    });
    return row;
  }

  // ---- the parts of the page ----

  function showClock(clock) {
    el("progress").style.width = clock.fraction * 100 + "%";
    put("pause", clock.paused ? "Play" : "Pause");
    el("pause").setAttribute("aria-pressed", clock.paused);
    el("pause").disabled = clock.finished;
    put("played", clock.played.toLocaleString("en-US") + " of " + clock.total.toLocaleString("en-US") + " hours");
    if (document.activeElement !== el("speed")) el("speed").value = String(clock.seconds_per_hour);
  }

  function showForecast(forecast) {
    if (!forecast) {
      put("headline", "Every saved hour has been played");
      put("subline", "Press Start over to play them again.");
      return;
    }
    put("headline", "Next hour: " + price(forecast.down.level) + " to " + price(forecast.up.level));
    put("subline", dayWords(forecast.session) + ", " + forecast.next_hour + " to " + endOf(forecast.next_hour, forecast.minutes) +
      ". Now at " + fixed(forecast.price, 2) + ", expecting " + fixed(forecast.w, 2) + " times a normal hour.");

    facts("step-move", [
      ["An hour ago", fixed(forecast.price_before, 2)],
      ["Now", fixed(forecast.price, 2)],
      ["Move, r", signed(forecast.r * 100, 3) + "%"],
      ["Normal move, σ", fixed(forecast.sigma * 100, 3) + "%"],
      ["In normal moves, m", signed(forecast.m, 2)],
    ]);
    facts("step-width", [
      ["a, b, c", [forecast.a, forecast.b, forecast.c].map((n) => fixed(n, 2)).join("  ")],
      ["Recent hours, h", fixed(forecast.recent, 2)],
      ["Width, w", fixed(forecast.w, 2)],
      ["In points", "±" + fixed(forecast.range_points, 1)],
    ]);
    let divided = false;
    el("odds").replaceChildren(...forecast.levels.map(function (level) {
      const row = document.createElement("div"), name = document.createElement("span"), bar = document.createElement("span"), words = document.createElement("b");
      row.className = "odds-row";
      if (!divided && level.level < forecast.price) { row.className += " middle"; divided = true; }
      name.textContent = price(level.level);
      bar.className = "odds-bar";
      for (const share of [level.touch, level.finish]) {
        const fill = document.createElement("i");
        fill.style.width = percent(share, 1);
        bar.append(fill);
      }
      words.textContent = percent(level.touch);
      row.title = price(level.level) + ": touched " + percent(level.touch, 1) + ", finished past " + percent(level.finish, 1);
      row.append(name, bar, words);
      return row;
    }));
  }

  function showDecision(decision) {
    const titles = {
      finished: "No more days", waiting: "First decision at today's close", none: "No trade today",
      open: "Holding 1 straddle until the close", off: "Would have bought, but auto-trade was off",
      short: "Would have bought, but can't afford it",
    };
    const reasons = {
      waiting: "Once a day, it compares what two options cost with what it expects them to pay.",
      none: "At the last close, the options cost more than it expected them to pay.",
      open: "Two options, one up and one down. They pay if today ends far enough from " + fixed(decision.close || 0, 0) + ", either way.",
    };
    put("decision", titles[decision.state]);
    put("decision-why", reasons[decision.state] || "");
    if (!decision.session) {
      facts("decision-facts", []);
      return;
    }
    const rows = [["Expected to pay", balance(decision.expected)], ["Costs, fees included", balance(decision.cost)]];
    if (decision.state !== "none") rows.push(["Makes money below", fixed(decision.below, 0)], ["Or above", fixed(decision.above, 0)]);
    if (decision.pays_now !== undefined) rows.push(["Would pay right now", balance(decision.pays_now)]);
    facts("decision-facts", rows);
  }

  function showAccount(account) {
    put("made", money(account.made), "num");
    put("made-words", account.made < 0 ? "lost so far" : "made so far");
    put("balance-now", balance(account.balance));
    put("restart", "Start over with $" + fixed(account.start, 0));
    put("trade-count", account.trades + " of " + account.flags + " wanted");
    put("win-count", account.trades ? account.wins + " (" + percent(account.wins / account.trades) + ")" : "0");
    put("drawdown", balance(account.max_drawdown));
    if (!busy) put("account-problem", "");
    if (!busy) el("auto").checked = account.auto;
    drawBalance([account.start, ...account.history], account.start);
  }

  function drawBalance(points, start) {
    const canvas = el("balance"), sharp = Math.min(2, window.devicePixelRatio || 1);
    const [width, height] = [canvas.clientWidth, canvas.clientHeight];
    canvas.width = width * sharp;
    canvas.height = height * sharp;
    const pen = canvas.getContext("2d"), style = getComputedStyle(canvas);
    pen.scale(sharp, sharp);
    const low = Math.min(...points, start * 0.95), high = Math.max(...points, start * 1.05);
    const right = width - 48; // the rest is for the starting amount
    const y = (value) => 4 + (1 - (value - low) / (high - low)) * (height - 8);
    const x = (i) => (points.length === 1 ? 0 : (i / (points.length - 1)) * (right - 8)) + 2;
    pen.strokeStyle = style.getPropertyValue("--dim");
    pen.setLineDash([3, 4]);
    pen.beginPath();
    pen.moveTo(0, y(start));
    pen.lineTo(right, y(start));
    pen.stroke();
    pen.fillStyle = style.getPropertyValue("--dim");
    pen.font = "11px " + style.getPropertyValue("--mono");
    pen.textAlign = "right";
    pen.textBaseline = "middle";
    pen.fillText("$" + fixed(start, 0), width, Math.max(7, Math.min(height - 7, y(start))));
    pen.setLineDash([]);
    pen.strokeStyle = pen.fillStyle = style.getPropertyValue("--text");
    pen.lineWidth = 2;
    pen.lineJoin = "round";
    pen.beginPath();
    points.forEach((value, i) => (i ? pen.lineTo(x(i), y(value)) : pen.moveTo(x(0), y(value))));
    pen.stroke();
    pen.beginPath();
    pen.arc(x(points.length - 1), y(points[points.length - 1]), 3.5, 0, 7);
    pen.fill();
  }

  function showTrades(trades, count) {
    if (drawnTrades === count) return; // only redraw when a trade closed, so scrolling isn't interrupted
    drawnTrades = count;
    el("no-trades").hidden = trades.length > 0;
    el("trades-table").hidden = !trades.length;
    el("trades").replaceChildren(...trades.map((trade) => tableRow([
      trade.session, balance(trade.cost), balance(trade.paid_out), money(trade.net)])));
  }

  function showTest(test) {
    if (!test) {
      put("test-words", "Not tested yet.");
      return;
    }
    const each = (result) => money(result.mean);
    put("test-words", "Not with this model. The option market guessed the size of a day better than it did, so its picks did no better than buying every day.");
    facts("step-test", [
      ["Trades tested", test.full_price.rule.trades + " over " + test.days.toLocaleString("en-US") + " days"],
      ["Average trade", each(test.full_price.rule)],
      ["Buying every day", each(test.full_price.buy_every_day)],
      ["If 15% cheaper", each(test.low_price.rule)],
      ["Its likely range", money(test.low_price.rule.interval[0]) + " to " + money(test.low_price.rule.interval[1])],
    ]);
  }

  // ---- the bars, and the same numbers as a table ----

  function barWords(bar) {
    const lines = [dayWords(bar.session) + ", " + bar.clock_hour, "Open  " + fixed(bar.open, 2) + "   High " + fixed(bar.high, 2),
      "Close " + fixed(bar.close, 2) + "   Low  " + fixed(bar.low, 2), bar.w === null ? "No forecast for this hour" : "Expected width " + fixed(bar.w, 2)];
    if (bar.bought) lines.push("Bought a straddle at this close");
    return lines.join("\n");
  }

  function showBars(state) {
    const forecast = state.forecast, hour = state.clock.played + "/" + state.account.trades;
    if (hour === shownHour) return;
    shownHour = hour;
    const words = forecast && {
      up: [price(forecast.up.level), percent(forecast.up.touch) + " touch"],
      down: [price(forecast.down.level), percent(forecast.down.touch) + " touch"],
    };
    chart.show({ bars: state.bars, forecast: forecast, words: words });
    el("bar-rows").replaceChildren(...state.bars.slice().reverse().map((bar) => tableRow([
      dayWords(bar.session), bar.clock_hour, fixed(bar.open, 2), fixed(bar.high, 2), fixed(bar.low, 2), fixed(bar.close, 2),
      bar.w === null ? "none" : fixed(bar.w, 2), bar.bought ? "Bought a straddle" : ""])));
  }

  function chooseView(name) {
    document.querySelectorAll("[data-view]").forEach((button) => button.setAttribute("aria-pressed", button.dataset.view === name));
    el("bar-table").hidden = name !== "table";
    el("scene").hidden = name === "table";
  }

  // ---- talking to the server ----

  function show(state) {
    latest = state;
    showClock(state.clock);
    showForecast(state.forecast);
    showDecision(state.decision);
    showAccount(state.account);
    showTrades(state.trades, state.account.trades);
    showTest(state.test);
    showBars(state);
  }

  async function poll() {
    if (busy) return;
    try {
      const answer = await fetch("/api/how-far/state", { cache: "no-store" });
      const body = await answer.json();
      if (busy) return; // a button was pressed meanwhile; its own answer is newer
      el("connection").hidden = true;
      if (answer.status === 503) {
        el("missing").hidden = false;
        put("missing", body.detail);
        document.querySelectorAll("main > section, main > aside").forEach((part) => (part.hidden = true));
        return;
      }
      show(body);
    } catch (problem) {
      el("connection").hidden = false;
    }
  }

  async function send(what, body) {
    busy += 1;
    let refused = "";
    try {
      const answer = await fetch("/api/how-far/" + what, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}),
      });
      const reply = await answer.json();
      if (answer.ok) show(reply);
      else refused = String(reply.detail);
    } catch (problem) {
      el("connection").hidden = false;
    }
    busy -= 1;
    if (latest) showAccount(latest.account); // puts the switch back where the server has it
    if (refused) put("account-problem", refused);
  }

  document.querySelectorAll("[data-view]").forEach((button) => button.addEventListener("click", () => chooseView(button.dataset.view)));
  el("pause").addEventListener("click", () => latest && send("pause", { on: !latest.clock.paused }));
  el("speed").addEventListener("change", () => send("speed", { seconds_per_hour: Number(el("speed").value) }));
  el("auto").addEventListener("change", () => send("auto", { on: el("auto").checked }));
  el("restart").addEventListener("click", () => { shownHour = null; drawnTrades = null; send("restart"); });
  window.addEventListener("resize", () => latest && showAccount(latest.account));
  chart.describe = barWords;
  poll();
  setInterval(poll, 500);
})();
