# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Apply manual-mask overrides through the local webapp."""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from pydantic import BaseModel

from yoltech.core.audit.feedback_schema import ManualMaskAdded, write_feedback_event
from yoltech.core.manual_mask.occurrences import (
    MAX_OCCURRENCES,
    bulk_is_supported,
    bulk_targets,
    masked_spans,
    pending_targets,
)
from yoltech.core.manual_mask.overrides import ManualOverride, override_span
from yoltech.webapp.i18n import current_lang
from yoltech.webapp.routes import process as process_route, processing_helpers

router = APIRouter()


def _feedback_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


class ApplyOverridesPayload(BaseModel):
    overrides: list[ManualOverride]


@router.post("/apply-overrides/{doc_id}")
async def apply_overrides(request: Request, doc_id: str, payload: ApplyOverridesPayload):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")

    slot.manual_overrides = payload.overrides
    slot.status = "processing"
    slot.error = None
    try:
        slot.parsed = await asyncio.to_thread(processing_helpers.parse_document, slot.input_path)
        result = await processing_helpers.process_slot(request, state, slot)
    except Exception as exc:
        slot.status = "error"
        slot.error = process_route._public_error_message(exc)
        raise HTTPException(status_code=500, detail="falló el procesamiento") from exc

    return {
        "status": slot.status,
        "entities": len(result.entities),
        "text_yoltd": slot.yoltd_text,
        "mapping_summary": result.token_mapping_summary,
    }


# ---------------------------------------------------------------------------
# Heuristic type-guesser for manual mask selection
# ---------------------------------------------------------------------------

_GUESS_PATTERNS = [
    (re.compile(r"\d[\d\s.,]*\s*[₽$€]"), "Amount"),
    (re.compile(r"^\S+@\S+\.\S+$"), "Email"),
    (re.compile(r"^\d{10}$|^\d{12}$"), "DocNumber"),
    (re.compile(r"^\+?[\d\s()\-]{6,}$"), "Phone"),
    (re.compile(r"^\d{1,2}[./]\d{1,2}[./]\d{2,4}$"), "Date"),
]


class ManualMaskGuessRequest(BaseModel):
    text: str


@router.post("/preview/{doc_id}/manual-mask/guess")
async def guess_type(request: Request, doc_id: str, payload: ManualMaskGuessRequest):
    """Return a heuristic token-type guess without putting selected text in URLs."""
    state = request.app.state.session_manager.current()
    if doc_id not in state.documents:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    t = payload.text.strip()
    for pat, ty in _GUESS_PATTERNS:
        if pat.search(t):
            return {"type": ty}
    return {"type": "Custom"}


class ManualMaskPopupRequest(BaseModel):
    suggested_type: str
    start: int
    end: int
    doc_id: str
    block_id: str


@router.post("/preview/manual-mask/popup")
async def manual_mask_popup(request: Request, payload: ManualMaskPopupRequest):
    """Render the selection popup fragment for the given suggested type."""
    state = request.app.state.session_manager.current()
    # Cuántos lugares aparece el mismo texto, por lo que la ventana emergente puede ofrecer enmascararlos
    # todos y decir cuántos son. Contado con la MISMA función que aplica
    # them, so the number cannot describe something other than what happens.
    occurrence_count = 0
    masked_count = 0
    slot = state.documents.get(payload.doc_id)
    if slot is not None and slot.parsed is not None and bulk_is_supported(slot.parsed):
        try:
            # La MISMA lista sobre la que actuará la ruta de aplicación, por lo que el número mostrado no puede
            # describir algo más. Fuera del bucle de eventos: el conteo utilizado para materializarse
            # cada partido en línea y una selección corta común asignada por segundos.
            targets = await asyncio.to_thread(
                bulk_targets,
                slot.parsed,
                payload.block_id,
                payload.start,
                payload.end,
                payload.suggested_type,
            )
        except ValueError:
            targets = []
        occurrence_count = len(targets)
        if occurrence_count >= MAX_OCCURRENCES:
            # Demasiados para indicar un número confiable; la opción se retiene en lugar de
            # que lo que se muestra con un recuento que significa "al menos".
            occurrence_count = 0
        else:
            # Lo que ya está oculto: el funcionamiento de los detectores, así como las máscaras manuales anteriores.
            # Las máscaras manuales se acumulan en el documento, por lo que ofrecerlas nuevamente leídas como
            # casilla de verificación que había dejado de funcionar; y el nombre de una ciudad que los detectores habían enmascarado
            # en tres de cuatro plazas se ofrecieron cuatro plazas gratuitas.
            _, masked_count = pending_targets(
                targets,
                masked_spans(slot.result.entities if slot.result else None, slot.manual_overrides),
            )
    return request.app.state.templates.TemplateResponse(
        request,
        "_sel_popup.html",
        {
            "suggested_type": payload.suggested_type,
            "start": payload.start,
            "end": payload.end,
            "doc_id": payload.doc_id,
            "block_id": payload.block_id,
            "occurrence_count": occurrence_count,
            "masked_count": masked_count,
            "pending_count": max(occurrence_count - masked_count, 0),
            "token": state.token,
            "current_lang": current_lang(),
        },
    )


class ManualMaskApplyRequest(BaseModel):
    block_id: str
    start: int
    end: int
    token_type: str


@router.post("/preview/{doc_id}/manual-mask")
async def apply_manual_mask(
    request: Request,
    doc_id: str,
    block_id: Annotated[str, Form()],
    start: Annotated[int, Form()],
    end: Annotated[int, Form()],
    token_type: Annotated[str, Form()],
    all_occurrences: Annotated[str | None, Form()] = None,
):
    """Create ManualOverride(s) from pane offsets, re-run pipeline, return preview.

    With *all_occurrences* set, one override is created per place the selected text
    appears rather than for the selection alone. This is the explicit form of what
    tech-spec §1669 refuses to do implicitly: the user asked for it and was shown
    the count first.
    """
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")

    # Asegurarnos de que tenemos un documento analizado para derivar las coordenadas del bloque.
    if slot.parsed is None:
        slot.parsed = await asyncio.to_thread(processing_helpers.parse_document, slot.input_path)

    try:
        occurrences = bulk_targets(slot.parsed, block_id, start, end, token_type)
        if not occurrences:
            raise HTTPException(status_code=422, detail="selección vacía")
        if all_occurrences:
            if not bulk_is_supported(slot.parsed):
                raise HTTPException(
                    status_code=422,
                    detail="enmascarar todas las apariciones no está disponible para este documento",
                )
            if len(occurrences) >= MAX_OCCURRENCES:
                raise HTTPException(status_code=422, detail="demasiadas apariciones para enmascarar a la vez")
            # Sólo los lugares que aún no están ocultos — la misma regla vino el conde
            # de, por lo que el número mostrado y el número cambiado no pueden estar en desacuerdo.
            wanted, _ = pending_targets(
                occurrences,
                masked_spans(slot.result.entities if slot.result else None, slot.manual_overrides),
            )
        else:
            # Sólo la selección, con sus coordenadas recortadas. Una única máscara explícita es
            # honrado incluso cuando algo ya está enmascarado: el usuario señaló eso
            # lugar y eligió un tipo, que es también la forma en que se vuelve a escribir un lugar.
            wanted = [next(o for o in occurrences if o.block_id == block_id)]
        targets = [(o.block_id, o.start, o.end) for o in wanted]
        new_overrides = [
            ManualOverride.from_block_offset(
                slot.parsed,
                block_id=target_block,
                start=target_start,
                end=target_end,
                token_type=token_type,
            )
            for target_block, target_start, target_end in targets
        ]
    except (ValueError, IndexError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not new_overrides:
        # Cada ocurrencia ya está oculta, por lo que la acción masiva no tiene nada que agregar.
        # Re-running the pipeline would rebuild the identical output.
        from yoltech.webapp.routes.preview import preview

        return await preview(request, doc_id)

    with request.app.state.session_manager._lock:
        # Se REEMPLAZA una máscara manual en el mismo lugar, no se agrega: lo último explícito
        # la elección gana y volver a presentar la solicitud no puede hacer crecer la lista con duplicados.
        replaced = {span for span in (override_span(o) for o in new_overrides) if span is not None}
        kept = [
            override
            for override in slot.manual_overrides or []
            if override_span(override) not in replaced
        ]
        slot.manual_overrides = kept + new_overrides
        # `excluded_surfaces` se deja deliberadamente como está. Una máscara explícita supera a una
        # desenmascarar antes, y la tubería respeta eso al eximir las anulaciones manuales de
        # the exclusion. Deleting the surface here instead revived the DETECTOR everywhere:
        # después de revelar un nombre que la herramienta había enmascarado, enmascarar UN lugar los enmascaró a todos
        # nuevamente, lo que sea que diga la casilla de verificación. Reportado de una prueba manual.
        slot.status = "processing"
        slot.error = None
    try:
        slot.parsed = await asyncio.to_thread(processing_helpers.parse_document, slot.input_path)
        await processing_helpers.process_slot(request, state, slot)
    except Exception as exc:
        slot.status = "error"
        slot.error = process_route._public_error_message(exc)
        raise HTTPException(status_code=500, detail="falló el procesamiento") from exc

    try:
        selected = next(
            (block.text[start:end] for block in slot.parsed.text_blocks if block.block_id == block_id),
            "",
        )
        write_feedback_event(
            ManualMaskAdded(
                event="manual_mask_added",
                timestamp=datetime.now(UTC),
                document_format=slot.parsed.format if slot.parsed else None,
                language_hint="es-MX",
                token_type_chosen_by_user=token_type,
                context_hash=_feedback_hash(selected),
            )
        )
    except (OSError, ValueError, TypeError):
        # La auditoría no debe impedir que el usuario conserve su resultado procesado.
        pass

    from yoltech.webapp.routes.preview import preview

    return await preview(request, doc_id)
