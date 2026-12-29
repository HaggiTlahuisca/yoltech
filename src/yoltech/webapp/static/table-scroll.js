// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/table-scroll.js — Shift+wheel → scrollLeft, horizontal sync for paired tables.
// Plain vertical wheel is left alone so the pane scrolls vertically as normal.

let syncing = false;

function onWheel(el, e) {
  // Only hijack with Shift held (explicit "I want horizontal" gesture).
  // Trackpad horizontal swipes are handled natively via deltaX.
  if (!e.shiftKey) return;
  if (e.deltaY === 0) return;

  const atLeftEdge  = el.scrollLeft <= 0;
  const atRightEdge = el.scrollLeft + el.clientWidth >= el.scrollWidth - 1;
  if (e.deltaY < 0 && atLeftEdge)  return;
  if (e.deltaY > 0 && atRightEdge) return;

  el.scrollLeft += e.deltaY;
  e.preventDefault();
}

function syncPair(source) {
  if (syncing) return;
  const tid = source.dataset.tableId;
  if (!tid) return;
  const all = document.querySelectorAll(
    `.table-scroll[data-table-id="${CSS.escape(tid)}"]`
  );
  if (all.length < 2) return;
  syncing = true;
  all.forEach((el) => {
    if (el !== source) el.scrollLeft = source.scrollLeft;
  });
  requestAnimationFrame(() => { syncing = false; });
}

function attachTableScroll() {
  document.querySelectorAll(".table-scroll").forEach((el) => {
    if (el.dataset.tsBound) return;
    el.dataset.tsBound = "1";
    el.addEventListener("wheel", (e) => onWheel(el, e), { passive: false });
    el.addEventListener("scroll", () => syncPair(el), { passive: true });
  });
}

document.body.addEventListener("htmx:afterSwap", attachTableScroll);
document.addEventListener("DOMContentLoaded", attachTableScroll);
