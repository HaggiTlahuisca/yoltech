# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Imágenes por página para el backend PDF Oxide (sin PyMuPDF).

* Geometría: ``PdfDocument.page_images`` (x, y, width, height en puntos).
* Contenido: ``PdfDocument.extract_image_bytes`` (PNG) decodificado con Pillow, solo para
  imágenes grandes.
* Contenido vectorial (para el aviso de página sin texto): operadores de trazo y relleno leídos
  con pikepdf, que ya es parte del backend.

Aplica las mismas reglas que PyMuPDF (``yoltech.core.pdf_image_rules``).
"""

from __future__ import annotations

import importlib
import io
from pathlib import Path
from typing import Any

from yoltech.core import pdf_image_rules

_PATH_OPERATORS = frozenset({"m", "l", "c", "v", "y", "re"})
_PAINT_OPERATORS = frozenset({"f", "F", "f*", "S", "s", "B", "B*", "b", "b*"})
_THUMBNAIL_SIZE = (320, 320)


def page_box(doc: Any, page_idx: int) -> tuple[float, float, float, float]:
    """Caja de recorte de la página; si no existe, la caja de medios (igual que PyMuPDF)."""

    for getter in (doc.page_crop_box, doc.page_media_box):
        try:
            raw = getter(page_idx)
        except Exception:
            continue
        if raw is not None and len(raw) == 4:
            x0, y0, x1, y1 = (float(value) for value in raw)
            return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    return (0.0, 0.0, 0.0, 0.0)


def image_coverages(doc: Any, page_idx: int) -> list[float]:
    """Fracción de la página que cubre cada imagen, en el orden de ``page_images``."""

    box = page_box(doc, page_idx)
    page_area = abs((box[2] - box[0]) * (box[3] - box[1]))
    if page_area <= 0:
        return []
    coverages: list[float] = []
    for entry in doc.page_images(page_idx):
        x0 = float(entry["x"])
        y0 = float(entry["y"])
        x1 = x0 + float(entry["width"])
        y1 = y0 + float(entry["height"])
        clip_w = max(0.0, min(x1, box[2]) - max(x0, box[0]))
        clip_h = max(0.0, min(y1, box[3]) - max(y0, box[1]))
        coverages.append(clip_w * clip_h / page_area)
    return coverages


def page_has_large_ink_image(doc: Any, page_idx: int, coverages: list[float]) -> bool:
    """True si alguna imagen grande de la página tiene contenido oscuro (sin OCR).

    Si no se puede decodificar una imagen grande, cuenta como contenido.
    """

    large = [index for index, cov in enumerate(coverages) if pdf_image_rules.is_large_image(cov)]
    if not large:
        return False
    try:
        decoded = doc.extract_image_bytes(page_idx)
    except Exception:
        return True
    flags = [_png_has_ink(item) for item in decoded]
    if len(flags) == len(coverages):
        return any(flags[index] for index in large)
    # El número de imágenes no coincide con page_images: se es conservador con cualquiera.
    return any(flags)


def page_has_vector_content(path: Path) -> list[bool] | None:
    """Por página, si hay trazados que se pintan. ``None`` si pikepdf no está disponible."""

    try:
        pikepdf = importlib.import_module("pikepdf")
    except ImportError:
        return None
    try:
        with pikepdf.open(path) as pdf:
            result: list[bool] = []
            for page in pdf.pages:
                try:
                    operators = {str(item.operator) for item in pikepdf.parse_content_stream(page)}
                except Exception:
                    operators = set()
                result.append(bool(operators & _PATH_OPERATORS) and bool(operators & _PAINT_OPERATORS))
            return result
    except Exception:
        return None


def _png_has_ink(item: Any) -> bool:
    try:
        from PIL import Image

        data = item["data"] if isinstance(item, dict) else item
        image = Image.open(io.BytesIO(data)).convert("L")
        image.thumbnail(_THUMBNAIL_SIZE)
        total = image.width * image.height
        if total <= 0:
            return False
        histogram = image.histogram()
        dark = sum(histogram[: pdf_image_rules.INK_LUMA_THRESHOLD])
        return pdf_image_rules.has_ink(dark / total)
    except Exception:
        return True
