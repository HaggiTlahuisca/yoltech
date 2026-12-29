// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
function autoUpdateBridge() {
  return window.webkit?.messageHandlers?.autoUpdate;
}

async function refreshAutoUpdate(input) {
  const bridge = autoUpdateBridge();
  if (!bridge) return;

  input.disabled = true;
  try {
    const result = await bridge.postMessage({ action: "get" });
    input.checked = Boolean(result?.enabled);
    input.disabled = false;
  } catch {
    input.disabled = true;
  }
}

function refreshAutoUpdateInputs(root) {
  if (!(root instanceof Element || root instanceof Document)) return;
  root.querySelectorAll("[data-mac-auto-update]").forEach(refreshAutoUpdate);
}

document.addEventListener("change", async (event) => {
  const input = event.target;
  if (!(input instanceof HTMLInputElement) || !input.matches("[data-mac-auto-update]")) {
    return;
  }

  const bridge = autoUpdateBridge();
  const previous = !input.checked;
  if (!bridge) {
    input.checked = previous;
    return;
  }

  input.disabled = true;
  try {
    const result = await bridge.postMessage({ action: "set", enabled: input.checked });
    input.checked = Boolean(result?.enabled);
  } catch {
    input.checked = previous;
  } finally {
    input.disabled = false;
  }
});

document.addEventListener("DOMContentLoaded", () => refreshAutoUpdateInputs(document));
document.addEventListener("htmx:load", (event) => refreshAutoUpdateInputs(event.detail.elt));
