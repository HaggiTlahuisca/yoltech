# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Writer for the experimental PDF Oxide + pikepdf backend."""

from __future__ import annotations

import importlib
import time
import uuid
from pathlib import Path
from typing import Any

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument, Run, TextBlock

_ReplacementOverlay = tuple[int, tuple[float, float, float, float], str]


class PdfOxidePikepdfWriter:
    """Destructively redacts bbox-backed PDF entities with PDF Oxide."""

    output_suffix = ".pdf"

    def __init__(self) -> None:
        self.last_timings: dict[str, float] = {}

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
        black_box: bool = False,
    ) -> None:
        # Este backend experimental solo implementa cuadro negro; ``black_box`` se acepta
        # para mantener la misma firma que ``PdfWriter``.
        self.last_timings = {
            "redact_ms": 0.0,
            "save_ms": 0.0,
            "pikepdf_backstop_ms": 0.0,
            "token_overlay_ms": 0.0,
        }
        blocks_by_id = {block.block_id: block for block in parsed.text_blocks}
        staged_output = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.tmp")
        redaction_bboxes: list[tuple[int, tuple[float, float, float, float]]] = []
        overlays: list[_ReplacementOverlay] = []
        for entity, token in mapping.items():
            entity_bboxes = self._rects_for_entity(entity, blocks_by_id)
            redaction_bboxes.extend(entity_bboxes)
            if entity_bboxes:
                page_idx, bbox = entity_bboxes[0]
                overlays.append((page_idx, bbox, token))

        try:
            PdfDocument = importlib.import_module("pdf_oxide").PdfDocument
        except ImportError as exc:
            raise WriteError("se requiere pdf_oxide para el escritor pdf_oxide_pikepdf") from exc

        try:
            doc = PdfDocument(str(input_path))
        except Exception as exc:
            raise WriteError(f"no se pudo abrir {input_path}: {exc}") from exc

        try:
            pdf_space_overlays: list[_ReplacementOverlay] = []
            redaction_started = time.perf_counter()
            for page_idx, bbox in redaction_bboxes:
                crop_box = self._page_crop_box(doc, page_idx)
                rect = self._top_left_bbox_to_pdf_rect(bbox, crop_box=crop_box)
                for candidate in self._candidate_pdf_rects(doc, page_idx, rect):
                    doc.add_redaction(page_idx, candidate, fill=(1, 1, 1))
            for page_idx, bbox, token in overlays:
                crop_box = self._page_crop_box(doc, page_idx)
                rect = self._top_left_bbox_to_pdf_rect(bbox, crop_box=crop_box)
                pdf_space_overlays.append((page_idx, rect, token))

            if redaction_bboxes:
                doc.apply_redactions_destructive()
            self.last_timings["redact_ms"] = round(
                (time.perf_counter() - redaction_started) * 1000,
                3,
            )
            save_started = time.perf_counter()
            doc.sanitize_document()
            doc.save(str(staged_output), compress=True, garbage_collect=True)
            self.last_timings["save_ms"] = round(
                (time.perf_counter() - save_started) * 1000,
                3,
            )
        except WriteError:
            staged_output.unlink(missing_ok=True)
            raise
        except Exception as exc:
            staged_output.unlink(missing_ok=True)
            raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc
        finally:
            close = getattr(doc, "close", None)
            if callable(close):
                close()

        try:
            backstop_started = time.perf_counter()
            self._apply_pikepdf_backstop(staged_output)
            self.last_timings["pikepdf_backstop_ms"] = round(
                (time.perf_counter() - backstop_started) * 1000,
                3,
            )
            self._apply_code_black_boxes(staged_output)
            overlay_started = time.perf_counter()
            self._paint_replacement_tokens(staged_output, pdf_space_overlays)
            self.last_timings["token_overlay_ms"] = round(
                (time.perf_counter() - overlay_started) * 1000,
                3,
            )
            staged_output.replace(output_path)
        except WriteError:
            staged_output.unlink(missing_ok=True)
            raise
        except OSError as exc:
            staged_output.unlink(missing_ok=True)
            raise WriteError(f"no se pudo publicar {output_path}: {exc}") from exc

    @classmethod
    def _rects_for_entity(
        cls,
        entity: Entity,
        blocks_by_id: dict[str, TextBlock],
    ) -> list[tuple[int, tuple[float, float, float, float]]]:
        page_idx = cls._page_for_entity(entity, blocks_by_id)
        if page_idx is None:
            raise WriteError(
                f"falta la página PDF for entity span {entity.span.block_id}"
                f"[{entity.span.start}:{entity.span.end}]"
            )

        if entity.span.bbox is not None:
            return [(page_idx, entity.span.bbox)]

        block = blocks_by_id.get(entity.span.block_id)
        if block is None:
            raise WriteError(f"falta el bloque de texto PDF del tramo de la entidad {entity.span.block_id!r}")

        runs = cls._runs_for_entity(entity, block)
        if not runs:
            raise WriteError(
                f"missing PDF geometry for entity span {entity.span.block_id}"
                f"[{entity.span.start}:{entity.span.end}]"
            )

        return [
            (page_idx, cls._bbox_for_entity_overlap(entity, run))
            for run in runs
            if run.bbox is not None
        ]

    @staticmethod
    def _runs_for_entity(entity: Entity, block: TextBlock) -> list[Run]:
        return [
            run
            for run in block.runs
            if run.bbox is not None
            and run.text_start < entity.span.end
            and entity.span.start < run.text_end
        ]

    @staticmethod
    def _bbox_for_entity_overlap(
        entity: Entity,
        run: Run,
    ) -> tuple[float, float, float, float]:
        if run.bbox is None:
            raise WriteError("no se puede recortar un tramo PDF sin caja delimitadora")
        overlap_start = max(entity.span.start, run.text_start)
        overlap_end = min(entity.span.end, run.text_end)
        if overlap_start <= run.text_start and overlap_end >= run.text_end:
            return run.bbox

        widths = run.char_widths
        expected_width_count = run.text_end - run.text_start
        if widths is None or len(widths) != expected_width_count:
            return run.bbox

        relative_start = overlap_start - run.text_start
        relative_end = overlap_end - run.text_start
        total_advance = sum(widths)
        if total_advance <= 0:
            return run.bbox

        x0, y0, x1, y1 = run.bbox
        scale = (x1 - x0) / total_advance
        clipped_x0 = x0 + sum(widths[:relative_start]) * scale
        clipped_x1 = x0 + sum(widths[:relative_end]) * scale
        # Keep the rectangle inside the entity's advance cells. PDF Oxide
        # treats a boundary-touch as an intersection and expands its glyph
        # hit-test slightly, so a half-point inset avoids erasing adjacent
        # punctuation while its destructive redaction still covers the glyph.
        clipped_width = max(clipped_x1 - clipped_x0, 0.0)
        inset = min(0.5, clipped_width * 0.1)
        return (
            max(x0, clipped_x0 + inset),
            y0,
            min(x1, clipped_x1 - inset),
            y1,
        )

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

    @staticmethod
    def _page_from_block_id(block_id: str) -> int | None:
        if not block_id.startswith("pdf/page_"):
            return None
        try:
            page_part = block_id.split("/", 2)[1]
            return int(page_part.removeprefix("page_"))
        except (IndexError, ValueError):
            return None

    @staticmethod
    def _top_left_bbox_to_pdf_rect(
        bbox: tuple[float, float, float, float],
        *,
        crop_box: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = bbox
        crop_x0, _crop_y0, _crop_x1, crop_y1 = crop_box
        return (x0 + crop_x0, crop_y1 - y1, x1 + crop_x0, crop_y1 - y0)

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

    @classmethod
    def _candidate_pdf_rects(
        cls,
        doc: Any,
        page_idx: int,
        rect: tuple[float, float, float, float],
    ) -> list[tuple[float, float, float, float]]:
        del cls, doc, page_idx
        # PDF Oxide accepts page-space rectangles on rotated pages directly.
        # Adding a width/height-swapped fallback over-redacts adjacent glyphs.
        return [rect]

    @staticmethod
    def _apply_code_black_boxes(path: Path) -> None:
        """Cubre con cuadro negro los códigos QR y de barras de cada página, sin etiqueta."""
        import logging
        import pymupdf

        from yoltech.core.barcodes import find_code_boxes_in_page, mark_barcode_scan_failed

        tmp_path = path.with_suffix(path.suffix + ".codes.tmp")
        try:
            doc = pymupdf.open(str(path))
        except Exception as exc:
            raise WriteError(f"no se pudo abrir {path} para cubrir códigos: {exc}") from exc
        try:
            changed = False
            for page in doc:
                try:
                    rects = find_code_boxes_in_page(page)
                except Exception:  # noqa: BLE001 - el QR no debe impedir publicar el PDF
                    mark_barcode_scan_failed()
                    logging.getLogger(__name__).exception(
                        "No se pudo revisar códigos en una página PDF; se continúa sin cubrirlos."
                    )
                    continue
                if not rects:
                    continue
                for rect in rects:
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                page.apply_redactions()
                changed = True
            if changed:
                doc.save(str(tmp_path), garbage=4, clean=True)
        except Exception as exc:
            raise WriteError(f"no se pudieron cubrir los códigos en {path}: {exc}") from exc
        finally:
            doc.close()
        if changed:
            tmp_path.replace(path)
        elif tmp_path.exists():
            tmp_path.unlink()

    @staticmethod
    def _apply_pikepdf_backstop(path: Path) -> None:
        try:
            from yoltech.core.pdf_backends.oxide_pikepdf_cleanup import (
                apply_pikepdf_cleanup,
            )

            apply_pikepdf_cleanup(path)
        except ImportError as exc:
            raise WriteError("se requiere pikepdf para el escritor pdf_oxide_pikepdf") from exc
        except Exception as exc:
            raise WriteError(f"no se pudo aplicar el respaldo de pikepdf a {path}: {exc}") from exc

    @classmethod
    def _paint_replacement_tokens(cls, path: Path, overlays: list[_ReplacementOverlay]) -> None:
        if not overlays:
            return
        try:
            pikepdf = importlib.import_module("pikepdf")
        except ImportError as exc:
            raise WriteError("se requiere pikepdf para el escritor pdf_oxide_pikepdf") from exc

        tmp_path = path.with_suffix(path.suffix + ".tokens.tmp")
        try:
            with pikepdf.open(path) as pdf:
                font = pdf.make_indirect(
                    pikepdf.Dictionary(
                        {
                            "/Type": pikepdf.Name("/Font"),
                            "/Subtype": pikepdf.Name("/Type1"),
                            "/BaseFont": pikepdf.Name("/Helvetica"),
                            "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
                        }
                    )
                )
                for page_idx, rect, token in overlays:
                    try:
                        page = pdf.pages[page_idx]
                    except IndexError as exc:
                        raise WriteError(f"falta la página PDF {page_idx} for token overlay") from exc
                    font_name = page.add_resource(
                        font,
                        pikepdf.Name("/Font"),
                        pikepdf.Name("/FYoltech"),
                        replace_existing=True,
                    )
                    page.contents_add(cls._replacement_token_stream(font_name, rect, token))
                pdf.save(tmp_path)
            tmp_path.replace(path)
        except WriteError:
            if tmp_path.exists():
                tmp_path.unlink()
            raise
        except Exception as exc:
            if tmp_path.exists():
                tmp_path.unlink()
            raise WriteError(f"no se pudieron pintar los tokens de reemplazo en {path}: {exc}") from exc

    @classmethod
    def _replacement_token_stream(
        cls,
        font_name: Any,
        rect: tuple[float, float, float, float],
        token: str,
    ) -> bytes:
        x0, y0, _x1, y1 = rect
        fontsize = cls._replacement_fontsize(token, rect)
        baseline = y0 + max(1.0, min(fontsize, (y1 - y0) - 1.0))
        token_hex = token.encode("latin-1", errors="replace").hex().upper()
        return (
            "q\n"
            "BT\n"
            f"{font_name} {fontsize:.3f} Tf\n"
            "0 0 0 rg\n"
            f"1 0 0 1 {x0 + 0.5:.3f} {baseline:.3f} Tm\n"
            f"<{token_hex}> Tj\n"
            "ET\n"
            "Q\n"
        ).encode("ascii")

    @staticmethod
    def _replacement_fontsize(
        token: str,
        rect: tuple[float, float, float, float],
        max_size: float = 12.0,
    ) -> float:
        x0, y0, x1, y1 = rect
        rect_width = max(x1 - x0, 1.0)
        rect_height = max(y1 - y0, 1.0)
        estimated_width_size = rect_width / max(len(token), 1) / 0.6
        return max(1.0, min(max_size, rect_height * 0.8, estimated_width_size))
