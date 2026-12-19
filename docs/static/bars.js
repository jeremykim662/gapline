// Draws the How Far tab's price chart: flat bars in black and white.
//
// How to read it: up is price, left to right is time, and a bar's width is the width the model gave
// that hour BEFORE it happened (1 = a normal hour). Hollow bars went up, solid bars went down.
// The dashed box is the range the model expects for the next hour. A triangle marks a trade.

const Bars = (function () {
  "use strict";

  const GAP = 0.3, DAY_GAP = 0.7; // space between bars and between days, in normal bar widths
  const THINNEST = 0.35, WIDEST = 4; // so one extreme hour can't fill the whole chart
  const EDGE = { left: 16, right: 92, top: 20, bottom: 64 }; // pixels kept free for words

  const widthOf = (w) => Math.min(WIDEST, Math.max(THINNEST, w || 1));

  // Give every bar its place from left to right. One unit is the width of a normal hour.
  function layOut(bars, forecast) {
    let x = 0;
    const placed = bars.map(function (bar, i) {
      const newDay = !i || bar.session !== bars[i - 1].session;
      if (i && newDay) x += DAY_GAP;
      const at = { bar: bar, left: x, size: widthOf(bar.w), newDay: newDay };
      x += at.size + GAP;
      return at;
    });
    const box = forecast && { left: x + GAP, size: widthOf(forecast.w) };
    return { placed: placed, box: box, length: box ? box.left + box.size : x - GAP };
  }

  // Round prices for the lines across the chart, four to seven of them.
  function niceSteps(low, high) {
    const rough = (high - low) / 5 || 1, power = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].map((n) => n * power).find((s) => s >= rough);
    const out = [];
    for (let price = Math.ceil(low / step) * step; price <= high; price += step) out.push(price);
    return out;
  }

  function create(canvas, tooltip) {
    let data = null, hits = []; // hits: where each bar is on screen, for the pointer
    const api = {
      describe: () => "", // the page says how to put a bar into words
      show: function (next) { data = next; tooltip.hidden = true; draw(); },
    };

    function draw() {
      const width = canvas.clientWidth, height = canvas.clientHeight;
      if (!data || !width) return;
      const sharp = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * sharp);
      canvas.height = Math.round(height * sharp);
      const pen = canvas.getContext("2d"), style = getComputedStyle(canvas);
      const colour = (name) => style.getPropertyValue(name).trim();
      const [ink, text, dim, rule, mono] = ["--ink", "--text", "--dim", "--rule", "--mono"].map(colour);
      pen.scale(sharp, sharp);

      const { bars, forecast } = data;
      const prices = bars.flatMap((bar) => [bar.high, bar.low]);
      if (forecast) prices.push(forecast.up.level, forecast.down.level);
      const top = Math.max(...prices), bottom = Math.min(...prices);
      const scene = layOut(bars, forecast);
      const unit = (width - EDGE.left - EDGE.right) / scene.length;
      const x = (place) => EDGE.left + place * unit;
      const y = (price) => EDGE.top + ((top - price) / (top - bottom || 1)) * (height - EDGE.top - EDGE.bottom);
      const floor = height - 40; // the row of trade marks

      const line = function (x1, y1, x2, y2, shade, thick) {
        pen.strokeStyle = shade;
        pen.lineWidth = thick;
        pen.beginPath();
        pen.moveTo(x1, y1);
        pen.lineTo(x2, y2);
        pen.stroke();
      };
      const mark = function (side, centre) {
        const way = side === "buy" ? -1 : 1;
        pen.fillStyle = text;
        pen.beginPath();
        pen.moveTo(centre, floor + 5 * way);
        pen.lineTo(centre - 5, floor - 4 * way);
        pen.lineTo(centre + 5, floor - 4 * way);
        pen.fill();
      };

      // The forecast's two ends are written in the price column. They win over a round price in the same spot.
      const words = [];
      if (forecast) {
        const high = y(forecast.up.level), low = y(forecast.down.level), centre = (high + low) / 2;
        const upper = Math.min(high, centre - 24), lower = Math.max(low - 16, centre + 8);
        data.words.up.forEach((part, i) => words.push([part, upper + i * 16]));
        data.words.down.forEach((part, i) => words.push([part, lower + i * 16]));
      }

      pen.font = "12px " + mono;
      pen.textBaseline = "middle";
      pen.textAlign = "left";
      niceSteps(bottom, top).forEach(function (price) {
        line(EDGE.left, y(price), width - EDGE.right, y(price), rule, 1);
        if (words.some(([, at]) => Math.abs(at - y(price)) < 16)) return;
        pen.fillStyle = dim;
        pen.fillText(price.toLocaleString("en-US"), width - EDGE.right + 12, y(price));
      });

      let taken = -Infinity;
      hits = scene.placed.map(function (at) {
        const bar = at.bar, left = x(at.left), size = at.size * unit, middle = left + size / 2;
        const shade = bar.w === null ? dim : text, rising = bar.close >= bar.open;
        line(middle, y(bar.high), middle, y(bar.low), shade, 1);
        const bodyTop = y(Math.max(bar.open, bar.close)), tall = Math.max(2, Math.abs(y(bar.open) - y(bar.close)));
        pen.fillStyle = rising ? ink : shade;
        pen.fillRect(left, bodyTop, size, tall);
        pen.lineWidth = 1.5;
        pen.strokeRect(left + 0.75, bodyTop + 0.75, Math.max(0.5, size - 1.5), Math.max(0.5, tall - 1.5));
        if (bar.side) mark(bar.side, middle);
        if (at.newDay && left - taken > 64) { // no room: leave this day out
          pen.fillStyle = dim;
          pen.fillText(dayName(bar.session), left, height - 14);
          taken = left;
        }
        return { bar: bar, left: left, right: left + size, top: y(bar.high), bottom: y(bar.low) };
      });

      if (!scene.box) return;
      const left = x(scene.box.left), size = scene.box.size * unit, middle = left + size / 2;
      const high = y(forecast.up.level), low = y(forecast.down.level);
      pen.strokeStyle = text;
      pen.lineWidth = 1.5;
      pen.setLineDash([4, 4]);
      pen.strokeRect(left, high, size, low - high);
      pen.setLineDash([]);
      line(left, y(forecast.price), left + size, y(forecast.price), text, 1.5);
      if (data.side) mark(data.side, middle);
      pen.fillStyle = text;
      pen.font = "600 12px " + mono;
      pen.textAlign = "left";
      words.forEach(([part, at]) => pen.fillText(part, width - EDGE.right + 12, at));
    }

    const dayName = (session) => new Date(session + "T12:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" });

    canvas.addEventListener("pointermove", function (event) {
      const at = hits.find((hit) => event.offsetX >= hit.left - 2 && event.offsetX <= hit.right + 2);
      tooltip.hidden = !at;
      if (!at) return;
      tooltip.textContent = api.describe(at.bar);
      const room = canvas.clientWidth - tooltip.offsetWidth - 8;
      tooltip.style.left = Math.max(8, Math.min(event.offsetX + 16, room)) + "px";
      tooltip.style.top = Math.max(8, event.offsetY - tooltip.offsetHeight - 12) + "px";
    });
    canvas.addEventListener("pointerleave", () => (tooltip.hidden = true));
    new ResizeObserver(draw).observe(canvas);
    return api;
  }

  return { create, layOut, widthOf };
})();
