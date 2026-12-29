// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
function updateDownloadingLabelWithoutSwap(event) {
  const currentHost = event.detail?.target;
  if (!(currentHost instanceof Element) || !currentHost.matches(".model-status-host")) return;

  const currentPill = currentHost.querySelector(".model-status-pill.downloading");
  if (!currentPill) return;

  const responseText = event.detail?.xhr?.responseText;
  if (typeof responseText !== "string") return;
  const responseDocument = new DOMParser().parseFromString(
    responseText,
    "text/html",
  );
  const nextHost = responseDocument.querySelector(".model-status-host");
  const nextPill = nextHost?.querySelector(".model-status-pill.downloading");
  if (!nextPill) return;

  const currentLabel = currentPill.querySelector(".model-status-label");
  const nextLabel = nextPill.querySelector(".model-status-label");
  if (!currentLabel || !nextLabel) return;

  currentLabel.textContent = nextLabel.textContent.trim();
  currentPill.title = nextPill.title;
  event.detail.shouldSwap = false;
}

document.body.addEventListener("htmx:beforeSwap", updateDownloadingLabelWithoutSwap);
