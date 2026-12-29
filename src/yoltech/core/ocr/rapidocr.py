# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Procesamiento de página OCR local con RapidOCR (ONNX Runtime)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from yoltech.core.errors import OcrUnavailableError
from yoltech.core.models import Run, TextBlock, Warning_
from yoltech.core.ocr.block_ids import make_ocr_block_id
from yoltech.core.ocr.runtime import RapidOcrRuntime


@dataclass(frozen=True)
class OcrLine:
    """Una línea OCR reconocida, en coordenadas de página PDF."""

    text: str
    bbox: tuple[float, float, float, float]
    confidence: float | None
    order: int


@dataclass(frozen=True)
class RenderedPageImage:
    """Imagen renderizada de página PDF más dimensiones para el mapeo de coordenadas."""

    image: bytes
    image_width: int
    image_height: int
    page_width: float
    page_height: float


class OcrPageRenderer(Protocol):
    """Convierte una página PDF específica del analizador en PNG para OCR."""

    def render_png(self, page: Any, page_idx: int, *, dpi: int) -> RenderedPageImage: ...


class PyMuPDFPageRenderer:
    """Renderizador OCR predeterminado para el analizador de PDF PyMuPDF."""

    def render_png(self, page: Any, page_idx: int, *, dpi: int) -> RenderedPageImage:
        del page_idx
        import pymupdf

        scale = dpi / 72.0
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        return RenderedPageImage(
            image=pixmap.tobytes("png"),
            image_width=int(pixmap.width),
            image_height=int(pixmap.height),
            page_width=float(page.rect.width),
            page_height=float(page.rect.height),
        )


class RapidOcrPageProcessor:
    """Convierte una página escaneada renderizada en bloques de texto respaldados por OCR."""

    def __init__(
        self,
        runtime: RapidOcrRuntime,
        *,
        dpi: int = 300,
        renderer: OcrPageRenderer | None = None,
    ) -> None:
        self._runtime = runtime
        self._dpi = dpi
        self._renderer = renderer or PyMuPDFPageRenderer()
        self._page_confidences: dict[int, float] = {}

    def parse_page(self, page: Any, page_idx: int) -> list[TextBlock]:
        rendered = self._renderer.render_png(page, page_idx, dpi=self._dpi)
        lines = _run_rapidocr(
            engine=self._runtime.engine,
            image=rendered.image,
            page_width=rendered.page_width,
            page_height=rendered.page_height,
            image_width=rendered.image_width,
            image_height=rendered.image_height,
        )
        self._store_page_confidence(page_idx, lines)
        return lines_to_text_blocks(lines, page_idx=page_idx)

    def warnings_for_page(self, page_idx: int) -> list[Warning_]:
        confidence = self._page_confidences.get(page_idx)
        if confidence is None:
            return []
        if confidence < 50.0:
            return [
                Warning_(
                    code="PDF_OCR_UNRELIABLE",
                    message=(
                        f"La confianza promedio del OCR en la página {page_idx + 1} del PDF es de {confidence:.1f} %"
                    ),
                    tier="unsafe",
                )
            ]
        if confidence < 80.0:
            return [
                Warning_(
                    code="PDF_OCR_LOW_CONFIDENCE",
                    message=(
                        f"La confianza promedio del OCR en la página {page_idx + 1} del PDF es de {confidence:.1f} %"
                    ),
                    tier="risky",
                )
            ]
        return []

    def _store_page_confidence(self, page_idx: int, lines: list[OcrLine]) -> None:
        confidences = [line.confidence for line in lines if line.confidence is not None]
        if not confidences:
            self._page_confidences.pop(page_idx, None)
            return
        self._page_confidences[page_idx] = sum(confidences) / len(confidences)


def _run_rapidocr(
    *,
    engine: Any,
    image: bytes,
    page_width: float,
    page_height: float,
    image_width: int,
    image_height: int,
) -> list[OcrLine]:
    """Ejecuta RapidOCR sobre el PNG y mapea su salida a OcrLine en puntos de página.

    RapidOCR devuelve ``[bbox(4 puntos), texto, confianza 0-1]`` por línea
    detectada. La confianza se normaliza a 0-100. El polígono de 4 puntos se
    reduce a un rectángulo alineado a ejes, que es lo que consumen los Run.
    """
    import io

    from PIL import Image

    try:
        pil_image = Image.open(io.BytesIO(image))
        # Limitar dimensiones máximas para evitar 'bad allocation' (OOM / Clip node error en ONNX Runtime)
        max_dim = 1800
        w, h = pil_image.size
        if max(w, h) > max_dim:
            scale_factor = max_dim / float(max(w, h))
            new_w, new_h = max(1, int(w * scale_factor)), max(1, int(h * scale_factor))
            pil_image = pil_image.resize((new_w, new_h), Image.Resampling.LANCZOS)
            image_width, image_height = new_w, new_h

        array = np.asarray(pil_image)
    except Exception as exc:
        raise OcrUnavailableError() from exc

    try:
        result, _elapsed = engine(array)
    except Exception as exc:
        # Reintento con imagen a la mitad de resolución si falla por memoria en ONNX Runtime
        try:
            w, h = pil_image.size
            pil_image_half = pil_image.resize((max(1, w // 2), max(1, h // 2)), Image.Resampling.LANCZOS)
            array_half = np.asarray(pil_image_half)
            result, _elapsed = engine(array_half)
            image_width, image_height = pil_image_half.size
        except Exception:
            raise OcrUnavailableError() from exc

    scale_x = page_width / max(image_width, 1)
    scale_y = page_height / max(image_height, 1)

    lines: list[OcrLine] = []
    if not result:
        return lines
    for item in result:
        try:
            polygon, text, score = item[0], str(item[1]).strip(), float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not text:
            continue
        xs = [float(point[0]) for point in polygon]
        ys = [float(point[1]) for point in polygon]
        left, top = min(xs), min(ys)
        right, bottom = max(xs), max(ys)
        lines.append(
            OcrLine(
                text=text,
                bbox=(
                    left * scale_x,
                    top * scale_y,
                    right * scale_x,
                    bottom * scale_y,
                ),
                confidence=score * 100.0 if score <= 1.0 else score,
                order=len(lines),
            )
        )
    return lines


def lines_to_text_blocks(lines: list[OcrLine], *, page_idx: int) -> list[TextBlock]:
    """Crea un TextBlock por línea OCR, con un Run por línea.

    RapidOCR ya agrupa el texto en líneas con su polígono; no hay que
    reagrupar la salida de un TSV. El orden de
    detección de RapidOCR es orden de lectura (arriba-abajo, izquierda-derecha).
    """
    ordered = sorted(lines, key=lambda item: item.order)
    blocks: list[TextBlock] = []
    for block_idx, line in enumerate(ordered):
        if not line.text.strip():
            continue
        blocks.append(
            TextBlock(
                block_id=make_ocr_block_id(page_idx=page_idx, block_idx=block_idx),
                text=line.text,
                runs=[
                    Run(
                        run_id=0,
                        text_start=0,
                        text_end=len(line.text),
                        bbox=line.bbox,
                        page=page_idx,
                    )
                ],
            )
        )
    return blocks