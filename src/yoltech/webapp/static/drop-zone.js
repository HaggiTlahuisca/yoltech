// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
// static/drop-zone.js - drag & drop file upload for the `.drop` zones
//
// Without this module a dropped file makes the browser navigate away to the file
// itself (the Mac app cancels that navigation, so the gesture does nothing at
// all). The zone's input is a native drop target, but the handlers here own the
// gesture: they cancel the default — which is also what stops the navigation for
// a file dropped just beside the zone — and so replace the native handling
// rather than adding to it. Listeners are delegated from `document`, so every
// htmx swap of `#workspace` (empty / processing / preview) keeps working without
// re-binding.

const ZONE_SELECTOR = "form.drop";
const INPUT_SELECTOR = "input[type='file'][data-document-input]";

function zoneFrom(target) {
  if (!(target instanceof Element)) return null;
  return target.closest(ZONE_SELECTOR);
}

function carriesFiles(event) {
  const types = event.dataTransfer?.types;
  if (!types) return false;
  return Array.from(types).includes("Files");
}

function clearActiveZones(except) {
  document.querySelectorAll(`${ZONE_SELECTOR}.drag-active`).forEach((zone) => {
    if (zone !== except) zone.classList.remove("drag-active");
  });
}

function onDragOver(event) {
  if (!carriesFiles(event)) return;
  // Always cancel the default so the browser never navigates to the payload,
  // even when the file is dropped next to the zone rather than on it.
  event.preventDefault();
  const zone = zoneFrom(event.target);
  clearActiveZones(zone);
  if (!zone) return;
  if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  zone.classList.add("drag-active");
}

function onDragLeave(event) {
  const zone = zoneFrom(event.target);
  if (!zone) return;
  // dragleave also fires when the cursor moves between the zone's own
  // children; only drop the highlight once it truly left the zone.
  const next = event.relatedTarget;
  if (next instanceof Node && zone.contains(next)) return;
  zone.classList.remove("drag-active");
}

function submitFile(zone, file) {
  const input = zone.querySelector(INPUT_SELECTOR);
  if (!input) return;
  const transfer = new DataTransfer();
  transfer.items.add(file);
  input.files = transfer.files;
  // Assigning `files` fires no `change` event, so the inline
  // `onchange="this.form.requestSubmit()"` never runs — submit explicitly.
  // The extension is validated server-side, which renders the localized
  // UNSUPPORTED_FORMAT error; the list of formats is not duplicated here.
  zone.requestSubmit();
}

function onDrop(event) {
  if (!carriesFiles(event)) return;
  event.preventDefault();
  const zone = zoneFrom(event.target);
  clearActiveZones();
  if (!zone) return;
  zone.classList.remove("drag-active");
  const file = event.dataTransfer?.files?.[0];
  if (file) submitFile(zone, file);
}

document.addEventListener("dragover", onDragOver);
document.addEventListener("dragleave", onDragLeave);
document.addEventListener("drop", onDrop);
document.addEventListener("dragend", () => clearActiveZones());
