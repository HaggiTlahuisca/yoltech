// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/manual-mask.js — show popup on text selection inside source pane
let selPopup = null;

function clearPopup() {
  if (selPopup) { selPopup.remove(); selPopup = null; }
}

function offsetInBlock(block, node, off) {
  const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
  let total = 0, cur;
  while ((cur = walker.nextNode())) {
    if (cur === node) return total + off;
    total += cur.nodeValue.length;
  }
  return -1;
}

async function fetchHtmlFragment(url, options) {
  const r = await fetch(url, options);
  if (!r.ok) throw new Error(`fetch ${url}: ${r.status}`);
  const txt = await r.text();
  // Parse server-rendered HTML in an isolated DOM tree — safe alternative to innerHTML.
  // The fetched HTML is from same-origin localhost-only server, but we still parse safely.
  return new DOMParser().parseFromString(txt, "text/html");
}

function csrfToken() {
  return document.querySelector("meta[name=csrf-token]").content;
}

function sessionToken() {
  return document.body.dataset.sessionToken || new URLSearchParams(window.location.search).get("t") || "";
}

function appUrl(path, params = {}) {
  const url = new URL(path, window.location.origin);
  Object.entries(params).forEach(([key, value]) => url.searchParams.set(key, value));
  const token = sessionToken();
  if (token) url.searchParams.set("t", token);
  return `${url.pathname}${url.search}`;
}

document.addEventListener("mouseup", async (e) => {
  // If the mouseup landed inside an open popup (interacting with the
  // <select> or hitting Apply/Cancel), do nothing — let the popup's
  // own handlers process the event. Without this guard, clicking the
  // dropdown or Apply tore the popup out of the DOM before its
  // native/htmx handler could fire.
  if (selPopup && selPopup.contains(e.target)) return;

  const pane = e.target.closest(".pane-source .pane-body");
  if (!pane) { clearPopup(); return; }

  const sel = window.getSelection();
  if (!sel || sel.isCollapsed) { clearPopup(); return; }
  const text = sel.toString().trim();
  if (!text) { clearPopup(); return; }

  const range = sel.getRangeAt(0);
  const docId = document.body.dataset.docId;
  if (!docId) return;
  const startBlock = range.startContainer.parentElement?.closest("[data-block-id]");
  const endBlock = range.endContainer.parentElement?.closest("[data-block-id]");
  if (!startBlock || startBlock !== endBlock) return;
  const blockId = startBlock.dataset.blockId;
  const startOff = offsetInBlock(startBlock, range.startContainer, range.startOffset);
  const endOff   = offsetInBlock(startBlock, range.endContainer, range.endOffset);
  if (startOff < 0 || endOff < 0) return;

  // Get type guess from server
  const guess = await fetch(
    appUrl(`/preview/${docId}/manual-mask/guess`),
    {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": csrfToken()},
      body: JSON.stringify({text})
    }
  ).then(r => r.json());

  // Get popup fragment from server, attach safely via cloning parsed nodes
  const popupDoc = await fetchHtmlFragment(appUrl("/preview/manual-mask/popup"), {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrfToken()},
    body: JSON.stringify({
      suggested_type: guess.type,
      start: startOff,
      end: endOff,
      doc_id: docId,
      block_id: blockId
    }),
  });

  clearPopup();
  selPopup = document.createElement("div");
  selPopup.className = "sel-popup";
  // Move parsed nodes into popup (safe — DOM nodes, not innerHTML string)
  selPopup.replaceChildren(...popupDoc.body.childNodes);
  document.body.appendChild(selPopup);

  // Use position: fixed so the coords from getBoundingClientRect (which are
  // viewport-relative) align directly. `.sel-popup` defaults to `absolute`
  // in CSS which is document-relative — that diverged from viewport once
  // the user scrolled, placing the popup far above the selection.
  const rect = range.getBoundingClientRect();
  selPopup.style.position = "fixed";
  selPopup.style.top  = (rect.bottom + 4) + "px";
  selPopup.style.left = rect.left + "px";

  // Re-process htmx attributes on newly-inserted DOM
  if (window.htmx) window.htmx.process(selPopup);
});

document.addEventListener("click", (e) => {
  if (selPopup && !selPopup.contains(e.target)) clearPopup();
});
