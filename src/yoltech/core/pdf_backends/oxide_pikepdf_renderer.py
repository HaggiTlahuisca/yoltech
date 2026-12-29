# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PDF Oxide renderizador para RapiOCR."""

from __future__ import annotations

import struct
from typing import Any


from yoltech.core.ocr.rapidocr import RenderedPageImage

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"


class PdfOxidePageRenderer:
    """Render PDF Oxide pages into PNG images for OCR."""

    def __init__(self, doc: Any) -> None:
        self._doc = doc

    def render_png(self, page: object, page_idx: int, *, dpi: int) -> RenderedPageImage:
        del page
        image = self._doc.render_page(page_idx, dpi=dpi, format="png")
        if not isinstance(image, bytes):
            image = bytes(image)
        image_width, image_height = _png_size(image)
        page_width, page_height = self._page_size(page_idx)
        return RenderedPageImage(
            image=image,
            image_width=image_width,
            image_height=image_height,
            page_width=page_width,
            page_height=page_height,
        )

    def _page_size(self, page_idx: int) -> tuple[float, float]:
        x0, y0, x1, y1 = _page_box(self._doc, page_idx)
        width = abs(x1 - x0)
        height = abs(y1 - y0)
        if _page_rotation(self._doc, page_idx) % 180 != 0:
            return height, width
        return width, height


def _page_box(doc: Any, page_idx: int) -> tuple[float, float, float, float]:
    try:
        box = doc.page_crop_box(page_idx)
    except Exception:
        box = doc.page_media_box(page_idx)
    if box is None:
        box = doc.page_media_box(page_idx)
    x0, y0, x1, y1 = (float(value) for value in box)
    return (x0, y0, x1, y1)


def _page_rotation(doc: Any, page_idx: int) -> int:
    try:
        return int(doc.page_rotation(page_idx) or 0)
    except Exception:
        return 0


def _png_size(image: bytes) -> tuple[int, int]:
    if not image.startswith(_PNG_HEADER) or len(image) < 24:
        raise ValueError("PDF Oxide renderer did not return a PNG image")
    width, height = struct.unpack(">II", image[16:24])
    return int(width), int(height)
