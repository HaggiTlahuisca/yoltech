# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Ayudantes de identificación de bloque para bloques de texto PDF respaldados por OCR."""

from __future__ import annotations

OCR_BLOCK_MARKER = "/ocr/"


def make_ocr_block_id(*, page_idx: int, block_idx: int) -> str:
    return f"pdf/page_{page_idx}/ocr/block_{block_idx}"


def is_ocr_block_id(block_id: str) -> bool:
    return block_id.startswith("pdf/page_") and OCR_BLOCK_MARKER in block_id
