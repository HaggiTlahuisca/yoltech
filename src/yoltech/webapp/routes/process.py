# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""SSE processing route."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from html import escape
from threading import Thread

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sse_starlette.sse import EventSourceResponse

logger = logging.getLogger("yoltech.process")

from yoltech.core.errors import (
    YoltechError,
    EncryptedFileError,
    OcrUnavailableError,
    ParseError,
    UnsupportedFormatError,
)
from yoltech.webapp.context import _base_context
from yoltech.webapp.routes import processing_helpers
from yoltech.webapp.stages import STAGES, render_event, skipped_stage_ids_for_path

router = APIRouter()

# Tiempo dedicado a cada transición de etapa visible durante la transmisión SSE. Módulo-
# nivel para que las pruebas puedan parchearlo para mantener el tiempo de ejecución de la prueba rápido, y así los dos
# pacing loops below share one source of truth.
STAGE_DELAY = 0.20

# Límite superior (en iteraciones de ``STAGE_DELAY``) durante cuánto tiempo dura el SSE
# El generador esperará a que el estado de la ranura pase de "pendiente".
# 50 * 0,20s = 10s. Generoso a propósito: cuando la página tarda en disparar su
# ``hx-trigger="load"`` POST to ``/process/{id}/start`` (htmx event-order
# carrera, limitación de pestañas del navegador), mayúsculas más cortas utilizadas para aparecer como un falso
# ``x failed`` banner — see ``test_process_sse_does_not_emit_failed_when_start_is_slow``.
_PENDING_WAIT_ITERATIONS = 3000


def _size_human(num_bytes: int) -> str:
    """Return a human-readable file size string."""
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _start_processing_task(request: Request, state, slot) -> None:
    # Haga una instantánea de la configuración AQUÍ, no dentro del trabajador. Este es el momento en que el documento
    # "comienza", y es el único punto en el que ambos puntos de entrada (`/proceso/{id}/start` y
    # el inicio automático al cargar) compartir. Tomarlo más tarde, después del análisis o después
    # acquiring ``processing_lock`` — let a document that was already under way adopt a
    # cambio de configuración realizado mientras se analiza o se pone en cola, lo que contradice la promesa de que
    # a setting affects only documents started afterwards.
    slot.config = state.config.model_copy(deep=True)
    thread = Thread(
        target=_run_processing_thread,
        args=(request, state, slot),
        daemon=True,
    )
    slot.processing_task = thread
    thread.start()


def _run_processing_thread(request: Request, state, slot) -> None:
    try:
        asyncio.run(_run_processing(request, state, slot))
    except Exception as exc:
        logger.exception("Error en hilo de procesamiento para %s", slot.input_path.name)
        slot.error = _public_error_message(exc)
        _store_error_category(slot, exc)
        slot.status = "error"


@router.get("/processing/{doc_id}", response_class=HTMLResponse)
async def processing_page(request: Request, doc_id: str):
    state = request.app.state.session_manager.current()
    if doc_id not in state.documents:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    slot = state.documents[doc_id]
    filename = slot.input_path.name
    try:
        file_size = slot.input_path.stat().st_size
    except OSError:
        file_size = 0
    pdf_reduce_enabled = (
        slot.config.pdf_reduce.enabled
        if slot.config is not None
        else state.config.pdf_reduce.enabled
    )
    return request.app.state.templates.TemplateResponse(
        request,
        "processing.html",
        _base_context(request, state)
        | {
            "doc_id": doc_id,
            "filename": filename,
            "size_human": _size_human(file_size),
            "stages": STAGES,
            "skipped_stage_ids": skipped_stage_ids_for_path(
                slot.input_path, pdf_reduce_enabled=pdf_reduce_enabled
            ),
            "start_on_load": True,
        },
    )


async def _run_processing(request: Request, state, slot) -> None:
    try:
        slot.status = "processing"
        slot.error = None
        await processing_helpers.process_slot(request, state, slot)
    except Exception as exc:
        logger.exception("Error durante el procesamiento del documento %s", slot.input_path.name)
        slot.error = _public_error_message(exc)
        _store_error_category(slot, exc)
        slot.status = "error"


@router.post("/process/{doc_id}/start")
async def start_process_doc(request: Request, doc_id: str):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    if slot.status == "processing":
        return {"status": "processing"}
    if slot.status != "preview":
        slot.status = "processing"
        slot.error = None
        slot.error_category = None
        slot.error_code = None
        slot.trace_id = None
        _start_processing_task(request, state, slot)
    return {"status": slot.status}


@router.get("/process/{doc_id}")
async def process_doc(request: Request, doc_id: str):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    is_sse = "text/event-stream" in request.headers.get("accept", "")
    if slot.status not in {"processing", "preview", "error"} and not is_sse:
        raise HTTPException(status_code=409, detail="el procesamiento no ha comenzado")

    def _stage_event(
        active_id: str,
        entity_count: int = 0,
        current: int | float | None = None,
        total: int | float | None = None,
        task_description: str = "",
        skipped_ids: set[str] | None = None,
    ) -> dict[str, str]:
        html = render_event(
            active_id=active_id,
            entity_count=entity_count,
            current=current,
            total=total,
            task_description=task_description,
            skipped_ids=skipped_ids or (),
        )
        return {"event": "stage", "data": html}

    async def events() -> AsyncIterator[dict[str, str]]:
        from yoltech.webapp.routes import process as _self

        for _ in range(_self._PENDING_WAIT_ITERATIONS):
            if slot.status in {"processing", "preview", "error"}:
                break
            await asyncio.sleep(_self.STAGE_DELAY)

        if slot.status == "pending":
            return

        pdf_reduce_enabled = (
            slot.config.pdf_reduce.enabled
            if slot.config is not None
            else state.config.pdf_reduce.enabled
        )
        skipped_stage_ids = skipped_stage_ids_for_path(
            slot.input_path, pdf_reduce_enabled=pdf_reduce_enabled
        )

        if slot.progress_state:
            ps = slot.progress_state
            yield _stage_event(
                active_id=ps.stage_id,
                entity_count=ps.entity_count,
                current=ps.current,
                total=ps.total,
                task_description=ps.task_description,
                skipped_ids=skipped_stage_ids,
            )

        while slot.status == "processing":
            pending_events = slot.pop_progress_events()
            for ps in pending_events:
                yield _stage_event(
                    active_id=ps.stage_id,
                    entity_count=ps.entity_count,
                    current=ps.current,
                    total=ps.total,
                    task_description=ps.task_description,
                    skipped_ids=skipped_stage_ids,
                )
            await asyncio.sleep(0.05)

        for ps in slot.pop_progress_events():
            yield _stage_event(
                active_id=ps.stage_id,
                entity_count=ps.entity_count,
                current=ps.current,
                total=ps.total,
                task_description=ps.task_description,
                skipped_ids=skipped_stage_ids,
            )

        if slot.status == "preview":
            entity_count = len(slot.result.entities) if slot.result else 0
            final_stage = "reduce_pdf" if "reduce_pdf" not in skipped_stage_ids else "write"
            yield _stage_event(
                active_id=final_stage,
                entity_count=entity_count,
                current=1,
                total=1,
                task_description="",
                skipped_ids=skipped_stage_ids,
            )
            yield {"event": "done", "data": doc_id}
            return

        yield _html_event(
            "failed",
            slot.error or "Processing failed.",
            token=state.token,
            mac_app=bool(getattr(request.app.state, "mac_app", False)),
        )

    return EventSourceResponse(events())


@router.get("/process/{doc_id}/completion", response_class=HTMLResponse)
async def process_completion(request: Request, doc_id: str):
    """Recover the UI when WebKit misses the terminal SSE event."""

    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    if slot.status in {"pending", "processing"}:
        return HTMLResponse("", status_code=204)
    if slot.status == "preview":
        from yoltech.webapp.routes import preview as preview_route

        return await preview_route.preview(request, doc_id)
    if slot.status == "error":
        event = _html_event(
            "failed",
            slot.error or "Processing failed.",
            token=state.token,
            mac_app=bool(getattr(request.app.state, "mac_app", False)),
        )
        return request.app.state.templates.TemplateResponse(
            request,
            "_processing_error_content.html",
            {
                "session_token": state.token,
                # _html_event escapa al mensaje público, al token y a las etiquetas.
                "error_html": event["data"],
            },
        )
    return HTMLResponse("", status_code=204)


def _store_error_category(slot, exc: Exception) -> None:
    """Clasifique la excepción y almacene la categoría + trace_id en la ranura."""
    msg = str(exc).lower()
    if _is_error_type(exc, EncryptedFileError) or any(
        k in msg for k in ("password", "encrypted", "decrypt")
    ):
        slot.error_category = "password"
        slot.error_code = "OPEN_FAILED"
        slot.trace_id = None
    else:
        slot.error_category = "crash"
        slot.error_code = "INTERNAL_ERROR"
        slot.trace_id = uuid.uuid4().hex[:8]


def _html_event(
    name: str,
    message: str,
    *,
    token: str = "",
    mac_app: bool = False,
) -> dict[str, str]:
    from yoltech.webapp.i18n import t

    safe = escape(message[:300])
    safe_token = escape(token)
    title = escape(t("processing.error.title"))
    hint_key = "processing.error.hint_mac" if mac_app else "processing.error.hint"
    hint = escape(t(hint_key))
    button_label = escape(t("processing.error.restart"))
    log_action = ""
    if mac_app:
        log_label = escape(t("processing.error.open_log"))
        log_action = f'<a class="btn" href="yoltech://open-log">{log_label}</a>'
    html = (
        '<div class="error-block">'
        '<div style="display:flex;gap:10px"><span style="font-size:18px">✕</span>'
        '<div style="flex:1">'
        f'<div class="title">{title}</div>'
        f"<div>{safe}</div>"
        f'<div class="hint">{hint}</div>'
        '<div class="action-bar" style="margin-top:12px">'
        '<span class="grow"></span>'
        f"{log_action}"
        f'<button class="btn primary" hx-post="/session/reset?t={safe_token}" '
        'hx-target="#workspace" hx-swap="innerHTML">'
        f"{button_label}"
        "</button>"
        "</div>"
        "</div></div></div>"
    )
    return {"event": name, "data": html}


def _public_error_message(exc: Exception) -> str:
    import traceback

    try:
        traceback.print_exc()
    except Exception:
        pass

    if _is_error_type(exc, OcrUnavailableError):
        return (
            "El PDF contiene páginas escaneadas, pero el motor de OCR no está "
            "disponible en esta instalación. Reinstale la aplicación para "
            "restaurar el motor de reconocimiento de texto y vuelva a intentarlo."
        )
    if _is_error_type(exc, ParseError) and "no tiene capa de texto" in str(exc):
        return "El PDF no contiene capa de texto ejecutable; los PDF escaneados requieren OCR."
    if _is_error_type(exc, ParseError) and "la extracción de texto por OCR no está disponible" in str(exc):
        return (
            "El soporte para extracción por OCR en archivos PDF escaneados no está disponible en esta versión."
        )
    if _is_error_type(exc, EncryptedFileError):
        return "El archivo está protegido con contraseña o cifrado y no se puede procesar."
    if _is_error_type(exc, UnsupportedFormatError):
        return "El tipo o formato de archivo no es compatible."
    if _is_error_type(exc, YoltechError):
        return str(exc) or "Error al procesar el documento."
    if _is_error_type(exc, ValueError):
        return "Error de formato o de valores en los datos del documento (ValueError). Verifique la integridad del archivo e intente de nuevo."
    return f"Ocurrió un error inesperado al procesar el archivo ({type(exc).__name__}). Verifique la integridad del archivo e intente de nuevo."


def _is_error_type(exc: Exception, expected: type[Exception]) -> bool:
    return isinstance(exc, expected) or type(exc).__name__ == expected.__name__
