// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/preview-busy.js - right-pane busy overlay for preview recomputes

const busyRoots = new Set();
const controlStates = new WeakMap();
let busyPane = null;
let busyListenersAttached = false;

function busyRootFromEvent(event) {
  const elt = event.detail?.elt;
  if (!(elt instanceof Element)) return null;
  if (elt.matches("[data-preview-busy]")) return elt;
  return elt.closest("[data-preview-busy]");
}

function controlsFor(root) {
  if (root instanceof HTMLFormElement) {
    const marked = Array.from(root.querySelectorAll("[data-busy-control]"));
    if (marked.length) return marked;
    return Array.from(root.querySelectorAll("button[type='submit'], button:not([type])"));
  }
  return [root];
}

function disableControl(control) {
  if (controlStates.has(control)) return;
  controlStates.set(control, {
    disabled: "disabled" in control ? control.disabled : undefined,
    ariaDisabled: control.getAttribute("aria-disabled"),
    ariaBusy: control.getAttribute("aria-busy"),
  });
  control.classList.add("control-busy");
  control.setAttribute("aria-busy", "true");
  if ("disabled" in control) {
    control.disabled = true;
  } else {
    control.setAttribute("aria-disabled", "true");
  }
}

function restoreControl(control) {
  const state = controlStates.get(control);
  if (!state) return;
  if ("disabled" in control && state.disabled !== undefined) {
    control.disabled = state.disabled;
  }
  if (state.ariaDisabled === null) {
    control.removeAttribute("aria-disabled");
  } else if (state.ariaDisabled !== undefined) {
    control.setAttribute("aria-disabled", state.ariaDisabled);
  }
  if (state.ariaBusy === null) {
    control.removeAttribute("aria-busy");
  } else if (state.ariaBusy !== undefined) {
    control.setAttribute("aria-busy", state.ariaBusy);
  }
  control.classList.remove("control-busy");
  controlStates.delete(control);
}

function cleanupDisconnectedBusyRoots() {
  busyRoots.forEach((root) => {
    if (root.isConnected) return;
    busyRoots.delete(root);
    controlsFor(root).forEach(restoreControl);
  });
}

function clearBusyState() {
  busyRoots.forEach((root) => {
    controlsFor(root).forEach(restoreControl);
  });
  busyRoots.clear();
  if (busyPane) {
    detachBusyListeners(busyPane);
  }
  document.querySelectorAll(".pane-busy").forEach((pane) => {
    pane.classList.remove("pane-busy");
  });
  document.querySelectorAll(".pane-busy-shade").forEach((node) => node.remove());
}

function ensureBusyOverlay(pane) {
  let shade = pane.querySelector(".pane-busy-shade");
  if (!shade) {
    shade = document.createElement("div");
    shade.className = "pane-busy-shade";
    shade.setAttribute("aria-hidden", "true");
    pane.appendChild(shade);
  }

  return shade;
}

function removeBusyOverlay(pane) {
  pane.querySelectorAll(".pane-busy-shade").forEach((node) => node.remove());
}

function positionBusyOverlay(pane) {
  const shade = ensureBusyOverlay(pane);
  const top = pane.scrollTop;
  const left = pane.scrollLeft;

  shade.style.top = `${top}px`;
  shade.style.left = `${left}px`;
  shade.style.width = `${pane.clientWidth}px`;
  shade.style.height = `${pane.clientHeight}px`;
}

function handleBusyPaneViewportChange() {
  if (!busyPane) return;
  positionBusyOverlay(busyPane);
}

function attachBusyListeners(pane) {
  if (busyPane !== pane && busyPane && busyListenersAttached) {
    detachBusyListeners(busyPane);
  }
  busyPane = pane;
  if (busyListenersAttached) return;
  pane.addEventListener("scroll", handleBusyPaneViewportChange, { passive: true });
  window.addEventListener("resize", handleBusyPaneViewportChange);
  busyListenersAttached = true;
}

function detachBusyListeners(pane) {
  if (!busyListenersAttached) return;
  const attachedPane = busyPane || pane;
  attachedPane.removeEventListener("scroll", handleBusyPaneViewportChange);
  window.removeEventListener("resize", handleBusyPaneViewportChange);
  busyListenersAttached = false;
  busyPane = null;
}

function setPaneBusy() {
  cleanupDisconnectedBusyRoots();
  const pane = document.getElementById("pane-anon");
  if (!pane) {
    if (busyPane) {
      detachBusyListeners(busyPane);
    }
    return;
  }
  const isBusy = busyRoots.size > 0;
  pane.classList.toggle("pane-busy", isBusy);
  if (isBusy) {
    positionBusyOverlay(pane);
    attachBusyListeners(pane);
  } else {
    detachBusyListeners(pane);
    removeBusyOverlay(pane);
  }
}

function beginBusy(event) {
  cleanupDisconnectedBusyRoots();
  const root = busyRootFromEvent(event);
  if (!root) return;
  busyRoots.add(root);
  controlsFor(root).forEach(disableControl);
  setPaneBusy();
}

function endBusy(event) {
  const root = busyRootFromEvent(event);
  cleanupDisconnectedBusyRoots();
  if (root) {
    busyRoots.delete(root);
    controlsFor(root).forEach(restoreControl);
  }
  setPaneBusy();
}

function clearBusyAfterWorkspaceSwap(event) {
  const target = event.detail?.target;
  if (!(target instanceof Element) || target.id !== "workspace") return;
  clearBusyState();
}

document.body.addEventListener("htmx:beforeRequest", beginBusy);
document.body.addEventListener("htmx:afterRequest", endBusy);
document.body.addEventListener("htmx:sendError", endBusy);
document.body.addEventListener("htmx:responseError", endBusy);
document.body.addEventListener("htmx:timeout", endBusy);
document.body.addEventListener("htmx:sendAbort", endBusy);
document.body.addEventListener("htmx:afterSwap", clearBusyAfterWorkspaceSwap);
document.body.addEventListener("htmx:afterSettle", clearBusyAfterWorkspaceSwap);
