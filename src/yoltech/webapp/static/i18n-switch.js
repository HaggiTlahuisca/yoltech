// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// Close the language menu when clicking anywhere outside the picker. The menu
// is htmx-injected into `.lang-menu`; clearing its children closes it. The
// guard keeps the picker button's own opening click (which bubbles here) and
// clicks on the menu items from self-closing the menu prematurely.
document.addEventListener("click", function (e) {
  document.querySelectorAll(".lang-menu").forEach(function (menu) {
    if (!menu.firstChild) return; // nothing open
    if (e.target.closest(".lang-picker-wrap")) return; // click inside picker
    menu.replaceChildren();
  });
});

// Language switcher — calls POST /session/lang, then reloads the page.
window.setLang = async function (lang) {
  const meta = document.querySelector("meta[name=csrf-token]");
  const csrf = meta ? meta.content : "";
  const response = await fetch("/session/lang", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify({ lang }),
  });
  if (!response.ok) return;
  try {
    await window.webkit?.messageHandlers?.appMenu?.postMessage({
      action: "setLanguage",
      language: lang,
    });
  } catch {
    // The browser/PyPI UI has no native menu bridge.
  }
  window.location.reload();
};
