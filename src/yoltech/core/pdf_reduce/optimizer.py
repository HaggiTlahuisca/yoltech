# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Orquestador de reducción post-testado de PDF con verificación y guardado atómico."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from pathlib import Path

import pymupdf

from yoltech.core.models import PdfReduceConfig, PdfReduceReport
from yoltech.core.pdf_reduce.cleanup import clean_document_structure
from yoltech.core.pdf_reduce.fragments import merge_image_fragments
from yoltech.core.pdf_reduce.images import optimize_document_images
from yoltech.core.pdf_reduce.measurements import measure_document_images

ProgressFn = Callable[[str, str], None]


def reduce_pdf_bytes(
    pdf_bytes: bytes,
    *,
    config: PdfReduceConfig,
    progress_callback: ProgressFn | None = None,
) -> tuple[bytes, PdfReduceReport]:
    """Optimiza un PDF ya testado en memoria y devuelve ``(bytes_finales, reporte)``.

    Invariantes de seguridad:
    - Nunca muta el PDF original en disco.
    - Si ``config.only_keep_if_smaller`` está activo y el candidato no pesa menos en bytes,
      descarta el candidato y devuelve ``pdf_bytes`` intactos.
    - Antes de aceptar la copia reducida, verifica reapertura, conteo exacto de páginas
      y renderizado ligero de comprobación (``verify_reduced_copy``).
    """
    bytes_before = len(pdf_bytes)
    if bytes_before == 0:
        return pdf_bytes, PdfReduceReport(
            applied=False,
            reason="no_op",
            bytes_before=0,
            bytes_after=0,
            saved_bytes=0,
            saved_percent=0.0,
        )

    def _notify(stage: str, msg: str) -> None:
        if progress_callback is not None:
            try:
                progress_callback(stage, msg)
            except Exception:
                pass

    _notify("reading", "Leyendo copia testada del PDF...")
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        return pdf_bytes, PdfReduceReport(
            applied=False,
            reason="check_failed",
            bytes_before=bytes_before,
            bytes_after=bytes_before,
            saved_bytes=0,
            saved_percent=0.0,
        )

    try:
        if doc.needs_pass or doc.page_count <= 0:
            return pdf_bytes, PdfReduceReport(
                applied=False,
                reason="no_op",
                bytes_before=bytes_before,
                bytes_after=bytes_before,
                saved_bytes=0,
                saved_percent=0.0,
            )

        expected_pages = doc.page_count
        fragments_merged = 0

        if config.merge_fragments:
            _notify("fragments", "Uniendo fragmentos de imágenes escaneadas...")
            fragments_merged = merge_image_fragments(doc)

        _notify("images", "Analizando y optimizando imágenes del PDF...")
        measurements, smask_ref_counts = measure_document_images(doc)
        img_stats = optimize_document_images(doc, measurements, smask_ref_counts, config)

        _notify("cleanup", "Limpiando objetos no utilizados y comprimiendo flujos...")
        objects_cleaned = clean_document_structure(doc, config)

        _notify("writing", "Empaquetando y deduplicando recursos del PDF...")
        candidate_bytes = doc.tobytes(
            garbage=4,
            clean=True,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            use_objstms=1 if config.object_streams else 0,
        )
    except Exception:
        return pdf_bytes, PdfReduceReport(
            applied=False,
            reason="check_failed",
            bytes_before=bytes_before,
            bytes_after=bytes_before,
            saved_bytes=0,
            saved_percent=0.0,
        )
    finally:
        doc.close()

    bytes_after = len(candidate_bytes)
    if config.only_keep_if_smaller and bytes_after >= bytes_before:
        return pdf_bytes, PdfReduceReport(
            applied=False,
            reason="not_smaller",
            bytes_before=bytes_before,
            bytes_after=bytes_before,
            saved_bytes=0,
            saved_percent=0.0,
            fragments_merged=fragments_merged,
            images_inspected=img_stats.inspected,
            images_resampled=img_stats.resampled,
            images_recompressed=img_stats.recompressed,
            images_skipped_budget=img_stats.skipped_budget,
            objects_cleaned=objects_cleaned,
        )

    _notify("verifying", "Verificando integridad y páginas del PDF reducido...")
    if not verify_reduced_copy(candidate_bytes, expected_pages=expected_pages):
        return pdf_bytes, PdfReduceReport(
            applied=False,
            reason="check_failed",
            bytes_before=bytes_before,
            bytes_after=bytes_before,
            saved_bytes=0,
            saved_percent=0.0,
            fragments_merged=fragments_merged,
            images_inspected=img_stats.inspected,
            images_resampled=img_stats.resampled,
            images_recompressed=img_stats.recompressed,
            images_skipped_budget=img_stats.skipped_budget,
            objects_cleaned=objects_cleaned,
        )

    saved_bytes = bytes_before - bytes_after
    saved_percent = round((saved_bytes / bytes_before) * 100.0, 1) if bytes_before > 0 else 0.0

    return candidate_bytes, PdfReduceReport(
        applied=True,
        reason=None,
        bytes_before=bytes_before,
        bytes_after=bytes_after,
        saved_bytes=saved_bytes,
        saved_percent=saved_percent,
        fragments_merged=fragments_merged,
        images_inspected=img_stats.inspected,
        images_resampled=img_stats.resampled,
        images_recompressed=img_stats.recompressed,
        images_skipped_budget=img_stats.skipped_budget,
        objects_cleaned=objects_cleaned,
    )


def verify_reduced_copy(candidate_bytes: bytes, *, expected_pages: int) -> bool:
    """Verifica que el PDF reducido se reabre, conserva todas sus páginas y renderiza sin error."""
    if not candidate_bytes or expected_pages <= 0:
        return False
    try:
        reopened = pymupdf.open(stream=candidate_bytes, filetype="pdf")
    except Exception:
        return False
    try:
        if reopened.page_count != expected_pages:
            return False
        for idx in range(expected_pages):
            reopened.load_page(idx)
        # Comprobación ligera de renderizado en primera y última página.
        reopened.load_page(0).get_pixmap(dpi=36)
        if expected_pages > 1:
            reopened.load_page(expected_pages - 1).get_pixmap(dpi=36)
        return True
    except Exception:
        return False
    finally:
        reopened.close()


def reduce_pdf_file(
    input_path: Path,
    output_path: Path,
    *,
    config: PdfReduceConfig,
    progress_callback: ProgressFn | None = None,
) -> PdfReduceReport:
    """Lee un PDF testado desde disco, aplica reducción y escribe atómicamente la salida."""
    source_bytes = input_path.read_bytes()
    final_bytes, report = reduce_pdf_bytes(
        source_bytes,
        config=config,
        progress_callback=progress_callback,
    )

    same_path = input_path.resolve() == output_path.resolve()
    if report.applied or not same_path:
        _atomic_write_bytes(output_path, final_bytes)

    return report


def _atomic_write_bytes(target_path: Path, payload: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", dir=target_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    finally:
        tmp_path.unlink(missing_ok=True)
