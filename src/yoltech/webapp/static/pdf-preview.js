// SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
// SPDX-License-Identifier: AGPL-3.0-only
// Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
const PDF_SCALE_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2, 2.5];

function initPdfPreview(root) {
  if (!root || root.dataset.initialized === "true") return;
  root.dataset.initialized = "true";
  const pageCount = Number(root.dataset.pageCount || 0);
  const images = [...document.querySelectorAll("[data-pdf-image]")];
  const pageLabel = root.querySelector("[data-pdf-page]");
  const zoomLabel = root.querySelector("[data-pdf-zoom]");
  let page = 0;
  let scale = 1;

  function refresh() {
    const percent = Math.round(scale * 100);
    pageLabel.textContent = `Página ${page + 1} de ${pageCount}`;
    zoomLabel.textContent = `${percent}%`;
    root.querySelector("[data-pdf-prev]").disabled = page <= 0;
    root.querySelector("[data-pdf-next]").disabled = page >= pageCount - 1;
    images.forEach((image) => {
      const base = image.dataset.pdfImage === "output" ? root.dataset.outputUrl : root.dataset.sourceUrl;
      image.src = `${base}&page=${page}&scale=${scale}&v=${page}-${percent}`;
    });
  }

  root.querySelector("[data-pdf-prev]").addEventListener("click", () => { page -= 1; refresh(); });
  root.querySelector("[data-pdf-next]").addEventListener("click", () => { page += 1; refresh(); });
  root.querySelector("[data-pdf-zoom-out]").addEventListener("click", () => {
    scale = PDF_SCALE_STEPS[Math.max(0, PDF_SCALE_STEPS.indexOf(scale) - 1)]; refresh();
  });
  root.querySelector("[data-pdf-zoom-in]").addEventListener("click", () => {
    scale = PDF_SCALE_STEPS[Math.min(PDF_SCALE_STEPS.length - 1, PDF_SCALE_STEPS.indexOf(scale) + 1)]; refresh();
  });
  refresh();
}

function scanPdfPreviews() {
  initPdfPreview(document.querySelector("[data-pdf-preview]"));
}

document.addEventListener("DOMContentLoaded", scanPdfPreviews);
document.body.addEventListener("htmx:afterSwap", scanPdfPreviews);
