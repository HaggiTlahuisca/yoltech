# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PdfParser — text-layer PDFs via PyMuPDF (§5)."""

from __future__ import annotations

import contextlib
import io
import math
from pathlib import Path
from typing import Any, Callable, Protocol, cast

import pymupdf

from yoltech.core import pdf_image_rules
from yoltech.core.errors import EncryptedFileError, ParseError
from yoltech.core.models import ParsedDocument, Run, TableCellRef, TextBlock, Warning_
from yoltech.core.ocr import runtime as ocr_runtime
from yoltech.core.ocr.rapidocr import RapidOcrPageProcessor
from yoltech.core.parsers.ocr_dedupe import without_existing_text_duplicates


class PdfOcrPageProcessor(Protocol):
    """Converts one scanned PDF page into OCR-backed text blocks."""

    def parse_page(self, page: Any, page_idx: int) -> list[TextBlock]: ...

    def warnings_for_page(self, page_idx: int) -> list[Warning_]: ...


class PdfParser:
    """Extracts text-layer PDF blocks into pipeline TextBlocks."""


    def __init__(self, ocr_page_processor: PdfOcrPageProcessor | None = None) -> None:
        self._ocr_page_processor = ocr_page_processor

    def parse(self, path: Path) -> ParsedDocument:
        return self.parse_with_progress(path, None)

    def parse_with_progress(
        self,
        path: Path,
        progress_callback: Callable[..., None] | None = None,
    ) -> ParsedDocument:
        try:
            doc = pymupdf.open(str(path))
        except pymupdf.FileDataError as exc:
            raise ParseError(f"{path}: invalid pdf ({exc})") from exc

        if doc.is_encrypted:
            doc.close()
            raise EncryptedFileError(str(path), reason="password-protected pdf (MVP-1.1)")

        text_blocks: list[TextBlock] = []
        warnings: list[Warning_] = []
        ocr_runtime_checked = False
        ocr_runtime_info: ocr_runtime.RapidOcrRuntime | None = None
        ocr_processor = self._ocr_page_processor
        try:
            total_pages = doc.page_count
            for page_idx in range(total_pages):
                page = doc.load_page(page_idx)
                page_blocks = self._text_blocks_for_page(page, page_idx)
                has_real_text = bool(page_blocks) and not self._page_has_only_residual_text(
                    page, page_blocks
                )
                needs_ocr = self._page_needs_ocr(page)
                # El OCR solo se usa en páginas sin texto nativo (escaneadas). Una página con texto
                # propio se lee tal cual aunque tenga una imagen grande, igual que PdfCraft.
                ocr_pending = needs_ocr and not has_real_text
                if ocr_pending:
                    if progress_callback:
                        progress_callback(
                            "ocr",
                            f"Reconocimiento de texto OCR (página {page_idx + 1}/{total_pages})...",
                            page_idx + 1,
                            total_pages,
                        )
                else:
                    if progress_callback:
                        progress_callback(
                            "parse",
                            f"Leyendo página {page_idx + 1}/{total_pages}...",
                            page_idx + 1,
                            total_pages,
                        )

                if ocr_pending:
                    if ocr_processor is None:
                        if not ocr_runtime_checked:
                            ocr_runtime_info = ocr_runtime.require_rapidocr()
                            ocr_runtime_checked = True
                            ocr_processor = RapidOcrPageProcessor(ocr_runtime_info)
                    if ocr_processor is None:
                        raise ParseError(f"{path}: la extracción por OCR no está disponible")
                    ocr_blocks = self._ocr_blocks_for_page(ocr_processor, page, page_idx, path)
                    text_blocks.extend(page_blocks)
                    text_blocks.extend(
                        without_existing_text_duplicates(ocr_blocks, page_blocks)
                    )
                    warnings.extend(ocr_processor.warnings_for_page(page_idx))
                    continue
                if needs_ocr:
                    # Página con texto nativo y una imagen grande (p. ej. fondo o marca de agua):
                    # no se hace OCR. El aviso de imágenes lo emite el escáner de cobertura.
                    text_blocks.extend(page_blocks)
                    continue
                if page_blocks:
                    text_blocks.extend(page_blocks)
                    continue
                if self._page_has_unchecked_non_text_content(page):
                    warnings.append(self._no_text_page_skipped_warning(page_idx))
        finally:
            doc.close()

        if not text_blocks:
            raise ParseError(f"{path}: el PDF no tiene capa de texto (PDF escaneado; el OCR aún no está disponible)")

        return ParsedDocument(format="pdf", text_blocks=text_blocks, warnings=warnings)

    @staticmethod
    def _page_has_only_residual_text(page: Any, blocks: list[TextBlock]) -> bool:
        """Indica si una página con imágenes solo tiene una capa textual insignificante."""
        if not page.get_images(full=True):
            return False
        text = "".join(block.text for block in blocks).strip()
        # Un número de página o un carácter marcador no debe impedir el OCR del escaneo.
        return pdf_image_rules.is_residual_text(len(text), page_has_images=True)

    def _text_blocks_for_page(self, page: Any, page_idx: int) -> list[TextBlock]:
        table_rects, table_groups = self._collect_table_blocks(page, page_idx)
        page_dict = cast(dict[str, Any], page.get_text("rawdict"))
        page_groups: list[tuple[float, list[TextBlock]]] = list(table_groups)
        for block_idx, block in enumerate(page_dict.get("blocks", [])):
            if block.get("type") != 0:
                continue
            if self._block_inside_table(block, table_rects):
                continue
            text, runs = self._block_text_and_runs(block, page_idx)
            if not text.strip():
                continue
            _bx0, by0, _bx1, _by1 = (float(v) for v in block.get("bbox", (0, 0, 0, 0)))
            page_groups.append(
                (
                    by0,
                    [
                        TextBlock(
                            block_id=f"pdf/page_{page_idx}/block_{block_idx}",
                            text=text,
                            runs=runs,
                        )
                    ],
                )
            )
        page_groups.sort(key=lambda item: item[0])
        blocks: list[TextBlock] = []
        for _, group_blocks in page_groups:
            blocks.extend(group_blocks)
        return blocks

    def _ocr_blocks_for_page(
        self,
        processor: PdfOcrPageProcessor,
        page: Any,
        page_idx: int,
        path: Path,
    ) -> list[TextBlock]:
        blocks = processor.parse_page(page, page_idx)
        if not any(block.text.strip() for block in blocks):
            raise ParseError(f"{path}: el OCR no produjo texto para la página escaneada {page_idx + 1}")
        return blocks

    @classmethod
    def _page_needs_ocr(cls, page: Any) -> bool:
        """Identifica páginas probablemente escaneadas por cobertura de imagen.

        Criterio igual al de PdfCraft: una imagen que cubre al menos la mitad de la página.
        Un logo, un escudo o un pie de imagen institucional no basta para activar OCR;
        esas páginas conservan su texto nativo. Si PyMuPDF no puede medir la geometría de
        una imagen, se conserva el comportamiento conservador para no perder texto.
        """
        images = page.get_images(full=True)
        if not images:
            return False
        try:
            page_area = abs(float(page.rect.width) * float(page.rect.height))
            if page_area <= 0:
                return True
            covered_area = 0.0
            for image in images:
                xref = int(image[0])
                for rect in page.get_image_rects(xref):
                    clipped = rect & page.rect
                    covered_area += max(0.0, float(clipped.width) * float(clipped.height))
            return pdf_image_rules.is_scan_like(covered_area / page_area)
        except Exception:
            return True

    @staticmethod
    def _page_has_unchecked_non_text_content(page: Any) -> bool:
        # OCR-1 advierte sobre el mejor esfuerzo en páginas solo vectoriales. Si PyMuPDF no puede
        # exponer dibujos, degradarse al mismo comportamiento que una página en blanco.
        with contextlib.suppress(Exception):
            return bool(page.get_drawings())
        return False

    @staticmethod
    def _no_text_page_skipped_warning(page_idx: int) -> Warning_:
        return Warning_(
            code="PDF_NO_TEXT_PAGE_SKIPPED",
            message=(
                f"La página {page_idx + 1} del PDF no tiene texto extraíble y se omitió; "
                "el OCR para contenido que no sea imagen aún no está implementado."
            ),
            tier="risky",
        )

    @staticmethod
    def _block_text_and_runs(block: dict[str, Any], page_idx: int) -> tuple[str, list[Run]]:
        parts: list[str] = []
        runs: list[Run] = []
        cursor = 0
        run_idx = 0
        pending_line_break = False
        prev_span_bbox: tuple[float, float, float, float] | None = None
        prev_font_size: float | None = None
        for line_idx, line in enumerate(block.get("lines", [])):
            if line_idx > 0 and parts:
                pending_line_break = True
                prev_span_bbox = None
                prev_font_size = None
            for span in line.get("spans", []):
                font_name = PdfParser._string_or_none(span.get("font"))
                font_size = PdfParser._float_or_none(span.get("size"))
                font_flags = PdfParser._int_or_none(span.get("flags"))
                chars = span.get("chars")
                if chars:
                    span_bbox: tuple[float, float, float, float] | None = None
                    span_parts: list[str] = []
                    span_entries: list[tuple[str, tuple[float, float, float, float]]] = []
                    for char in chars:
                        text = str(char.get("c", ""))
                        if text == "":
                            continue
                        span_parts.append(text)
                        char_bbox = PdfParser._bbox_tuple(char.get("bbox", (0, 0, 0, 0)))
                        span_entries.append((text, char_bbox))
                        span_bbox = (
                            char_bbox
                            if span_bbox is None
                            else PdfParser._union_bbox(span_bbox, char_bbox)
                        )
                    if span_parts:
                        span_text = "".join(span_parts)
                        if parts and PdfParser._should_insert_separator(
                            parts[-1],
                            span_text,
                            pending_line_break=pending_line_break,
                            prev_span_bbox=prev_span_bbox,
                            curr_span_bbox=span_bbox,
                            prev_font_size=prev_font_size,
                            curr_font_size=font_size,
                        ):
                            parts.append(" ")
                            cursor += 1
                        pending_line_break = False
                        span_start = cursor
                        parts.append(span_text)
                        cursor += len(span_text)
                        runs.append(
                            Run(
                                run_id=run_idx,
                                text_start=span_start,
                                text_end=cursor,
                                bbox=span_bbox,
                                page=page_idx,
                                font_name=font_name,
                                font_size=font_size,
                                font_flags=font_flags,
                                char_widths=PdfParser._char_widths_from_entries(
                                    span_entries,
                                    span_bbox,
                                ),
                            )
                        )
                        run_idx += 1
                        prev_span_bbox = span_bbox
                        prev_font_size = font_size
                    continue

                text = str(span.get("text", ""))
                if text == "":
                    continue
                span_bbox = PdfParser._bbox_tuple(span.get("bbox", (0, 0, 0, 0)))
                if parts and PdfParser._should_insert_separator(
                    parts[-1],
                    text,
                    pending_line_break=pending_line_break,
                    prev_span_bbox=prev_span_bbox,
                    curr_span_bbox=span_bbox,
                    prev_font_size=prev_font_size,
                    curr_font_size=font_size,
                ):
                    parts.append(" ")
                    cursor += 1
                pending_line_break = False
                parts.append(text)
                runs.append(
                    Run(
                        run_id=run_idx,
                        text_start=cursor,
                        text_end=cursor + len(text),
                        bbox=span_bbox,
                        page=page_idx,
                        font_name=font_name,
                        font_size=font_size,
                        font_flags=font_flags,
                    )
                )
                cursor += len(text)
                run_idx += 1
                prev_span_bbox = span_bbox
                prev_font_size = font_size
        return "".join(parts), runs

    def _collect_table_blocks(
        self,
        page: Any,
        page_idx: int,
    ) -> tuple[
        list[tuple[float, float, float, float]],
        list[tuple[float, list[TextBlock]]],
    ]:
        """Detectar tablas en la página y regresar (rectas, grupos de celdas ordenados).

        Extracción por celda (a través de ``page.get_text("rawdict", clip=cell_rect)``)
        mantiene el texto de cada celda en su propio bloque, necesario para que se pueda obtener la vista previa.
        renderice la cuadrícula de la tabla y que las compensaciones de entidades permanezcan dentro de la celda
        límites. Los fallos de detección se tragan; la página se degrada a
        extracción de bloques simples.

        Cada grupo de tablas está emparejado con su Y superior para que la persona que llama pueda intercalar
        tablas con bloques de páginas que no son tablas por orden de lectura. ``find_tables`` es
        envuelto en ``redirect_stdout`` porque PyMuPDF imprime una línea de aviso
        (``Considere usar el paquete pymupdf_layout...``) para la salida estándar, que
        de lo contrario, se filtra en la salida de cara al usuario de la CLI.
        """
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                finder = page.find_tables()
        except Exception:
            return [], []
        tables = list(getattr(finder, "tables", finder) or [])
        table_rects: list[tuple[float, float, float, float]] = []
        table_groups: list[tuple[float, list[TextBlock]]] = []
        for t_idx, table in enumerate(tables):
            try:
                row_count = int(table.row_count)
                col_count = int(table.col_count)
                table_bbox = self._bbox_tuple(table.bbox)
                rows = list(table.rows)
            except Exception:
                continue
            if row_count <= 0 or col_count <= 0:
                continue
            table_id = f"pdf/page_{page_idx}/table_{t_idx}"
            # Utilice table.rows[r].cells[c] — table.cells se aplana en
            # orden de columna principal, que es fácil de equivocar; iteración por fila
            # is unambiguous.
            cells: list[TextBlock] = []
            for r_idx, row in enumerate(rows):
                for c_idx, cell_bbox in enumerate(row.cells):
                    if cell_bbox is None:
                        continue
                    try:
                        clip = pymupdf.Rect(cell_bbox)
                    except Exception:
                        continue
                    if clip.is_empty:
                        continue
                    cell_dict = cast(dict[str, Any], page.get_text("rawdict", clip=clip))
                    text, runs = self._cell_text_and_runs(cell_dict, page_idx)
                    if not text.strip():
                        continue
                    cells.append(
                        TextBlock(
                            block_id=f"{table_id}/r_{r_idx}/c_{c_idx}",
                            text=text,
                            runs=runs,
                            table=TableCellRef(
                                table_id=table_id,
                                row=r_idx,
                                col=c_idx,
                                row_count=row_count,
                                col_count=col_count,
                            ),
                        )
                    )
            # Solo reclame el bbox de la tabla (que bloquea el texto de la página que no es de la tabla)
            # siendo extraído en esa región) cuando en realidad produjimos células
            # content. If find_tables sees grid lines but every cell extracts
            # vacía (texto vectorial, codificación inusual, celdas de imagen), la página
            # recurre a la extracción simple de bloques en lugar de hacerlo silenciosamente
            # dejando caer el texto de esa región.
            if cells:
                table_rects.append(table_bbox)
                table_groups.append((table_bbox[1], cells))
        return table_rects, table_groups

    def _cell_text_and_runs(
        self, page_dict: dict[str, Any], page_idx: int
    ) -> tuple[str, list[Run]]:
        """Agregue cada bloque de texto en un page_dict recortado en un solo bloque.

        Inserta una nueva línea entre los "bloques" de pymupdf (línea visualmente distinta
        grupos dentro de la celda), por lo que el contenido de la celda de varias líneas sigue siendo legible.
        """
        parts: list[str] = []
        runs: list[Run] = []
        cursor = 0
        run_offset = 0
        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            text, block_runs = self._block_text_and_runs(block, page_idx)
            if not text:
                continue
            if parts:
                parts.append("\n")
                cursor += 1
            parts.append(text)
            for r in block_runs:
                runs.append(
                    Run(
                        run_id=run_offset + r.run_id,
                        text_start=cursor + r.text_start,
                        text_end=cursor + r.text_end,
                        bbox=r.bbox,
                        page=r.page,
                        font_name=r.font_name,
                        font_size=r.font_size,
                        font_flags=r.font_flags,
                        char_widths=r.char_widths,
                    )
                )
            run_offset += len(block_runs)
            cursor += len(text)
        return "".join(parts), runs

    @staticmethod
    def _should_insert_separator(
        previous_text: str,
        current_text: str,
        *,
        pending_line_break: bool,
        prev_span_bbox: tuple[float, float, float, float] | None,
        curr_span_bbox: tuple[float, float, float, float] | None,
        prev_font_size: float | None,
        curr_font_size: float | None,
    ) -> bool:
        if not previous_text or not current_text:
            return False
        if previous_text[-1].isspace() or current_text[0].isspace():
            return False
        if previous_text.endswith(("-", "/")):
            return False
        if current_text[0] in ".,;:)]}":
            return False
        if pending_line_break:
            return True
        if prev_span_bbox is None or curr_span_bbox is None:
            return False
        horizontal_gap = curr_span_bbox[0] - prev_span_bbox[2]
        ref_size = max(prev_font_size or 0.0, curr_font_size or 0.0, 1.0)
        return horizontal_gap >= ref_size * 0.25

    @staticmethod
    def _char_widths_from_entries(
        entries: list[tuple[str, tuple[float, float, float, float]]],
        span_bbox: tuple[float, float, float, float] | None,
    ) -> tuple[float, ...] | None:
        if not entries or span_bbox is None:
            return None
        total_text_len = sum(len(text) for text, _ in entries)
        if total_text_len <= 0:
            return None
        x0, _y0, x1, _y1 = span_bbox
        if x1 <= x0:
            return None

        monotonic_x = all(
            entries[idx + 1][1][0] >= entries[idx][1][0]
            for idx in range(len(entries) - 1)
        )
        widths: list[float] = []
        if monotonic_x:
            for idx, (ch_text, ch_bbox) in enumerate(entries):
                if idx + 1 < len(entries):
                    cell_width = entries[idx + 1][1][0] - ch_bbox[0]
                else:
                    cell_width = x1 - ch_bbox[0]
                per_char = max(0.0, cell_width) / len(ch_text)
                widths.extend([per_char] * len(ch_text))
        else:
            for ch_text, ch_bbox in entries:
                per_char = max(0.0, ch_bbox[2] - ch_bbox[0]) / len(ch_text)
                widths.extend([per_char] * len(ch_text))

        if len(widths) != total_text_len:
            return None
        if any(not math.isfinite(width) or width < 0 for width in widths):
            return None
        if sum(widths) <= 0:
            return None
        return tuple(widths)

    @staticmethod
    def _block_inside_table(
        block: dict[str, Any],
        table_rects: list[tuple[float, float, float, float]],
    ) -> bool:
        try:
            bx0, by0, bx1, by1 = (float(v) for v in block.get("bbox", (0, 0, 0, 0)))
        except Exception:
            return False
        cx = (bx0 + bx1) / 2
        cy = (by0 + by1) / 2
        for tx0, ty0, tx1, ty1 in table_rects:
            if tx0 <= cx <= tx1 and ty0 <= cy <= ty1:
                return True
        return False

    @staticmethod
    def _bbox_tuple(value: Any) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = value
        return (float(x0), float(y0), float(x1), float(y1))

    @staticmethod
    def _union_bbox(
        left: tuple[float, float, float, float],
        right: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        return (
            min(left[0], right[0]),
            min(left[1], right[1]),
            max(left[2], right[2]),
            max(left[3], right[3]),
        )

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value)
        return text or None

    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        if value is None:
            return None
        return float(value)

    @staticmethod
    def _int_or_none(value: Any) -> int | None:
        if value is None:
            return None
        return int(value)