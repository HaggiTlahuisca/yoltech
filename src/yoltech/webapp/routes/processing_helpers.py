# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Shared processing helpers for webapp routes."""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import cast

from fastapi import Request

from yoltech.core.errors import YoltechError, UnsupportedFormatError
from yoltech.core.audit.crash_log import write_processing_event
from yoltech.core.models import ParsedDocument, ProcessingResult
from yoltech.core.parsers._plain_text import PlainTextFormat
from yoltech.core.parsers.docx_parser import DocxParser
from yoltech.core.parsers.format_detection import Format, detect_format
from yoltech.core.parsers.html_parser import HtmlParser
from yoltech.core.parsers.plain_text_parser import PlainTextParser
from yoltech.core.parsers.rtf_parser import RtfParser
from yoltech.core.parsers.xlsx_parser import XlsxParser
from yoltech.core.pdf_backends import resolve_pdf_backend
from yoltech.core.pdf_reduce.presets import format_bytes_es
from yoltech.core.pipeline import process_document
from yoltech.core.writers.output_paths import default_output_path, writer_for_format
from yoltech.webapp.session_manager import DocumentSlot, SessionState


def parse_document(input_path: Path) -> ParsedDocument:
    fmt = detect_format(input_path)
    if fmt == "docx":
        return DocxParser().parse(input_path)
    if fmt == "xlsx":
        return XlsxParser().parse(input_path)
    if fmt == "pdf":
        return resolve_pdf_backend().create_parser().parse(input_path)
    if fmt in {"txt", "md", "csv"}:
        return PlainTextParser(cast(PlainTextFormat, fmt)).parse(input_path)
    if fmt == "html":
        return HtmlParser().parse(input_path)
    if fmt == "rtf":
        return RtfParser().parse(input_path)
    raise UnsupportedFormatError(f"{input_path}: formato no compatible {fmt!r}")


def try_parse(input_path: Path) -> ParsedDocument | None:
    try:
        return parse_document(input_path)
    except (YoltechError, OSError, ValueError):
        return None


async def process_slot(
    request: Request,
    state: SessionState,
    slot: DocumentSlot,
) -> ProcessingResult:
    output_path = output_path_for_upload(
        slot.input_path,
        format_=slot.parsed.format if slot.parsed is not None else None,
    )

    # La configuración con la que COMENZÓ el documento. ``_start_processing_task`` lo captura antes
    # the worker thread exists; the fallback covers the direct callers (a manual-mask
    # volver a procesar en una ranura que nunca pasó por la ruta de la tarea) y mantiene la instantánea
    # por lo que cada reprocesamiento posterior del mismo documento concuerda con el primero.
    if slot.config is None:
        slot.config = state.config.model_copy(deep=True)
    config = slot.config

    def _process_locked() -> ProcessingResult:
        # Serialize per-session processing: documents in one session share
        # ``state.core_session`` (token counters + mapping dicts) whose mutation
        # en ``TokenManager.assign`` es una lectura-modificación-escritura no atómica. Tenencia
        # el bloqueo solo alrededor de esta llamada de bloqueo evita las cargas simultáneas de
        # carreras en estado de token compartido (plan 007). La cerradura se adquiere por DENTRO
        # el hilo de trabajo, nunca a través de una espera.
        with state.processing_lock:
            # Nunca el ``state.config`` en vivo. Los establecedores de configuración lo mutan en su lugar.
            # en ``SessionManager._lock``, que NO es este bloqueo, por lo que se puede alternar desde un
            # Segunda pestaña utilizada para cambiar la detección a mitad de un documento: la
            # detectors read ``context["config"]`` one after another, so some blocks were
            # enmascarados y algunos no, y un documento que comenzaba con ``mask_amounts``
            # Podríamos terminar con las figuras visibles. Medido: volteando la bandera
            # mitad de la detección dejó legibles "USD 10,000" en una ejecución que comenzó con
            # masking enabled.
            #
            # ``strict_mode`` viaja en la misma instantánea: mismo defecto, más leve
            # consecuencia, y es más fácil mantener cierta una regla para ambos que dos.
            #
            # ALCANCE, por lo que la promesa no se lee más ampliamente de lo que es: la instantánea cubre
            # sólo la CONFIGURACIÓN. La HABILITACIÓN del detector todavía se lee en vivo desde el compartido
            # ``app.state.detector_registry`` en la línea siguiente, por lo que se desactiva un detector
            # desde una segunda pestaña todavía afecta a un documento que ya se está ejecutando. Eso es
            # comportamiento preexistente de un registro de todo el proceso, se aplica a todos
            # detector por igual en lugar de cantidades, y dando al registro una
            # La vida útil por documento cambiaría el comportamiento de todos ellos (fuera de alcance).
            # aquí a propósito. Registrado bajo Limitaciones conocidas en CHANGELOG.
            def _progress_cb(stage_id: str, desc: str = "", current: int | float | None = None, total: int | float | None = None, count: int = 0) -> None:
                slot.update_progress(
                    stage_id,
                    task_description=desc,
                    current=current,
                    total=total,
                    entity_count=count,
                )

            def _parsed_cb(parsed: ParsedDocument) -> None:
                # El pipeline es la única ruta de análisis del documento. Conservamos
                # exactamente el ParsedDocument que ya produjo para que preview y las
                # acciones posteriores no vuelvan a leer el archivo.
                slot.parsed = parsed

            return process_document(
                file_path=slot.input_path,
                session=state.core_session,
                config=config,
                output_path=output_path,
                detectors=request.app.state.detector_registry,
                manual_overrides=slot.manual_overrides,
                excluded_surfaces=slot.excluded_surfaces,
                excluded_tokens=slot.excluded_tokens,
                require_language_models=bool(
                    getattr(request.app.state, "require_language_models", False)
                ),
                progress_callback=_progress_cb,
                parsed_callback=_parsed_cb,
            )

    try:
        result = await asyncio.to_thread(_process_locked)
    except Exception:
        write_processing_event(
            session_id=state.session_id,
            document_format=slot.parsed.format if slot.parsed is not None else None,
            entity_count=0,
            warning_codes=[],
            success=False,
        )
        raise
    write_processing_event(
        session_id=state.session_id,
        document_format=result.metrics.get("format") if isinstance(result.metrics, dict) else None,
        entity_count=len(result.entities),
        warning_codes=[warning.code for warning in result.warnings],
        success=True,
    )
    slot.result = result
    slot.output_path = Path(result.output_path)
    slot.pdf_reduce_notice = None
    slot.unreduced_output_path = None
    if slot.parsed is not None and slot.parsed.format == "pdf":
        if result.pdf_reduce_report is not None:
            rep = result.pdf_reduce_report
            if rep.applied:
                slot.pdf_reduce_notice = (
                    f"Tamaño reducido: {format_bytes_es(rep.bytes_before)} → "
                    f"{format_bytes_es(rep.bytes_after)} ({rep.saved_percent:.1f}% menor)"
                )
            elif rep.reason == "not_smaller":
                slot.pdf_reduce_notice = (
                    f"Este PDF ya tiene el menor tamaño posible "
                    f"({format_bytes_es(rep.bytes_before)}). Se conservó la copia testada sin cambios."
                )
        elif slot.output_path.exists():
            base_copy = slot.output_path.with_name(f"{slot.output_path.stem}.base.pdf")
            await asyncio.to_thread(shutil.copy2, slot.output_path, base_copy)
            slot.unreduced_output_path = base_copy
    slot.yoltd_text = await asyncio.to_thread(read_preview_text, slot.output_path)
    slot.status = "preview"
    return result


def output_path_for_upload(input_path: Path, *, format_: Format | None = None) -> Path:
    if format_ is not None:
        writer = writer_for_format(format_, input_path.suffix)
        return input_path.with_name(f"{input_path.stem}_yoltech_testado{writer.output_suffix}")
    return default_output_path(input_path)


def read_preview_text(output_path: Path | None) -> str:
    if output_path is None or not output_path.exists():
        return ""
    try:
        return output_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        parsed = try_parse(output_path)
        if parsed is None:
            return ""
        return "\n".join(block.text for block in parsed.text_blocks)
