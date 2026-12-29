// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/highlight-pair.js — sync hover state between source entity and anon token
function highlightByEntityId(entId, on) {
  const action = on ? "add" : "remove";
  document.querySelectorAll(`.tok[data-token-entity="${entId}"]`)
    .forEach(el => el.classList[action]("highlighted"));
  document.querySelectorAll(`.ent[data-entity-id="${entId}"]`)
    .forEach(el => el.classList[action]("highlighted"));
}

document.addEventListener("mouseover", (e) => {
  const tok = e.target.closest(".tok");
  if (tok && tok.dataset.tokenEntity) { highlightByEntityId(tok.dataset.tokenEntity, true); return; }
  const ent = e.target.closest(".ent");
  if (ent && ent.dataset.entityId) { highlightByEntityId(ent.dataset.entityId, true); }
});

document.addEventListener("mouseout", (e) => {
  const target = e.target.closest(".tok, .ent");
  if (!target) return;
  // Don't flicker when moving between child nodes inside the same span.
  if (e.relatedTarget && target.contains(e.relatedTarget)) return;
  const id = target.dataset.tokenEntity || target.dataset.entityId;
  if (id) highlightByEntityId(id, false);
});
