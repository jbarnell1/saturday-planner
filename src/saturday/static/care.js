// Refresh just the invitation. Preserve edits, expanded sections and scroll position.
(function () {
  "use strict";
  let checked = Date.now();
  let updating = false;
  function reveal() {
    if (!/^#routine-\d+$/.test(location.hash)) return;
    const item = document.getElementById(location.hash.slice(1));
    if (!item) return;
    const group = item.closest("details");
    if (group) group.open = true;
    item.scrollIntoView({ block: "center" });
  }
  reveal();
  window.addEventListener("hashchange", reveal);

  async function refresh() {
    const card = document.querySelector("#idea[data-guided]");
    if (!card || document.hidden || updating || Date.now() - checked < 60000) return;
    if (card.querySelector("details[open]") || card.contains(document.activeElement)) return;
    updating = true;
    try {
      const result = await fetch(document.body.dataset.base + "/today", {
        cache: "no-store", redirect: "error", credentials: "same-origin"
      });
      if (!result.ok) throw new Error();
      const page = new DOMParser().parseFromString(await result.text(), "text/html");
      const next = page.querySelector("#idea[data-guided]");
      if (!next) throw new Error();
      if (!card.querySelector("details[open]") && !card.contains(document.activeElement)) {
        if (!card.isEqualNode(next)) card.replaceWith(next);
        checked = Date.now();
      }
    } catch {
      if (Date.now() - checked >= 5 * 60000) {
        card.querySelector("div").textContent = "Waiting for a fresh plan. Open Today when you’re back online.";
      }
    } finally {
      updating = false;
    }
  }
  window.setInterval(refresh, 60000);
  document.addEventListener("visibilitychange", refresh);
  window.addEventListener("pageshow", refresh);
})();
