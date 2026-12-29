# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Text-layer parser for the experimental PDF Oxide + pikepdf backend."""

from __future__ import annotations

import importlib
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from yoltech.core import pdf_image_rules
from yoltech.core.errors import EncryptedFileError, ParseError
from yoltech.core.models import ParsedDocument, Run, TextBlock, Warning_
from yoltech.core.ocr import runtime as ocr_runtime
from yoltech.core.ocr.rapidocr import RapidOcrPageProcessor
from yoltech.core.parsers.ocr_dedupe import without_existing_text_duplicates
from yoltech.core.pdf_backends.oxide_pdf_images import image_coverages, page_has_vector_content


class PdfOcrPageProcessor(Protocol):
    """Converts one scanned PDF page into OCR-backed text blocks."""

    def parse_page(self, page: Any, page_idx: int) -> list[TextBlock]: ...

    def warnings_for_page(self, page_idx: int) -> list[Warning_]: ...


@dataclass(frozen=True)
class _SpanSummary:
    original_idx: int
    text: str
    bbox: tuple[float, float, float, float]
    font_name: str | None
    font_size: float | None
    char_widths: tuple[float, ...] | None


@dataclass(frozen=True)
class _LineSummary:
    text: str
    spans: tuple[_SpanSummary, ...]
    bbox: tuple[float, float, float, float]


class PdfOxidePikepdfParser:
    """Extract text-layer spans from PDFs using PDF Oxide."""

    def __init__(self, ocr_page_processor: PdfOcrPageProcessor | None = None) -> None:
        self._ocr_page_processor = ocr_page_processor

    def parse(self, path: Path) -> ParsedDocument:
        try:
            PdfDocument = importlib.import_module("pdf_oxide").PdfDocument
        except ImportError as exc:
            raise ParseError("se requiere pdf_oxide para el analizador pdf_oxide_pikepdf") from exc

        try:
            doc = PdfDocument(str(path))
        except Exception as exc:
            raise ParseError(f"{path}: invalid pdf ({exc})") from exc

        authenticate = getattr(doc, "authenticate", None)
        if callable(authenticate):
            try:
                authenticated = bool(authenticate(""))
            except Exception:
                authenticated = False
            if not authenticated:
                close = getattr(doc, "close", None)
                if callable(close):
                    close()
                raise EncryptedFileError(
                    str(path),
                    reason="password-protected pdf (PDF Oxide Mac lab)",
                )

        text_blocks: list[TextBlock] = []
        warnings: list[Warning_] = []
        ocr_runtime_checked = False
        ocr_processor = self._ocr_page_processor
        try:
            page_count = int(doc.page_count)
            vector_pages = page_has_vector_content(path)
            for page_idx in range(page_count):
                page_blocks: list[TextBlock] = []
                if bool(doc.has_text_layer(page_idx)):
                    page_blocks = self._text_blocks_for_page(
                        doc.extract_spans(page_idx),
                        crop_box=self._page_crop_box(doc, page_idx),
                        page_idx=page_idx,
                    )
                coverages = self._safe_image_coverages(doc, page_idx)
                # Mismas reglas que PyMuPDF: OCR solo sin texto real y con imagen de escaneo.
                # El texto residual (número de página, marca) se conserva y se deduplica.
                text_chars = sum(len(block.text) for block in page_blocks)
                residual = bool(page_blocks) and pdf_image_rules.is_residual_text(
                    text_chars, bool(coverages)
                )
                has_real_text = bool(page_blocks) and not residual
                if not has_real_text and pdf_image_rules.is_scan_like(sum(coverages)):
                    if not ocr_runtime_checked:
                        ocr_runtime_info = ocr_runtime.require_rapidocr()
                        ocr_runtime_checked = True
                        if ocr_processor is None:
                            from yoltech.core.pdf_backends.oxide_pikepdf_renderer import (
                                PdfOxidePageRenderer,
                            )

                            ocr_processor = RapidOcrPageProcessor(
                                ocr_runtime_info,
                                renderer=PdfOxidePageRenderer(doc),
                            )
                    if ocr_processor is None:
                        raise ParseError(f"{path}: la extracción de texto por OCR no está disponible")
                    ocr_blocks = self._ocr_blocks_for_page(ocr_processor, page_idx, path)
                    normalized = self._normalize_ocr_blocks(ocr_blocks, doc, page_idx)
                    text_blocks.extend(page_blocks)
                    text_blocks.extend(without_existing_text_duplicates(normalized, page_blocks))
                    warnings.extend(ocr_processor.warnings_for_page(page_idx))
                    continue
                if page_blocks:
                    text_blocks.extend(page_blocks)
                    continue
                if vector_pages is None or (
                    page_idx < len(vector_pages) and vector_pages[page_idx]
                ):
                    warnings.append(self._no_text_page_skipped_warning(page_idx))
        finally:
            close = getattr(doc, "close", None)
            if callable(close):
                close()

        if not text_blocks:
            raise ParseError(f"{path}: el PDF no tiene capa de texto (analizador PDF Oxide)")
        return ParsedDocument(format="pdf", text_blocks=text_blocks, warnings=warnings)

    @staticmethod
    def _safe_image_coverages(doc: Any, page_idx: int) -> list[float]:
        """Cobertura de cada imagen. Si no se puede leer, se asume escaneo (criterio conservador)."""

        try:
            return image_coverages(doc, page_idx)
        except Exception:
            return [1.0]

    def _ocr_blocks_for_page(
        self,
        processor: PdfOcrPageProcessor,
        page_idx: int,
        path: Path,
    ) -> list[TextBlock]:
        blocks = processor.parse_page(None, page_idx)
        if not any(block.text.strip() for block in blocks):
            raise ParseError(f"{path}: el OCR no produjo texto para la página escaneada {page_idx + 1}")
        return blocks

    def _text_blocks_for_page(
        self,
        spans: Iterable[Any],
        *,
        crop_box: tuple[float, float, float, float],
        page_idx: int,
    ) -> list[TextBlock]:
        summaries = [
            summary
            for idx, span in enumerate(spans)
            if (summary := self._span_summary(idx, span, crop_box)) is not None
        ]
        lines = self._group_spans_into_lines(summaries)
        return self._group_lines_into_blocks(lines, page_idx=page_idx)

    @classmethod
    def _normalize_ocr_blocks(
        cls,
        blocks: list[TextBlock],
        doc: Any,
        page_idx: int,
    ) -> list[TextBlock]:
        rotation = cls._page_rotation(doc, page_idx)
        if rotation == 0:
            return blocks
        crop_x0, crop_y0, crop_x1, crop_y1 = cls._page_crop_box(doc, page_idx)
        page_width = abs(crop_x1 - crop_x0)
        page_height = abs(crop_y1 - crop_y0)
        normalized: list[TextBlock] = []
        for block in blocks:
            runs = [
                run.model_copy(
                    update={
                        "bbox": cls._display_bbox_to_unrotated_top_left(
                            run.bbox,
                            page_width=page_width,
                            page_height=page_height,
                            rotation=rotation,
                        )
                    }
                )
                if run.bbox is not None
                else run
                for run in block.runs
            ]
            normalized.append(block.model_copy(update={"runs": runs}))
        return normalized

    @staticmethod
    def _display_bbox_to_unrotated_top_left(
        bbox: tuple[float, float, float, float],
        *,
        page_width: float,
        page_height: float,
        rotation: int,
    ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = bbox
        normalized_rotation = rotation % 360
        if normalized_rotation == 90:
            return (y0, page_height - x1, y1, page_height - x0)
        if normalized_rotation == 180:
            return (
                page_width - x1,
                page_height - y1,
                page_width - x0,
                page_height - y0,
            )
        if normalized_rotation == 270:
            return (page_width - y1, x0, page_width - y0, x1)
        return bbox

    def _span_summary(
        self,
        original_idx: int,
        span: Any,
        crop_box: tuple[float, float, float, float],
    ) -> _SpanSummary | None:
        text = str(getattr(span, "text", ""))
        if not text.strip():
            return None
        return _SpanSummary(
            original_idx=original_idx,
            text=text,
            bbox=self._top_left_bbox(span.bbox, crop_box),
            font_name=self._string_or_none(getattr(span, "font_name", None)),
            font_size=self._float_or_none(getattr(span, "font_size", None)),
            char_widths=self._char_widths_or_none(getattr(span, "char_widths", None), text),
        )

    def _group_spans_into_lines(self, spans: list[_SpanSummary]) -> list[_LineSummary]:
        ordered = sorted(spans, key=lambda span: (span.bbox[1], span.bbox[0], span.original_idx))
        line_groups: list[list[_SpanSummary]] = []
        for span in ordered:
            if line_groups and self._same_visual_line(line_groups[-1][0], span):
                line_groups[-1].append(span)
            else:
                line_groups.append([span])
        lines: list[_LineSummary] = []
        for group in line_groups:
            for segment in self._split_same_line_columns(group):
                lines.append(self._line_summary(segment))
        return lines

    @staticmethod
    def _same_visual_line(left: _SpanSummary, right: _SpanSummary) -> bool:
        left_y0, left_y1 = left.bbox[1], left.bbox[3]
        right_y0, right_y1 = right.bbox[1], right.bbox[3]
        height = max(left_y1 - left_y0, right_y1 - right_y0, 1.0)
        return abs(left_y0 - right_y0) <= max(2.0, height * 0.25)

    def _line_summary(self, spans: list[_SpanSummary]) -> _LineSummary:
        ordered = sorted(spans, key=lambda span: (span.bbox[0], span.original_idx))
        text = "".join(span.text for span in ordered)
        bbox = ordered[0].bbox
        for span in ordered[1:]:
            bbox = self._union_bbox(bbox, span.bbox)
        return _LineSummary(text=text, spans=tuple(ordered), bbox=bbox)

    def _split_same_line_columns(self, spans: list[_SpanSummary]) -> list[list[_SpanSummary]]:
        ordered = sorted(spans, key=lambda span: (span.bbox[0], span.original_idx))
        segments: list[list[_SpanSummary]] = []
        current: list[_SpanSummary] = []
        for span in ordered:
            if current and self._starts_new_column(current[-1], span):
                segments.append(current)
                current = []
            current.append(span)
        if current:
            segments.append(current)
        return segments

    @staticmethod
    def _starts_new_column(previous: _SpanSummary, current: _SpanSummary) -> bool:
        horizontal_gap = current.bbox[0] - previous.bbox[2]
        if horizontal_gap <= 48.0:
            return False
        if previous.text[-1:].isspace() or current.text[:1].isspace():
            return False
        if current.text[:1] in ".,;:)]}":
            return False
        return True

    def _group_lines_into_blocks(
        self,
        lines: list[_LineSummary],
        *,
        page_idx: int,
    ) -> list[TextBlock]:
        blocks: list[TextBlock] = []
        current: list[_LineSummary] = []
        for line in lines:
            if current and not self._continues_block(current[-1], line):
                blocks.append(self._block_from_lines(current, page_idx, len(blocks)))
                current = []
            current.append(line)
        if current:
            blocks.append(self._block_from_lines(current, page_idx, len(blocks)))
        return blocks

    @staticmethod
    def _continues_block(previous: _LineSummary, current: _LineSummary) -> bool:
        vertical_gap = current.bbox[1] - previous.bbox[3]
        if vertical_gap < -2.0:
            return False
        if vertical_gap > 6.25:
            return False
        indent_delta = abs(current.bbox[0] - previous.bbox[0])
        return indent_delta <= 18.0

    def _block_from_lines(
        self,
        lines: list[_LineSummary],
        page_idx: int,
        block_idx: int,
    ) -> TextBlock:
        parts: list[str] = []
        runs: list[Run] = []
        cursor = 0
        for line_idx, line in enumerate(lines):
            if line_idx:
                separator = self._line_separator(parts[-1], line.text)
                if separator:
                    parts.append(separator)
                    cursor += len(separator)
            for span in line.spans:
                start = cursor
                parts.append(span.text)
                cursor += len(span.text)
                runs.append(
                    Run(
                        run_id=len(runs),
                        text_start=start,
                        text_end=cursor,
                        bbox=span.bbox,
                        page=page_idx,
                        font_name=span.font_name,
                        font_size=span.font_size,
                        font_flags=None,
                        char_widths=span.char_widths,
                    )
                )
        text = "".join(parts)
        return TextBlock(
            block_id=f"pdf/page_{page_idx}/oxide_block_{block_idx}",
            text=text,
            runs=runs,
        )

    @staticmethod
    def _line_separator(previous_text: str, current_text: str) -> str:
        if not previous_text or not current_text:
            return ""
        if previous_text[-1].isspace() or current_text[0].isspace():
            return ""
        if previous_text.endswith(("-", "/")):
            return ""
        if current_text[0] in ".,;:)]}":
            return ""
        return " "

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
    def _page_crop_box(doc: Any, page_idx: int) -> tuple[float, float, float, float]:
        try:
            box = doc.page_crop_box(page_idx)
        except Exception:
            box = doc.page_media_box(page_idx)
        if box is None:
            box = doc.page_media_box(page_idx)
        x0, y0, x1, y1 = (float(value) for value in box)
        return (x0, y0, x1, y1)

    @staticmethod
    def _page_rotation(doc: Any, page_idx: int) -> int:
        try:
            return int(doc.page_rotation(page_idx) or 0) % 360
        except Exception:
            return 0

    @staticmethod
    def _top_left_bbox(
        bbox: tuple[float, float, float, float],
        crop_box: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        x, y, width, height = (float(value) for value in bbox)
        crop_x0, _crop_y0, _crop_x1, crop_y1 = crop_box
        return (
            x - crop_x0,
            crop_y1 - y - height,
            x - crop_x0 + width,
            crop_y1 - y,
        )

    @staticmethod
    def _no_text_page_skipped_warning(page_idx: int) -> Warning_:
        return Warning_(
            code="PDF_NO_TEXT_PAGE_SKIPPED",
            message=(
                f"La página {page_idx + 1} del PDF no tiene texto extraíble y se omitió; "
                "el OCR de PDF Oxide no se ejecutó porque no se detectó contenido de imagen en la página."
            ),
            tier="risky",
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
    def _char_widths_or_none(value: Any, text: str) -> tuple[float, ...] | None:
        if value is None:
            return None
        try:
            widths = tuple(float(width) for width in value)
        except (TypeError, ValueError):
            return None
        if len(widths) != len(text):
            return None
        if not widths or any(not math.isfinite(width) or width < 0 for width in widths):
            return None
        if sum(widths) <= 0:
            return None
        return widths
