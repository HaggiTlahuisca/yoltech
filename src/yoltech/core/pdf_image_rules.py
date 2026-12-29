# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Reglas de imágenes en PDF compartidas por todos los backends.

Un solo lugar para los umbrales, de modo que PyMuPDF y PDF Oxide + pikepdf decidan igual:

* OCR solo en páginas sin texto nativo que tengan una imagen que cubra al menos
  ``OCR_MIN_PAGE_COVERAGE`` de la página (escaneo). Las páginas con texto nativo no pasan por OCR.
* Aviso ``PDF_IMAGE_UNCHECKED`` solo para imágenes grandes (``WARN_MIN_PAGE_COVERAGE``) con
  contenido oscuro (``INK_MIN_DARK_RATIO``) en páginas con texto. Logos, escudos y marcas de
  agua claras quedan fuera.
* Texto nativo de hasta ``RESIDUAL_TEXT_MAX_CHARS`` caracteres en una página con imágenes se
  considera residual (número de página, marca) y no cuenta como texto real.
"""

from __future__ import annotations

OCR_MIN_PAGE_COVERAGE = 0.50
WARN_MIN_PAGE_COVERAGE = 0.20
INK_LUMA_THRESHOLD = 100
INK_MIN_DARK_RATIO = 0.01
RESIDUAL_TEXT_MAX_CHARS = 40


def is_scan_like(page_coverage: float) -> bool:
    return page_coverage >= OCR_MIN_PAGE_COVERAGE


def is_large_image(image_coverage: float) -> bool:
    return image_coverage >= WARN_MIN_PAGE_COVERAGE


def has_ink(dark_ratio: float) -> bool:
    return dark_ratio >= INK_MIN_DARK_RATIO


def is_residual_text(text_chars: int, page_has_images: bool) -> bool:
    return page_has_images and text_chars <= RESIDUAL_TEXT_MAX_CHARS
