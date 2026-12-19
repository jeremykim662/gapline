// Both pages use this: it writes each strategy's paper result next to its name in the tabs,
// so you can see how both accounts are doing from either page.

(function () {
  "use strict";

  const money = (value) => (value < 0 ? "−" : value > 0 ? "+" : "") + "$" + Math.abs(value).toLocaleString("en-US", { maximumFractionDigits: 0 });

  async function refresh() {
    try {
      const answer = await fetch("/api/accounts", { cache: "no-store" });
      if (!answer.ok) return;
      const accounts = await answer.json();
      document.querySelectorAll("[data-account]").forEach(function (spot) {
        const account = accounts[spot.dataset.account];
        spot.textContent = account ? money(account.made) : "";
        spot.parentElement.title = account ? "Paper account: " + money(account.made) + " after " + account.trades + " closed trades, started with $" + account.start.toLocaleString("en-US") : "";
      });
    } catch (problem) {
      // The page itself already says when the server is not answering.
    }
  }

  refresh();
  setInterval(refresh, 2000);
})();
