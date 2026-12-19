// Gapline's drawing helpers. Each function draws one kind of chart on a <canvas>.
//
// Nothing here calculates a trading number. The server sends finished numbers and
// these functions only turn them into pixels: scales, lines, bars and labels.
// No library is used, so the page works with no internet connection.

const Charts = (function () {
  "use strict";

  // Colours and the number font come from style.css, so there is one place to change them.
  const css = getComputedStyle(document.documentElement);
  function cssValue(name) {
    return css.getPropertyValue(name).trim();
  }
  const COLORS = {
    panel: cssValue("--panel"),
    raised: cssValue("--raised"),
    rule: cssValue("--rule"),
    text: cssValue("--text"),
    dim: cssValue("--dim"),
    faint: cssValue("--faint"),
    accent: cssValue("--accent"),
    up: cssValue("--up"),
    down: cssValue("--down"),
  };
  const FONT = "10px " + cssValue("--mono");
  const AXIS_WIDTH = 58; // room on the right of time charts for the number labels
  const MINUS = "−";

  // ---- small helpers ----

  // Make the canvas as sharp as the screen allows, wipe it, and return a pen plus its size.
  function prepare(canvas) {
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== width * ratio || canvas.height !== height * ratio) {
      canvas.width = width * ratio;
      canvas.height = height * ratio;
    }
    const pen = canvas.getContext("2d");
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
    pen.clearRect(0, 0, width, height);
    pen.font = FONT;
    pen.textBaseline = "middle";
    pen.lineWidth = 1;
    return { pen: pen, width: width, height: height };
  }

  // Returns a function that turns a data value into a pixel position.
  function scale(dataLow, dataHigh, pixelLow, pixelHigh) {
    const span = dataHigh - dataLow || 1;
    return function (value) {
      return pixelLow + ((value - dataLow) / span) * (pixelHigh - pixelLow);
    };
  }

  // A number as text with thousands commas and a real minus sign.
  function text(value, decimals) {
    const body = Math.abs(value).toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    return value < 0 && Number(body.replace(/,/g, "")) !== 0 ? MINUS + body : body;
  }

  // Lines land on whole pixels plus a half so a 1px line stays 1px wide.
  function crisp(position) {
    return Math.round(position) + 0.5;
  }

  function line(pen, x1, y1, x2, y2, color, dash) {
    pen.beginPath();
    pen.setLineDash(dash || []);
    pen.strokeStyle = color;
    pen.moveTo(x1, y1);
    pen.lineTo(x2, y2);
    pen.stroke();
    pen.setLineDash([]);
  }

  function label(pen, words, x, y, color, align) {
    pen.fillStyle = color;
    pen.textAlign = align || "left";
    pen.fillText(words, x, y);
  }

  // The smallest and largest of a list, skipping empty entries.
  function range(values) {
    let low = Infinity;
    let high = -Infinity;
    values.forEach(function (value) {
      if (value === null || value === undefined) return;
      if (value < low) low = value;
      if (value > high) high = value;
    });
    return { low: low, high: high };
  }

  // A short message in the middle of an empty chart, such as "no depth data".
  function message(canvas, words) {
    const { pen, width, height } = prepare(canvas);
    pen.font = "11px " + cssValue("--sans");
    label(pen, words, width / 2, height / 2, COLORS.dim, "center");
  }

  // ---- panel 1: candlesticks ----

  // bars: [{label, open, high, low, close, marker}], oldest first. The last one is still forming.
  // marker is "buy" or "sell" on a bar where a signal fired.
  function candles(canvas, bars, decimals) {
    const { pen, width, height } = prepare(canvas);
    const top = 14;
    const bottom = height - 26;
    const plotWidth = width - AXIS_WIDTH;
    const prices = range(bars.map((bar) => bar.low).concat(bars.map((bar) => bar.high)));
    const y = scale(prices.low, prices.high, bottom, top);
    const slot = plotWidth / bars.length;
    const bodyWidth = Math.max(1, Math.floor(slot * 0.6));

    const lastRow = crisp(y(bars[bars.length - 1].close));
    priceGrid(pen, prices, y, plotWidth, width, decimals, lastRow);
    bars.forEach(function (bar, index) {
      const centre = crisp(index * slot + slot / 2);
      drawCandle(pen, bar, centre, bodyWidth, y);
      if (bar.marker) drawMarker(pen, bar, centre, y);
      if (index % 12 === 0) label(pen, bar.label, centre, height - 7, COLORS.dim, "center");
    });
    lastPriceTag(pen, bars[bars.length - 1].close, y, plotWidth, width, decimals);
  }

  // Four faint horizontal lines with their prices on the right.
  // A price label that would sit on top of the latest-price box is left out.
  function priceGrid(pen, prices, y, plotWidth, width, decimals, lastRow) {
    for (let step = 0; step <= 3; step += 1) {
      const price = prices.low + ((prices.high - prices.low) * step) / 3;
      const row = crisp(y(price));
      line(pen, 0, row, plotWidth, row, COLORS.rule);
      if (Math.abs(row - lastRow) > 13) label(pen, text(price, decimals), width - 4, row, COLORS.dim, "right");
    }
  }

  // An up bar is a hollow green box, a down bar a solid red one, so they differ by more than colour.
  function drawCandle(pen, bar, centre, bodyWidth, y) {
    const rising = bar.close >= bar.open;
    const color = rising ? COLORS.up : COLORS.down;
    const bodyTop = Math.round(y(Math.max(bar.open, bar.close)));
    const bodyHeight = Math.max(1, Math.round(y(Math.min(bar.open, bar.close))) - bodyTop);
    const left = Math.round(centre - bodyWidth / 2);

    line(pen, centre, y(bar.high), centre, y(bar.low), color);
    pen.fillStyle = rising ? COLORS.panel : color;
    pen.fillRect(left, bodyTop, bodyWidth, bodyHeight);
    if (rising) {
      pen.strokeStyle = color;
      pen.strokeRect(left + 0.5, bodyTop + 0.5, Math.max(1, bodyWidth - 1), Math.max(1, bodyHeight - 1));
    }
  }

  // A small triangle in the accent colour: under the bar pointing up for buy, over it pointing down for sell.
  function drawMarker(pen, bar, centre, y) {
    const buy = bar.marker === "buy";
    const tip = buy ? y(bar.low) + 4 : y(bar.high) - 4;
    const base = buy ? tip + 6 : tip - 6;
    pen.fillStyle = COLORS.accent;
    pen.beginPath();
    pen.moveTo(centre, tip);
    pen.lineTo(centre - 4, base);
    pen.lineTo(centre + 4, base);
    pen.closePath();
    pen.fill();
  }

  // A dashed line at the latest price with the price in a box on the axis.
  function lastPriceTag(pen, price, y, plotWidth, width, decimals) {
    const row = crisp(y(price));
    line(pen, 0, row, plotWidth, row, COLORS.faint, [2, 3]);
    pen.fillStyle = COLORS.raised;
    pen.fillRect(plotWidth + 1, row - 7, width - plotWidth - 1, 14);
    label(pen, text(price, decimals), width - 4, row, COLORS.text, "right");
  }

  // ---- panel 3: the strips ----

  // Where bar number `index` of `count` sits when `slots` bars fit and the newest is at the right.
  // One extra slot is kept at the far right for the bar that is still forming.
  function slotCentre(index, count, slots, plotWidth) {
    const slot = plotWidth / (slots + 1);
    const firstSlot = slots - count;
    return (firstSlot + index) * slot + slot / 2;
  }

  // The gap of each bar as a column up or down from zero, with the threshold as two accent lines.
  // Columns are accent where a signal fired, bright where the gap was big enough, dim otherwise.
  function gapStrip(canvas, strips, forming) {
    const { pen, width, height } = prepare(canvas);
    const plotWidth = width - AXIS_WIDTH;
    const sizes = strips.gap.map(Math.abs).concat(strips.threshold, [Math.abs(forming.gap)]);
    const reach = range(sizes).high * 1.15;
    const y = scale(-reach, reach, height - 4, 4);
    const zero = crisp(y(0));
    const count = strips.gap.length;
    const columnWidth = Math.max(1, Math.floor((plotWidth / (strips.slots + 1)) * 0.6));

    line(pen, 0, zero, plotWidth, zero, COLORS.rule);
    thresholdLines(pen, strips, y, plotWidth);
    strips.gap.forEach(function (gap, index) {
      const centre = slotCentre(index, count, strips.slots, plotWidth);
      const big = Math.abs(gap) >= strips.threshold[index];
      pen.fillStyle = strips.signal[index] ? COLORS.accent : big ? COLORS.text : COLORS.faint;
      column(pen, centre, columnWidth, zero, y(gap), true);
    });

    // The forming bar's gap so far: an outline, because it is not final yet.
    const formingCentre = slotCentre(count, count, strips.slots, plotWidth);
    pen.strokeStyle = COLORS.dim;
    column(pen, formingCentre, columnWidth, zero, y(forming.gap), false);

    const latest = strips.threshold[count - 1];
    label(pen, "+" + text(latest, 2), width - 4, y(latest), COLORS.accent, "right");
    label(pen, MINUS + text(latest, 2), width - 4, y(-latest), COLORS.accent, "right");
    label(pen, "0 bp", width - 4, zero, COLORS.dim, "right");
  }

  // The threshold above and below zero, following its value bar by bar.
  function thresholdLines(pen, strips, y, plotWidth) {
    const count = strips.threshold.length;
    [1, -1].forEach(function (sign) {
      pen.beginPath();
      pen.strokeStyle = COLORS.accent;
      strips.threshold.forEach(function (threshold, index) {
        const x = slotCentre(index, count, strips.slots, plotWidth);
        const row = crisp(y(sign * threshold));
        if (index === 0) pen.moveTo(x, row);
        else pen.lineTo(x, row);
      });
      pen.lineTo(plotWidth, crisp(y(sign * strips.threshold[count - 1])));
      pen.stroke();
    });
  }

  // One column from the zero line to a value: filled, or just an outline.
  function column(pen, centre, columnWidth, zero, valueRow, filled) {
    const left = Math.round(centre - columnWidth / 2);
    const topRow = Math.min(zero, valueRow);
    const tall = Math.max(1, Math.abs(valueRow - zero));
    if (filled) pen.fillRect(left, topRow, columnWidth, tall);
    else pen.strokeRect(left + 0.5, Math.round(topRow) + 0.5, Math.max(1, columnWidth - 1), tall);
  }

  // One or more lines over the same recent bars as the gap strip.
  // options: {series: [{values, color}], slots, decimals, zero}
  // zero: true draws a zero line and keeps zero in view.
  function lineStrip(canvas, options) {
    const { pen, width, height } = prepare(canvas);
    const plotWidth = width - AXIS_WIDTH;
    let everything = [];
    options.series.forEach((one) => (everything = everything.concat(one.values)));
    if (options.zero) everything.push(0);
    const span = range(everything);
    const y = scale(span.low, span.high, height - 8, 8);

    if (options.zero) {
      const zero = crisp(y(0));
      line(pen, 0, zero, plotWidth, zero, COLORS.rule);
      label(pen, "0", width - 4, zero, COLORS.dim, "right");
    }
    options.series.forEach(function (one) {
      const count = one.values.length;
      pen.beginPath();
      pen.strokeStyle = one.color;
      one.values.forEach(function (value, index) {
        const x = slotCentre(index, count, options.slots, plotWidth);
        if (index === 0) pen.moveTo(x, y(value));
        else pen.lineTo(x, y(value));
      });
      pen.stroke();
    });
    label(pen, text(span.high, options.decimals), width - 4, 8, COLORS.dim, "right");
    if (!options.zero || span.low < 0) {
      label(pen, text(span.low, options.decimals), width - 4, height - 8, COLORS.dim, "right");
    }
  }

  // ---- panel 4: scatter ----

  // data: {points: [[predicted, actual]...], line: [[x, y], [x, y]], latest: [x, y], expected: [x, y]}
  // Each dot is one past bar. The accent line is the fitted rule. The ring is where the latest
  // bar landed, the diamond is where the rule says it should be, and the dashes between are the gap.
  function scatter(canvas, data) {
    const { pen, width, height } = prepare(canvas);
    const left = 40;
    const right = width - 8;
    const top = 8;
    const bottom = height - 28;
    const xs = range(data.points.map((point) => point[0]).concat([data.latest[0]]));
    const ys = range(data.points.map((point) => point[1]).concat([data.latest[1], data.expected[1]]));
    const x = scale(xs.low, xs.high, left + 6, right - 6);
    const y = scale(ys.low, ys.high, bottom - 6, top + 6);

    line(pen, left, crisp(y(0)), right, crisp(y(0)), COLORS.rule);
    line(pen, crisp(x(0)), top, crisp(x(0)), bottom, COLORS.rule);
    pen.fillStyle = COLORS.faint;
    data.points.forEach((point) => pen.fillRect(Math.round(x(point[0])) - 1, Math.round(y(point[1])) - 1, 2, 2));
    line(pen, x(data.line[0][0]), y(data.line[0][1]), x(data.line[1][0]), y(data.line[1][1]), COLORS.accent);

    latestPair(pen, data, x, y, left, top);
    scatterAxes(pen, xs, ys, x, y, left, bottom, right, top);
  }

  // The latest bar: where it landed, where it should be, and the gap between them.
  function latestPair(pen, data, x, y, left, top) {
    const at = crisp(x(data.latest[0]));
    const landed = y(data.latest[1]);
    const expected = y(data.expected[1]);
    line(pen, at, landed, at, expected, COLORS.text, [2, 2]);
    drawDiamond(pen, at, expected);
    drawRing(pen, at, landed);

    // The key sits in the top-left corner, which the cloud of dots leaves empty.
    const iconX = left + 14;
    const textX = left + 26;
    drawRing(pen, iconX, top + 10);
    label(pen, "latest bar landed here", textX, top + 10, COLORS.text, "left");
    drawDiamond(pen, iconX, top + 26);
    label(pen, "should be here", textX, top + 26, COLORS.accent, "left");
    line(pen, iconX - 5, crisp(top + 42), iconX + 5, crisp(top + 42), COLORS.text, [2, 2]);
    label(pen, "gap " + text(data.gap, 2) + " bp", textX, top + 42, COLORS.dim, "left");
  }

  // A bright ring: where the latest bar actually landed.
  function drawRing(pen, x, y) {
    pen.fillStyle = COLORS.panel;
    pen.strokeStyle = COLORS.text;
    pen.beginPath();
    pen.arc(x, y, 4, 0, Math.PI * 2);
    pen.fill();
    pen.stroke();
  }

  // An accent diamond: where the fitted rule says the bar should have landed.
  function drawDiamond(pen, x, y) {
    pen.fillStyle = COLORS.panel;
    pen.strokeStyle = COLORS.accent;
    pen.beginPath();
    pen.moveTo(x, y - 5);
    pen.lineTo(x + 5, y);
    pen.lineTo(x, y + 5);
    pen.lineTo(x - 5, y);
    pen.closePath();
    pen.fill();
    pen.stroke();
  }

  // The lowest and highest value on each axis, the zero marks, and what each axis means.
  function scatterAxes(pen, xs, ys, x, y, left, bottom, right, top) {
    label(pen, text(xs.low, 0), left + 6, bottom + 8, COLORS.dim, "left");
    label(pen, text(xs.high, 0), right - 6, bottom + 8, COLORS.dim, "right");
    label(pen, "0", x(0), bottom + 8, COLORS.dim, "center");
    label(pen, text(ys.high, 0), left - 4, top + 6, COLORS.dim, "right");
    label(pen, text(ys.low, 0), left - 4, bottom - 6, COLORS.dim, "right");
    label(pen, "0", left - 4, y(0), COLORS.dim, "right");
    label(pen, "predicted NQ move, bp", (left + right) / 2, bottom + 20, COLORS.dim, "center");
    pen.save();
    pen.translate(9, (top + bottom) / 2);
    pen.rotate(-Math.PI / 2);
    label(pen, "actual NQ move, bp", 0, 0, COLORS.dim, "center");
    pen.restore();
  }

  // ---- panel 5: histogram ----

  // data: {edges, counts, threshold, gap}. One column per bin of past gaps, the threshold as
  // two accent lines, and the current gap as a bright line.
  function histogram(canvas, data) {
    const { pen, width, height } = prepare(canvas);
    const left = 8;
    const right = width - 8;
    const top = 34;
    const bottom = height - 28;
    const x = scale(data.edges[0], data.edges[data.edges.length - 1], left, right);
    const y = scale(0, range(data.counts).high, bottom, top);

    data.counts.forEach(function (count, index) {
      const start = Math.round(x(data.edges[index]));
      const end = Math.round(x(data.edges[index + 1]));
      const middle = (data.edges[index] + data.edges[index + 1]) / 2;
      pen.fillStyle = Math.abs(middle) >= data.threshold ? COLORS.dim : COLORS.faint;
      pen.fillRect(start, y(count), Math.max(1, end - start - 1), bottom - y(count));
    });
    line(pen, left, crisp(bottom), right, crisp(bottom), COLORS.rule);

    [1, -1].forEach(function (sign) {
      const at = crisp(x(sign * data.threshold));
      line(pen, at, top - 6, at, bottom, COLORS.accent);
      const words = (sign > 0 ? "+" : MINUS) + text(data.threshold, 2);
      label(pen, words, at, top - 12, COLORS.accent, "center");
    });

    const gapAt = crisp(x(data.gap));
    line(pen, gapAt, 14, gapAt, bottom, COLORS.text, [2, 2]);
    const align = gapAt < 60 ? "left" : gapAt > width - 60 ? "right" : "center";
    label(pen, "gap " + text(data.gap, 2), gapAt, 7, COLORS.text, align);

    label(pen, text(data.edges[0], 0), left, bottom + 8, COLORS.dim, "left");
    label(pen, "0", x(0), bottom + 8, COLORS.dim, "center");
    label(pen, text(data.edges[data.edges.length - 1], 0), right, bottom + 8, COLORS.dim, "right");
    label(pen, "gap size, bp", (left + right) / 2, bottom + 20, COLORS.dim, "center");
  }

  // ---- the paper account: balance after each closed trade ----

  // data: {history: [balance, ...], start: the starting balance}. history begins with the start.
  // The dashed line is the starting balance; the line is green when the account is above it, red below.
  function balance(canvas, data) {
    const { pen, width, height } = prepare(canvas);
    const axis = 42; // room on the right for the dollar labels
    const plotWidth = width - axis;
    const span = range(data.history.concat([data.start]));
    const pad = (span.high - span.low) * 0.1 || data.start * 0.01;
    const y = scale(span.low - pad, span.high + pad, height - 6, 6);
    const count = data.history.length;
    const x = scale(0, Math.max(1, count - 1), 2, plotWidth - 4);
    const last = data.history[count - 1];

    const startRow = crisp(y(data.start));
    line(pen, 0, startRow, plotWidth, startRow, COLORS.dim, [3, 3]);
    if (count < 2) {
      label(pen, "no closed trades yet", plotWidth / 2, startRow - 10, COLORS.dim, "center");
      label(pen, text(data.start, 0), width - 2, startRow, COLORS.dim, "right");
      return;
    }

    const color = last >= data.start ? COLORS.up : COLORS.down;
    pen.beginPath();
    pen.strokeStyle = color;
    data.history.forEach(function (value, index) {
      if (index === 0) pen.moveTo(x(index), y(value));
      else pen.lineTo(x(index), y(value));
    });
    pen.stroke();
    pen.fillStyle = color;
    pen.fillRect(x(count - 1) - 1.5, y(last) - 1.5, 3, 3);

    // The latest balance and the starting balance, kept from printing on top of each other.
    let lastRow = y(last);
    if (Math.abs(lastRow - startRow) < 10) lastRow = startRow + (last >= data.start ? -10 : 10);
    label(pen, text(data.start, 0), width - 2, startRow, COLORS.dim, "right");
    label(pen, text(last, 0), width - 2, lastRow, color, "right");
  }

  return {
    COLORS: COLORS,
    balance: balance,
    text: text,
    message: message,
    candles: candles,
    gapStrip: gapStrip,
    lineStrip: lineStrip,
    scatter: scatter,
    histogram: histogram,
  };
})();
