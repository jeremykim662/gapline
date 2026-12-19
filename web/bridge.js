// Loaded first inside each terminal page on the website. On my computer the pages ask a local server for
// their numbers. Here there is no server, so this hands every /api/ question to the Python in the outer page.

(function () {
  "use strict";

  if (window.parent === window) location.replace("./"); // opened on its own: go to the real page

  window.fetch = async function (path, options) {
    const answer = window.parent.askGapline(path, options && options.body);
    return new Response(JSON.stringify(answer.body), { status: answer.status });
  };

  document.addEventListener("click", function (event) {
    const link = event.target.closest("[data-tab]");
    if (!link) return;
    event.preventDefault();
    window.parent.openTab(link.dataset.tab);
  });
})();
