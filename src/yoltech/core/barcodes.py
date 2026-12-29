# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detección de códigos QR y de barras en imágenes.

Usa ``pyrxing`` para localizar códigos.
Sin dependencias del sistema ni DLLs externas.

Uso:

* PDF: :func:`find_code_boxes_in_page` devuelve las zonas de los códigos en coordenadas de la
  página; el escritor PDF las cubre siempre con cuadro negro.
* DOCX, XLSX, TXT, HTML, RTF: :func:`scan_code_warnings` no modifica nada; solo emite avisos
  para que la persona revise los códigos a mano.
"""

from __future__ import annotations

import io
import logging
import zipfile
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf

from yoltech.core.models import Warning_

logger = logging.getLogger(__name__)

# Carpetas donde Office guarda las imágenes incrustadas.
_OFFICE_MEDIA_PREFIXES = ("word/media/", "xl/media/", "ppt/media/")

# Formatos en los que la herramienta no puede revisar imágenes.
_NO_IMAGE_SCAN_FORMATS = frozenset({"txt", "md", "csv", "html", "rtf"})

_PDF_RENDER_ZOOM = 2.0
_PDF_BOX_MARGIN_PT = 2.0

_barcode_scan_failed: ContextVar[bool] = ContextVar(
    "yoltech_barcode_scan_failed", default=False
)

Box = tuple[float, float, float, float]


def _box_from_pyrxing(result: Any) -> Box | None:
    """Convierte los puntos de un resultado de pyrxing en una caja (x0, y0, x1, y1)."""
    points = getattr(result, "points", None)
    if not points:
        return None
    xs = [float(p.x) for p in points]
    ys = [float(p.y) for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _decode_with_pyrxing(samples: np.ndarray) -> list[Box]:
    try:
        from pyrxing import read_barcodes
    except ImportError:
        logger.warning("pyrxing no está instalado; no se revisan códigos.")
        return []
    boxes: list[Box] = []
    try:
        # pyrxing acepta una matriz HxW de un solo canal, no una imagen RGB HxWx3.
        # La conversión aquí cubre tanto las páginas PDF como las imágenes de Office.
        if samples.ndim == 3:
            grayscale = np.asarray(
                np.dot(samples[..., :3], np.array([0.299, 0.587, 0.114])),
                dtype=np.uint8,
            )
            samples = np.ascontiguousarray(grayscale)
        for result in read_barcodes(samples):
            box = _box_from_pyrxing(result)
            if box is not None:
                boxes.append(box)
    except Exception:  # noqa: BLE001 - una librería de lectura no debe tumbar el documento
        _barcode_scan_failed.set(True)
        logger.exception("pyrxing falló al leer códigos.")
    return boxes


def reset_barcode_scan_status() -> None:
    """Limpia el estado de errores de códigos para una ejecución del pipeline."""
    _barcode_scan_failed.set(False)


def barcode_scan_failed() -> bool:
    """Indica si una lectura de códigos falló durante la ejecución actual."""
    return _barcode_scan_failed.get()


def mark_barcode_scan_failed() -> None:
    """Marca un fallo de revisión cuando falla la renderización de una página PDF."""
    _barcode_scan_failed.set(True)


def find_code_boxes_in_rgb(samples: np.ndarray) -> list[Box]:
    """Devuelve las cajas de los códigos en una imagen RGB (alto, ancho, 3) de tipo uint8."""
    if samples.size == 0:
        return []
    return _decode_with_pyrxing(samples)


def find_code_boxes_in_page(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Devuelve las zonas de códigos QR o de barras de una página PDF, en coordenadas de página."""
    matrix = pymupdf.Matrix(_PDF_RENDER_ZOOM, _PDF_RENDER_ZOOM)
    pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=False)
    if pix.width == 0 or pix.height == 0:
        return []
    raw = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)
    samples = np.ascontiguousarray(raw[:, : pix.width * 3].reshape(pix.height, pix.width, 3))

    rects: list[pymupdf.Rect] = []
    for x0, y0, x1, y1 in find_code_boxes_in_rgb(samples):
        rect = pymupdf.Rect(
            x0 / _PDF_RENDER_ZOOM - _PDF_BOX_MARGIN_PT,
            y0 / _PDF_RENDER_ZOOM - _PDF_BOX_MARGIN_PT,
            x1 / _PDF_RENDER_ZOOM + _PDF_BOX_MARGIN_PT,
            y1 / _PDF_RENDER_ZOOM + _PDF_BOX_MARGIN_PT,
        )
        rects.append(rect & page.rect)
    return rects


def _count_codes_in_office_images(path: Path) -> int:
    """Cuenta los códigos dentro de las imágenes incrustadas de un DOCX o XLSX."""
    try:
        from PIL import Image
    except ImportError:
        logger.warning("Pillow no está disponible; no se revisan imágenes de DOCX/XLSX.")
        return 0

    total = 0
    try:
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.startswith(_OFFICE_MEDIA_PREFIXES):
                    continue
                try:
                    with Image.open(io.BytesIO(archive.read(name))) as image:
                        samples = np.asarray(image.convert("RGB"), dtype=np.uint8)
                except Exception:  # noqa: BLE001 - formatos que Pillow no abre (EMF, WMF, etc.)
                    continue
                total += len(find_code_boxes_in_rgb(np.ascontiguousarray(samples)))
    except zipfile.BadZipFile:
        return 0
    return total


def scan_code_warnings(path: Path, fmt: str) -> list[Warning_]:
    """Avisos sobre códigos QR o de barras que la herramienta no modifica en el formato dado."""
    if fmt in _NO_IMAGE_SCAN_FORMATS:
        return [
            Warning_(
                code="CODIGO_NO_REVISADO",
                message=(
                    "Este formato no permite revisar imágenes. Si el documento contiene códigos "
                    "QR o de barras, la herramienta no los detecta ni los oculta; revíselos a mano."
                ),
                tier="informational",
            )
        ]
    if fmt in {"docx", "xlsx"}:
        found = _count_codes_in_office_images(path)
        if found:
            return [
                Warning_(
                    code="CODIGO_EN_IMAGEN",
                    message=(
                        f"Se detectaron {found} código(s) QR o de barras dentro de imágenes del "
                        "documento. La herramienta no los modifica en este formato; revíselos y "
                        "reemplácelos manualmente si contienen datos personales."
                    ),
                    tier="risky",
                )
            ]
    return []
