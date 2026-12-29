// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
document.addEventListener("yoltech:model-installed", () => {
  document.querySelectorAll("[data-model-onboarding]").forEach((modal) => modal.remove());
});
