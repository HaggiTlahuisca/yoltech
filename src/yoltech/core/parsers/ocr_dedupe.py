# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Descarta bloques OCR que ya están cubiertos por texto nativo. Sin dependencias de PDF.

Lo usan los dos parsers de PDF, para que una página escaneada con texto nativo no duplique
palabras al añadir el OCR.
"""

from __future__ import annotations

from yoltech.core.models import TextBlock

_COVERED_RATIO_THRESHOLD = 0.50


def without_existing_text_duplicates(
    ocr_blocks: list[TextBlock],
    existing_blocks: list[TextBlock],
) -> list[TextBlock]:
    """Descarta OCR que queda cubierto al menos 50 % por texto nativo."""
    existing_boxes = [
        run.bbox
        for block in existing_blocks
        for run in block.runs
        if run.bbox is not None
    ]
    if not existing_boxes:
        return ocr_blocks
    filtered: list[TextBlock] = []
    for block in ocr_blocks:
        run_boxes = [run.bbox for run in block.runs if run.bbox is not None]
        if not run_boxes:
            filtered.append(block)
            continue
        if any(
            covered_ratio(box, existing_boxes) < _COVERED_RATIO_THRESHOLD
            for box in run_boxes
        ):
            filtered.append(block)
    return filtered


def covered_ratio(
    box: tuple[float, float, float, float],
    existing_boxes: list[tuple[float, float, float, float]],
) -> float:
    x0, y0, x1, y1 = box
    area = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    if area <= 0:
        return 0.0
    covered = 0.0
    for ex0, ey0, ex1, ey1 in existing_boxes:
        ix0, iy0 = max(x0, ex0), max(y0, ey0)
        ix1, iy1 = min(x1, ex1), min(y1, ey1)
        if ix1 > ix0 and iy1 > iy0:
            covered += (ix1 - ix0) * (iy1 - iy0)
    return min(1.0, covered / area)
