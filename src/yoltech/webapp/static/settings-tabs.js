// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
function activatePane(tablist, pane, focusTab = false) {
  const modal = tablist.closest("[data-settings-modal]");
  if (!modal) return;

  const tabs = Array.from(tablist.querySelectorAll("[data-settings-tab]"));
  const selected = tabs.find((tab) => tab.dataset.settingsTab === pane);
  if (!selected) return;

  tabs.forEach((tab) => {
    const active = tab === selected;
    tab.setAttribute("aria-selected", active ? "true" : "false");
    tab.tabIndex = active ? 0 : -1;
  });
  modal.querySelectorAll("[data-settings-pane]").forEach((panel) => {
    panel.hidden = panel.dataset.settingsPane !== pane;
  });
  if (focusTab) selected.focus();
}

// Run before htmx's bubbling listener. In WKWebView htmx may stop the event
// before a delegated bubble listener sees it, leaving persistence successful
// while the visible pane never changes.
document.addEventListener("click", (event) => {
  if (!(event.target instanceof Element)) return;
  const tab = event.target.closest("[data-settings-tab]");
  if (!tab) return;
  const tablist = tab.closest("[data-settings-tabs]");
  if (tablist) activatePane(tablist, tab.dataset.settingsTab || "");
}, true);

document.addEventListener("keydown", (event) => {
  if (!(event.target instanceof Element)) return;
  const current = event.target.closest("[data-settings-tab]");
  if (!current) return;
  const tablist = current.closest("[data-settings-tabs]");
  if (!tablist) return;

  const tabs = Array.from(tablist.querySelectorAll("[data-settings-tab]"));
  const index = tabs.indexOf(current);
  let nextIndex = null;
  if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
  if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
  if (event.key === "Home") nextIndex = 0;
  if (event.key === "End") nextIndex = tabs.length - 1;
  if (nextIndex === null) return;

  event.preventDefault();
  const next = tabs[nextIndex];
  activatePane(tablist, next.dataset.settingsTab || "", true);
  next.click();
});
