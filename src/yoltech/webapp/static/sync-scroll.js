// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/sync-scroll.js — sync scroll by ratio between #pane-source and #pane-anon
let isScrolling = false;

function attachSyncScroll() {
  const a = document.getElementById("pane-source");
  const b = document.getElementById("pane-anon");
  if (!a || !b || a.dataset.syncBound) return;
  a.dataset.syncBound = "1";
  b.dataset.syncBound = "1";

  function sync(from, to) {
    if (isScrolling) return;
    isScrolling = true;
    const denom = (from.scrollHeight - from.clientHeight) || 1;
    const ratio = from.scrollTop / denom;
    to.scrollTop = ratio * (to.scrollHeight - to.clientHeight);
    requestAnimationFrame(() => { isScrolling = false; });
  }
  a.addEventListener("scroll", () => sync(a, b));
  b.addEventListener("scroll", () => sync(b, a));
}

document.body.addEventListener("htmx:afterSwap", attachSyncScroll);
document.addEventListener("DOMContentLoaded", attachSyncScroll);
