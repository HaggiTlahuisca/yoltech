// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/split-resize.js — drag, keyboard, and collapse for #preview-split

const MIN_RATIO = 0.2;
const MAX_RATIO = 0.8;
const DEFAULT_RATIO = 0.5;
const KEY_STEP = 0.05;
// Drag past this fraction (≈15 %) on either edge collapses that side.
// A bit wider than MIN_RATIO so users see the pane "give up" before it locks.
const COLLAPSE_DRAG_THRESHOLD = 0.15;
// Splitter track width — must match `.split-resizable` middle column in layout.css.
const SPLITTER_WIDTH = 8;

const STATE_OPEN              = "open";
const STATE_COLLAPSED_SOURCE  = "collapsed-source";
const STATE_COLLAPSED_ANON    = "collapsed-anon";
const COLLAPSED_BY_SIDE = { source: STATE_COLLAPSED_SOURCE, anon: STATE_COLLAPSED_ANON };

function clamp(r) {
  return Math.max(MIN_RATIO, Math.min(MAX_RATIO, r));
}

function getRatio(root) {
  const raw = getComputedStyle(root).getPropertyValue("--split-ratio").trim();
  const n = parseFloat(raw);
  return isNaN(n) ? DEFAULT_RATIO : n;
}

function setRatio(root, splitter, value) {
  const r = clamp(value);
  root.style.setProperty("--split-ratio", r.toString());
  splitter.setAttribute("aria-valuenow", String(Math.round(r * 100)));
}

function setState(root, state) {
  root.dataset.state = state;
}

// Active drag context — kept at module scope so the document-level mousemove
// and mouseup listeners (registered once below) don't accumulate per htmx swap.
let dragCtx = null;

document.addEventListener("mousemove", (e) => {
  if (!dragCtx) return;
  const { root, splitter } = dragCtx;
  const rect = root.getBoundingClientRect();
  // Divide by "track width" (container minus splitter), mirroring the CSS
  // grid-template-columns formula so cursor position lines up with the handle.
  const trackWidth = rect.width - SPLITTER_WIDTH;
  if (trackWidth <= 0) return;
  const raw = (e.clientX - rect.left) / trackWidth;

  // Drag past the edge collapses that side; drag back into the middle opens.
  if (raw < COLLAPSE_DRAG_THRESHOLD) {
    if (root.dataset.state !== STATE_COLLAPSED_SOURCE) {
      setState(root, STATE_COLLAPSED_SOURCE);
    }
    return;
  }
  if (raw > 1 - COLLAPSE_DRAG_THRESHOLD) {
    if (root.dataset.state !== STATE_COLLAPSED_ANON) {
      setState(root, STATE_COLLAPSED_ANON);
    }
    return;
  }
  if (root.dataset.state !== STATE_OPEN) {
    setState(root, STATE_OPEN);
  }
  setRatio(root, splitter, raw);
});
document.addEventListener("mouseup", () => {
  if (!dragCtx) return;
  dragCtx = null;
  document.body.style.cursor = "";
  document.body.style.userSelect = "";
});

function attachSplitResize() {
  const root = document.querySelector(".split-resizable");
  if (!root || root.dataset.resizeBound) return;
  root.dataset.resizeBound = "1";

  const splitter = root.querySelector(".splitter");
  if (!splitter) return;

  splitter.addEventListener("mousedown", (e) => {
    // Drag works from collapsed states too — dragging away from the edge
    // restores the open layout.
    dragCtx = { root, splitter };
    e.preventDefault();
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  });

  splitter.addEventListener("dblclick", () => {
    // Double-click is the "reset" gesture — make sure we leave any collapsed
    // state too, otherwise the 50/50 ratio change has no visible effect.
    if (root.dataset.state !== STATE_OPEN) {
      setState(root, STATE_OPEN);
    }
    setRatio(root, splitter, DEFAULT_RATIO);
  });

  splitter.addEventListener("keydown", (e) => {
    if (root.dataset.state !== STATE_OPEN) return;
    const cur = getRatio(root);
    if (e.key === "ArrowLeft")  { setRatio(root, splitter, cur - KEY_STEP); e.preventDefault(); }
    if (e.key === "ArrowRight") { setRatio(root, splitter, cur + KEY_STEP); e.preventDefault(); }
    if (e.key === "Home")       { setRatio(root, splitter, MIN_RATIO);      e.preventDefault(); }
    if (e.key === "End")        { setRatio(root, splitter, MAX_RATIO);      e.preventDefault(); }
  });

  root.querySelectorAll(".pane-collapse-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const target = btn.dataset.targetSide; // "source" | "anon"
      const wanted = COLLAPSED_BY_SIDE[target];
      setState(root, root.dataset.state === wanted ? STATE_OPEN : wanted);
    });
  });

  root.querySelectorAll(".pane").forEach((pane) => {
    pane.addEventListener("click", (e) => {
      if (!pane.classList.contains("collapsed")) return;
      if (e.target.closest(".pane-body")) return;
      setState(root, STATE_OPEN);
    });
  });
}

function syncCollapsedClasses() {
  const root = document.querySelector(".split-resizable");
  if (!root) return;
  const state = root.dataset.state || STATE_OPEN;
  root.querySelectorAll(".pane").forEach((pane) => {
    const side = pane.dataset.side;
    pane.classList.toggle("collapsed", state === COLLAPSED_BY_SIDE[side]);
  });
  // Each collapse button targets the OPPOSITE pane. Show "expand" wording when
  // that target is already collapsed, "collapse" wording otherwise. Labels come
  // from data-i18n-* attributes set by the template (already translated).
  const collapseLabel = root.dataset.i18nCollapse || "";
  const expandLabel   = root.dataset.i18nExpand   || collapseLabel;
  root.querySelectorAll(".pane-collapse-btn").forEach((btn) => {
    const targetCollapsed = state === COLLAPSED_BY_SIDE[btn.dataset.targetSide];
    const label = targetCollapsed ? expandLabel : collapseLabel;
    if (label) {
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
    }
  });
}

const observer = new MutationObserver(syncCollapsedClasses);
function observeRoot() {
  const root = document.querySelector(".split-resizable");
  if (!root) return;
  if (root.dataset.observed) return;
  root.dataset.observed = "1";
  observer.observe(root, { attributes: true, attributeFilter: ["data-state"] });
  syncCollapsedClasses();
}

function init() {
  attachSplitResize();
  observeRoot();
}

document.body.addEventListener("htmx:afterSwap", init);
document.addEventListener("DOMContentLoaded", init);
