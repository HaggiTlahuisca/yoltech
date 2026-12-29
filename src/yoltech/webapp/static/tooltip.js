// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/tooltip.js — position tooltip after htmx swap, dismiss with hover grace

// Delay before the popup closes after the pointer leaves both the trigger
// token and the popup itself. Long enough to cross the 6 px gap between them,
// short enough that an idle pointer in empty space doesn't feel sticky.
const DISMISS_DELAY_MS = 220;
let dismissTimer = null;

function dismissAll() {
  for (const host of document.querySelectorAll(".tk-tip-host")) {
    host.replaceChildren();  // safe DOM removal — no innerHTML
  }
}

function scheduleDismiss() {
  if (dismissTimer !== null) return;
  dismissTimer = setTimeout(() => {
    dismissTimer = null;
    dismissAll();
  }, DISMISS_DELAY_MS);
}

function cancelDismiss() {
  if (dismissTimer === null) return;
  clearTimeout(dismissTimer);
  dismissTimer = null;
}

document.body.addEventListener("htmx:afterSwap", (e) => {
  const host = e.target;
  if (!host.classList.contains("tk-tip-host")) return;
  const tip = host.querySelector(".tk-tip");
  if (!tip) return;
  cancelDismiss();  // a freshly rendered tooltip should not inherit a pending close
  // Only one popup visible at a time: now that a fresh one arrived, drop any
  // stale popups still left over from earlier hovers (the sticky-grace would
  // otherwise keep them alive while the pointer is on another token).
  for (const other of document.querySelectorAll(".tk-tip-host")) {
    if (other !== host) other.replaceChildren();
  }
  const token = host.previousElementSibling;
  if (!token) return;
  const rect = token.getBoundingClientRect();
  tip.style.position = "fixed";
  tip.style.top  = (rect.bottom + 6) + "px";
  tip.style.left = rect.left + "px";
});

// Sticky dismiss: close only after DISMISS_DELAY_MS of the pointer being
// off both the trigger token and the popup, so the user can move from the
// token across the gap into the popup without losing it.
document.addEventListener("mouseover", (e) => {
  if (e.target.closest(".tok") || e.target.closest(".tk-tip")) {
    cancelDismiss();
    return;
  }
  scheduleDismiss();
});

// Pointer leaving the viewport doesn't fire mouseover on anything — schedule a
// dismiss so the tooltip doesn't hang around until the next mouse interaction.
document.documentElement.addEventListener("mouseleave", scheduleDismiss);
window.addEventListener("blur", scheduleDismiss);
