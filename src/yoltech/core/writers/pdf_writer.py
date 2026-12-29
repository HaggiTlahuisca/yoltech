# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PdfWriter — true redaction via PyMuPDF (§5)."""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import pymupdf

from yoltech.core.barcodes import find_code_boxes_in_page, mark_barcode_scan_failed
from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument, Run, TextBlock
from yoltech.core.ocr.block_ids import is_ocr_block_id


class _PdfTextStyle(NamedTuple):
    fontname: str
    fontsize: float | None


class _PdfTextChunk(NamedTuple):
    text: str
    style: _PdfTextStyle


class _PdfLineReplacement(NamedTuple):
    entity: Entity
    token: str | None
    start: int
    end: int


class _PdfLineRewrite(NamedTuple):
    block: TextBlock
    runs: list[Run]
    replacements: list[_PdfLineReplacement]
    rect: pymupdf.Rect


_SERIF_FONT_MARKERS = ("times", "roman", "serif", "georgia", "cambria", "garamond", "palatino")
_MONO_FONT_MARKERS = ("cour", "mono")
_BASE14_FONTNAMES = {
    ("serif", False, False): "tiro",
    ("serif", True, False): "tibo",
    ("serif", False, True): "tiit",
    ("serif", True, True): "tibi",
    ("mono", False, False): "cour",
    ("mono", True, False): "cobo",
    ("mono", False, True): "coit",
    ("mono", True, True): "cobi",
    ("sans", False, False): "helv",
    ("sans", True, False): "hebo",
    ("sans", False, True): "heit",
    ("sans", True, True): "hebi",
}


class PdfWriter:
    """Escribe PDF con texto (capa de texto) de forma destructiva.

    Modo predeterminado (``black_box=True``): cada dato suprimido se cubre con un
    rectángulo negro sólido y no se escribe ninguna etiqueta.

    El modo heredado ``black_box=False`` conserva temporalmente la sustitución de
    texto para pruebas comparativas. No es la ruta recomendada de producción.

    Los tramos que no tienen geometría de texto utilizable (por ejemplo, texto de OCR)
    siempre se cubren con cuadro negro, porque no hay línea sobre la que reescribir.
    """

    output_suffix = ".pdf"

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
        black_box: bool = True,
    ) -> None:
        try:
            doc = pymupdf.open(str(input_path))
        except pymupdf.FileDataError as exc:
            raise WriteError(f"no se pudo abrir {input_path}: {exc}") from exc

        try:
            blocks_by_id = {block.block_id: block for block in parsed.text_blocks}
            entities_by_page: dict[int, list[tuple[Entity, str]]] = defaultdict(list)
            for entity, token in mapping.items():
                page_idx = self._page_for_entity(entity, blocks_by_id)
                if page_idx is None:
                    continue
                entities_by_page[page_idx].append((entity, token))

            # Los códigos QR y de barras siempre se cubren con cuadro negro, en cualquier modo.
            for page_idx in range(doc.page_count):
                self._apply_code_black_boxes(doc.load_page(page_idx))

            for page_idx, items in entities_by_page.items():
                page = doc.load_page(page_idx)
                if black_box:
                    self._apply_black_boxes(page, items, blocks_by_id)
                else:
                    self._apply_tokens(page, items, blocks_by_id)

            try:
                # Igual que cuadro.py: publicar una copia sin compactación ni limpieza
                # global. Las redacciones ya fueron aplicadas destructivamente en las
                # páginas afectadas; el PDF original permanece intacto.
                doc.save(str(output_path))
            except (OSError, RuntimeError) as exc:
                raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc
        finally:
            doc.close()

    @staticmethod
    def _apply_code_black_boxes(page: pymupdf.Page) -> None:
        """Cubre con cuadro negro los códigos QR y de barras de la página, sin etiqueta."""
        try:
            rects = find_code_boxes_in_page(page)
        except Exception:  # noqa: BLE001 - el QR no debe impedir guardar el documento
            mark_barcode_scan_failed()
            import logging

            logging.getLogger(__name__).exception(
                "No se pudo revisar códigos en una página PDF; se continúa sin cubrirlos."
            )
            return
        if not rects:
            return
        for rect in rects:
            page.add_redact_annot(rect, fill=(0, 0, 0))
        PdfWriter._apply_redactions(page)

    @classmethod
    def _apply_black_boxes(
        cls,
        page: pymupdf.Page,
        items: list[tuple[Entity, str]],
        blocks_by_id: dict[str, TextBlock],
    ) -> None:
        """Cubre cada dato suprimido con un rectángulo negro sólido; no escribe etiquetas."""
        for entity, _token in items:
            for rect in cls._rects_for_entity(entity, blocks_by_id):
                page.add_redact_annot(rect, fill=(0, 0, 0))
        cls._apply_redactions(page)

    @staticmethod
    def _apply_redactions(page: pymupdf.Page) -> None:
        """Materializa redacciones también sobre imágenes y gráficos intersectados."""
        page.apply_redactions(images=2, graphics=1, text=0)

    @classmethod
    def _apply_tokens(
        cls,
        page: pymupdf.Page,
        items: list[tuple[Entity, str]],
        blocks_by_id: dict[str, TextBlock],
    ) -> None:
        """Reemplaza cada dato suprimido por su etiqueta sobre la misma línea.

        Las líneas con texto utilizable se borran (en blanco) y se reescriben con las
        etiquetas. Lo que no tiene línea de texto (por ejemplo, OCR) se cubre con cuadro negro.
        """
        rewrites, fallback_items = cls._line_rewrites_for_items(items, blocks_by_id)

        for rewrite in rewrites:
            page.add_redact_annot(rewrite.rect, fill=(1, 1, 1))
        for entity, _token in fallback_items:
            for rect in cls._rects_for_entity(entity, blocks_by_id):
                page.add_redact_annot(rect, fill=(0, 0, 0))
        cls._apply_redactions(page)

        for rewrite in rewrites:
            cls._insert_line_rewrite(page, rewrite)

    @classmethod
    def _line_rewrites_for_items(
        cls,
        items: list[tuple[Entity, str]],
        blocks_by_id: dict[str, TextBlock],
    ) -> tuple[list[_PdfLineRewrite], list[tuple[Entity, str]]]:
        rewrites: dict[tuple[str, int], _PdfLineRewrite] = {}
        fallback_items: list[tuple[Entity, str]] = []

        for entity, token in items:
            block = blocks_by_id.get(entity.span.block_id)
            if block is not None and cls._is_ocr_block(block.block_id):
                fallback_items.append((entity, token))
                continue

            line_infos = cls._lines_for_entity(entity, blocks_by_id)
            if not line_infos:
                fallback_items.append((entity, token))
                continue

            for block, line_idx, runs in line_infos:
                line_start = min(run.text_start for run in runs)
                line_end = max(run.text_end for run in runs)
                replacement_start = max(entity.span.start, line_start)
                replacement_end = min(entity.span.end, line_end)
                if replacement_start >= replacement_end:
                    continue

                key = (block.block_id, line_idx)
                rewrite = rewrites.get(key)
                if rewrite is None:
                    rewrite = _PdfLineRewrite(
                        block=block,
                        runs=runs,
                        replacements=[],
                        rect=cls._expanded_rect(cls._union_rect(runs)),
                    )
                    rewrites[key] = rewrite

                rewrite.replacements.append(
                    _PdfLineReplacement(
                        entity=entity,
                        token=token if replacement_start == entity.span.start else None,
                        start=replacement_start,
                        end=replacement_end,
                    )
                )

        return list(rewrites.values()), fallback_items

    @staticmethod
    def _is_ocr_block(block_id: str) -> bool:
        return is_ocr_block_id(block_id)

    @classmethod
    def _lines_for_entity(
        cls,
        entity: Entity,
        blocks_by_id: dict[str, TextBlock],
    ) -> list[tuple[TextBlock, int, list[Run]]]:
        block = blocks_by_id.get(entity.span.block_id)
        if block is None:
            return []

        entity_runs = cls._runs_for_entity(entity, block)
        if not entity_runs:
            return []

        matched_lines: list[tuple[int, list[Run]]] = []
        for line_idx, runs in enumerate(cls._line_runs_for_block(block)):
            if any(run in runs for run in entity_runs):
                matched_lines.append((line_idx, runs))

        return [(block, line_idx, runs) for line_idx, runs in matched_lines]

    @staticmethod
    def _page_from_block_id(block_id: str) -> int | None:
        if not block_id.startswith("pdf/page_"):
            return None
        try:
            page_part = block_id.split("/", 2)[1]
            return int(page_part.removeprefix("page_"))
        except (IndexError, ValueError):
            return None

    @classmethod
    def _page_for_entity(
        cls,
        entity: Entity,
        blocks_by_id: dict[str, TextBlock],
    ) -> int | None:
        if entity.span.page is not None:
            return entity.span.page
        block = blocks_by_id.get(entity.span.block_id)
        if block is not None:
            for run in block.runs:
                if run.page is not None:
                    return run.page
        return cls._page_from_block_id(entity.span.block_id)

    @classmethod
    def _rects_for_entity(
        cls,
        entity: Entity,
        blocks_by_id: dict[str, TextBlock],
    ) -> list[pymupdf.Rect]:
        if entity.span.bbox is not None:
            return [pymupdf.Rect(entity.span.bbox)]

        block = blocks_by_id.get(entity.span.block_id)
        if block is None:
            raise WriteError(f"falta el bloque de texto PDF del tramo de la entidad {entity.span.block_id!r}")

        runs = cls._redaction_runs_for_entity(entity, block)
        if not runs:
            raise WriteError(
                f"missing PDF geometry for entity span {entity.span.block_id}"
                f"[{entity.span.start}:{entity.span.end}]"
            )

        return cls._line_rects(runs)

    @staticmethod
    def _runs_for_entity(entity: Entity, block: TextBlock) -> list[Run]:
        return [
            run
            for run in block.runs
            if run.bbox is not None
            and run.text_start < entity.span.end
            and entity.span.start < run.text_end
        ]

    @classmethod
    def _redaction_runs_for_entity(cls, entity: Entity, block: TextBlock) -> list[Run]:
        return [cls._clip_run_to_entity(run, entity) for run in cls._runs_for_entity(entity, block)]

    @staticmethod
    def _clip_run_to_entity(run: Run, entity: Entity) -> Run:
        if run.bbox is None:
            return run
        start = max(run.text_start, entity.span.start)
        end = min(run.text_end, entity.span.end)
        if start <= run.text_start and end >= run.text_end:
            return run
        run_len = run.text_end - run.text_start
        if run_len <= 0:
            return run
        x0, y0, x1, y1 = run.bbox
        width = x1 - x0
        widths = run.char_widths
        if (
            widths is not None
            and len(widths) == run_len
            and all(math.isfinite(w) and w >= 0 for w in widths)
        ):
            total_advance = sum(widths)
            if total_advance > 0:
                relative_start = start - run.text_start
                relative_end = end - run.text_start
                scale = width / total_advance
                clipped_x0 = x0 + sum(widths[:relative_start]) * scale
                clipped_x1 = x0 + sum(widths[:relative_end]) * scale
                clipped_x0 = max(x0, min(x1, clipped_x0))
                clipped_x1 = max(clipped_x0, min(x1, clipped_x1))
                clipped_bbox = (clipped_x0, y0, clipped_x1, y1)
                return run.model_copy(
                    update={"text_start": start, "text_end": end, "bbox": clipped_bbox}
                )
        clipped_bbox = (
            x0 + width * ((start - run.text_start) / run_len),
            y0,
            x0 + width * ((end - run.text_start) / run_len),
            y1,
        )
        return run.model_copy(update={"text_start": start, "text_end": end, "bbox": clipped_bbox})

    @staticmethod
    def _line_rects(runs: list[Run]) -> list[pymupdf.Rect]:
        rects: list[pymupdf.Rect] = []
        for run in runs:
            if run.bbox is None:
                continue
            rect = pymupdf.Rect(run.bbox)
            for idx, existing in enumerate(rects):
                if abs(existing.y0 - rect.y0) <= 2.0 and abs(existing.y1 - rect.y1) <= 2.0:
                    rects[idx] = existing | rect
                    break
            else:
                rects.append(rect)
        return rects

    @classmethod
    def _line_runs_for_block(cls, block: TextBlock) -> list[list[Run]]:
        lines: list[list[Run]] = []
        for run in block.runs:
            if run.bbox is None:
                continue
            rect = pymupdf.Rect(run.bbox)
            for line in lines:
                line_rect = cls._union_rect(line)
                if abs(line_rect.y0 - rect.y0) <= 2.0 and abs(line_rect.y1 - rect.y1) <= 2.0:
                    line.append(run)
                    break
            else:
                lines.append([run])

        for line in lines:
            line.sort(key=lambda run: (run.text_start, run.text_end))
        lines.sort(key=lambda line: min(run.text_start for run in line))
        return lines

    @staticmethod
    def _union_rect(runs: list[Run]) -> pymupdf.Rect:
        rects = [pymupdf.Rect(run.bbox) for run in runs if run.bbox is not None]
        rect = rects[0]
        for next_rect in rects[1:]:
            rect |= next_rect
        return rect

    @staticmethod
    def _expanded_rect(rect: pymupdf.Rect) -> pymupdf.Rect:
        return pymupdf.Rect(rect.x0 - 0.5, rect.y0 - 1.0, rect.x1 + 0.5, rect.y1 + 1.0)

    @classmethod
    def _insert_line_rewrite(cls, page: pymupdf.Page, rewrite: _PdfLineRewrite) -> None:
        chunks = cls._line_chunks(rewrite)
        if not chunks:
            return

        x = rewrite.rect.x0 + 0.5
        base_fontsizes = [cls._chunk_fontsize(chunk) for chunk in chunks]
        max_fontsize = max(base_fontsizes)
        baseline = rewrite.rect.y0 + 1.0 + max_fontsize
        scale = cls._line_scale(chunks, base_fontsizes, page.rect.x1 - x - 36.0)

        for chunk, base_fontsize in zip(chunks, base_fontsizes, strict=True):
            fontsize = max(1.0, base_fontsize * scale)
            page.insert_text(
                (x, baseline),
                chunk.text,
                fontname=chunk.style.fontname,
                fontsize=fontsize,
            )
            x += pymupdf.get_text_length(
                chunk.text,
                fontname=chunk.style.fontname,
                fontsize=fontsize,
            )

    @classmethod
    def _line_chunks(cls, rewrite: _PdfLineRewrite) -> list[_PdfTextChunk]:
        line_start = min(run.text_start for run in rewrite.runs)
        line_end = max(run.text_end for run in rewrite.runs)
        cursor = line_start
        chunks: list[_PdfTextChunk] = []

        replacements = sorted(rewrite.replacements, key=lambda item: item.start)
        for replacement in replacements:
            if replacement.end <= cursor:
                continue
            if replacement.start < cursor:
                cursor = min(replacement.end, line_end)
                continue

            chunks.extend(cls._original_chunks(rewrite, cursor, replacement.start))
            if replacement.token is not None:
                chunks.append(
                    _PdfTextChunk(
                        replacement.token,
                        cls._style_for_entity(
                            replacement.entity,
                            {rewrite.block.block_id: rewrite.block},
                        ),
                    )
                )
            cursor = replacement.end

        chunks.extend(cls._original_chunks(rewrite, cursor, line_end))
        return cls._coalesce_chunks(chunks)

    @classmethod
    def _original_chunks(
        cls,
        rewrite: _PdfLineRewrite,
        start: int,
        end: int,
    ) -> list[_PdfTextChunk]:
        if start >= end:
            return []

        chunks: list[_PdfTextChunk] = []
        for run in rewrite.runs:
            chunk_start = max(start, run.text_start)
            chunk_end = min(end, run.text_end)
            if chunk_start >= chunk_end:
                continue
            chunks.append(
                _PdfTextChunk(
                    rewrite.block.text[chunk_start:chunk_end],
                    _PdfTextStyle(
                        fontname=cls._base14_fontname(run.font_name, run.font_flags),
                        fontsize=run.font_size,
                    ),
                )
            )
        return chunks

    @staticmethod
    def _coalesce_chunks(chunks: list[_PdfTextChunk]) -> list[_PdfTextChunk]:
        coalesced: list[_PdfTextChunk] = []
        for chunk in chunks:
            if chunk.text == "":
                continue
            if coalesced and coalesced[-1].style == chunk.style:
                previous = coalesced[-1]
                coalesced[-1] = _PdfTextChunk(previous.text + chunk.text, previous.style)
                continue
            coalesced.append(chunk)
        return coalesced

    @classmethod
    def _line_scale(
        cls,
        chunks: list[_PdfTextChunk],
        base_fontsizes: list[float],
        max_width: float,
    ) -> float:
        total_width = sum(
            pymupdf.get_text_length(
                chunk.text,
                fontname=chunk.style.fontname,
                fontsize=fontsize,
            )
            for chunk, fontsize in zip(chunks, base_fontsizes, strict=True)
        )
        if total_width <= 0 or total_width <= max_width:
            return 1.0
        min_scale = 6.0 / max(base_fontsizes)
        return max(min_scale, max_width / total_width)

    @staticmethod
    def _chunk_fontsize(chunk: _PdfTextChunk) -> float:
        return max(1.0, chunk.style.fontsize or 12.0)

    @classmethod
    def _style_for_entity(
        cls,
        entity: Entity,
        blocks_by_id: dict[str, TextBlock],
    ) -> _PdfTextStyle:
        block = blocks_by_id.get(entity.span.block_id)
        if block is None:
            return _PdfTextStyle(fontname="helv", fontsize=None)
        for run in cls._runs_for_entity(entity, block):
            return _PdfTextStyle(
                fontname=cls._base14_fontname(run.font_name, run.font_flags),
                fontsize=run.font_size,
            )
        return _PdfTextStyle(fontname="helv", fontsize=None)

    @staticmethod
    def _base14_fontname(font_name: str | None, font_flags: int | None = None) -> str:
        name = (font_name or "").lower()
        bold = "bold" in name
        italic = "italic" in name or "oblique" in name
        if font_flags is not None:
            bold = bold or bool(font_flags & 16)
            italic = italic or bool(font_flags & 2)

        family = "sans"
        if any(marker in name for marker in _SERIF_FONT_MARKERS):
            family = "serif"
        elif any(marker in name for marker in _MONO_FONT_MARKERS):
            family = "mono"
        return _BASE14_FONTNAMES[(family, bold, italic)]

    @classmethod
    def _replacement_fontsize(
        cls,
        text: str,
        rect: pymupdf.Rect,
        style: _PdfTextStyle,
    ) -> float:
        if style.fontsize is None:
            return cls._fit_fontsize(text, rect)
        return max(1.0, style.fontsize)

    @staticmethod
    def _fit_fontsize(text: str, rect: pymupdf.Rect, max_size: float = 12.0) -> float:
        rect_width = max(rect.x1 - rect.x0, 1.0)
        rect_height = max(rect.y1 - rect.y0, 1.0)
        estimated_width_size = rect_width / max(len(text), 1) / 0.6
        return max(1.0, min(max_size, rect_height * 0.9, estimated_width_size))