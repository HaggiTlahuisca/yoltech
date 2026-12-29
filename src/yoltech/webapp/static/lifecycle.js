// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// Tell the local webapp server when this tab is alive and when it's gone.
// See src/yoltech/webapp/lifecycle.py for the matching server logic and
// the rationale (single-user local app, ~500 MB RAM resident, pilots can't
// kill processes by hand).
//
// Two signals:
//   * a 30s heartbeat — keeps the server alive while ANY tab heartbeats;
//   * a sendBeacon on pagehide — graceful "I'm leaving" notice. The server
//     waits a beacon-grace window (~10s) before shutting down so a tab
//     refresh has time to reconnect.
//
// Tab id is generated once per session (sessionStorage) so a refresh keeps
// the same id and the disconnect/reconnect cancellation works.

(function () {
  "use strict";

  var HEARTBEAT_INTERVAL_MS = 30000;
  var TAB_ID_STORAGE_KEY = "yoltech:lifecycle:tabId";

  function tabId() {
    try {
      var existing = sessionStorage.getItem(TAB_ID_STORAGE_KEY);
      if (existing) return existing;
      var fresh =
        (typeof crypto !== "undefined" && crypto.randomUUID)
          ? crypto.randomUUID()
          : "tab-" + Math.random().toString(36).slice(2) + "-" + Date.now();
      sessionStorage.setItem(TAB_ID_STORAGE_KEY, fresh);
      return fresh;
    } catch (_err) {
      // sessionStorage may be unavailable (private browsing, very old browsers).
      // Falling back to a per-page-load id still works — the server only uses
      // tab ids to count distinct live tabs.
      return "tab-" + Math.random().toString(36).slice(2) + "-" + Date.now();
    }
  }

  function postJson(path, payload) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      keepalive: true,
    }).catch(function (_err) {
      // Heartbeat failures are non-fatal — the server's timeout path will
      // eventually catch a real disconnect.
    });
  }

  function sendDisconnect(tid) {
    var blob = new Blob([JSON.stringify({ tab_id: tid })], {
      type: "application/json",
    });
    if (
      typeof navigator !== "undefined" &&
      typeof navigator.sendBeacon === "function"
    ) {
      navigator.sendBeacon("/disconnect", blob);
    } else {
      // Fallback for older browsers without sendBeacon. ``keepalive: true``
      // lets the request survive the page-hide; if even that's missing,
      // the server's heartbeat timeout still catches the gone tab within
      // a few minutes.
      postJson("/disconnect", { tab_id: tid });
    }
  }

  var tid = tabId();

  // First heartbeat fires immediately so the server sees the tab register
  // before any 30-second window can elapse.
  postJson("/heartbeat", { tab_id: tid });

  // Periodic heartbeat. ``setInterval`` keeps firing until the page unloads.
  var timer = setInterval(function () {
    postJson("/heartbeat", { tab_id: tid });
  }, HEARTBEAT_INTERVAL_MS);

  // ``pagehide`` covers tab close, refresh, and navigation away. It's the
  // standard replacement for ``beforeunload`` in modern browsers and works
  // on mobile too (where ``beforeunload`` doesn't always fire). The
  // disconnect beacon is best-effort; on browser crash the heartbeat
  // timeout takes over.
  window.addEventListener("pagehide", function () {
    clearInterval(timer);
    sendDisconnect(tid);
  });
})();
