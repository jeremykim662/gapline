// Runs the website: loads Python into the browser, starts both paper accounts, and passes questions
// from the two terminal pages (which sit in frames) to the Python code and back.

(function () {
  "use strict";

  const el = (id) => document.getElementById(id);
  const TABS = ["gap", "how-far"];
  let gapline = null; // the Python object that holds both accounts

  function progress(words, percent) {
    el("step").textContent = words;
    el("bar").firstElementChild.style.width = percent + "%";
  }

  async function download(address) {
    const answer = await fetch(address);
    if (!answer.ok) throw new Error(address + " did not load");
    return answer;
  }

  async function start() {
    const files = Promise.all([
      download("gapline.zip?v=bb66147c").then((answer) => answer.arrayBuffer()),
      download("made_up_hours.json?v=bb66147c").then((answer) => answer.text()),
    ]);
    const python = await loadPyodide();
    progress("Loading the math libraries", 45);
    await python.loadPackage(["numpy", "pandas"]);
    progress("Starting the two markets", 85);
    await new Promise((done) => setTimeout(done, 50)); // lets the words above show before Python gets busy
    const [code, hours] = await files;
    python.unpackArchive(code, "zip", { extractDir: "/home/pyodide/gapline" });
    python.globals.set("hours", hours);
    python.globals.set("seed", Math.floor(Math.random() * 1e6)); // a different made-up market every visit
    gapline = await python.runPythonAsync(`
import json, sys
sys.path.insert(0, "/home/pyodide/gapline/src")
from quantdesk.terminal.in_browser import BrowserGapline
BrowserGapline(json.loads(hours), seed)
`);
    setInterval(() => gapline.tick(), 500);
    TABS.forEach(function (name) {
      el(name).src = name + ".html?v=bb66147c";
      el(name).hidden = false;
    });
    el("loading").hidden = true;
    showTab();
  }

  // The frames call this instead of asking a server.
  window.askGapline = (path, body) => JSON.parse(gapline.answer(path, body || "{}"));

  function showTab() {
    const chosen = location.hash === "#how-far" ? "how-far" : "gap";
    TABS.forEach((name) => el(name).classList.toggle("front", name === chosen));
  }
  window.addEventListener("hashchange", showTab);
  window.openTab = (name) => { location.hash = name; };

  start().catch(function (problem) {
    console.error(problem);
    progress("The demo didn't start. Reload to try again. It needs a recent browser and a connection to cdn.jsdelivr.net.", 100);
  });
})();
