# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Preview route."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import hashlib
from pathlib import Path
import shutil
from types import SimpleNamespace
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
import pymupdf

from yoltech.core.audit.feedback_schema import ManualUnmask, write_feedback_event
from yoltech.core.manual_mask.apply import materialize
from yoltech.core.manual_mask.overrides import ManualOverride
from yoltech.core.pdf_reduce.optimizer import reduce_pdf_file
from yoltech.core.pdf_reduce.presets import config_for_profile, format_bytes_es
from yoltech.core.tokens.canonical import normalize_to_canonical_key
from yoltech.webapp.context import _base_context
from yoltech.webapp.routes import processing_helpers

router = APIRouter()


def _feedback_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()

# Niveles que justifican el ``_warning_banner.html`` amarillo ("El documento contiene
# estructuras sin soporte... El texto dentro de ellas no se verifica para PII").
# banner copy targets risky/unsafe coverage gaps, so showing it for
# Advertencias ``informativas`` como ``LANGUAGE_HINT`` (una señal benigna que
# el paquete RU NER activado) es engañoso: no son compatibles y el
# el texto dentro de ellos ESTÁ marcado. Las advertencias informativas todavía viajan en el
# Carga útil JSON ``warnings_by_tier`` para los clientes que la deseen.
_BANNER_TIERS = {"risky", "unsafe"}


def _build_preview_context(doc_id: str, slot) -> dict:
    """Cree bloques anotados por entidades más una representación yoltd por bloque.

    El lado yoltd se sintetiza a partir de bloques fuente + entidades + mapa de tokens,
    no se lee del archivo de salida. Esto es importante para archivos PDF donde PyMuPDF físicamente
    redacta el contenido: al leer el archivo posterior a la redacción se obtiene un texto entrecortado que
    engaña al abogado sobre lo que enmascararon.
    """
    raw_blocks = slot.parsed.text_blocks if slot.parsed else []
    entities = slot.result.entities if slot.result else []

    # El token que realmente recibió cada entidad. Vuelve al mapa de superficie de abajo cuando un
    # result predates `entity_tokens`.
    entity_tokens = slot.result.entity_tokens if slot.result else []

    # Agrupar entidades por block_id para agrupación O(bloques*entidades) → O(entidades)
    entities_by_block: dict[str, list] = defaultdict(list)
    entity_ids_by_surface: dict[str, str] = {}
    entity_ids_by_token: dict[str, str] = {}
    for idx, entity in enumerate(entities):
        entity_id = f"e{idx}"
        source = "manual" if entity.detector == "manual_override" else "auto"
        token_name = entity_tokens[idx].strip("[]") if idx < len(entity_tokens) else None
        e_ns = SimpleNamespace(
            start=entity.span.start,
            end=entity.span.end,
            entity_id=entity_id,
            text=entity.text,
            type=entity.type,
            source=source,
            token_name=token_name,
        )
        entities_by_block[entity.span.block_id].append(e_ns)
        entity_ids_by_surface.setdefault(entity.text, entity_id)
        if token_name:
            entity_ids_by_token.setdefault(token_name, entity_id)

    original_blocks = [
        SimpleNamespace(
            block_id=block.block_id,
            text=block.text,
            entities=entities_by_block.get(block.block_id, []),
        )
        for block in raw_blocks
    ]

    # Inverse map: surface text → bare token name (e.g. "EMAIL_1"). Only a fallback now:
    # una ortografía puede llevar dos tokens (una máscara manual escrita "Personalizado" al lado del detector
    # `Dirección`), y este mapa mantiene el primero, por lo que el panel mostró `[DIRECCIÓN_1]` donde
    # el archivo contiene `[DATA_1]`. Validado con un contrato jurídico mexicano.
    surface_to_token: dict[str, str] = {}
    for token_name_bracketed, surfaces in slot.result.token_mapping_summary.items():
        inner = token_name_bracketed.strip("[]")
        for surface in surfaces:
            surface_to_token.setdefault(surface, inner)

    def _synthesize_anon_block(block_text: str, block_entities: list) -> str:
        """Reemplace los intervalos de entidades en block_text con sus nombres de token entre corchetes."""
        if not block_entities:
            return block_text
        # El reemplazo de derecha a izquierda conserva las compensaciones de entidades anteriores.
        out = block_text
        for e in sorted(block_entities, key=lambda e: e.start, reverse=True):
            token_name = e.token_name or surface_to_token.get(e.text)
            if not token_name:
                continue
            out = out[: e.start] + f"[{token_name}]" + out[e.end :]
        return out

    yoltd_blocks = [
        _synthesize_anon_block(block.text, block.entities) for block in original_blocks
    ]

    render_items = _group_into_render_items(raw_blocks, original_blocks, yoltd_blocks)

    # Tokens list for hover-tooltip lookup (unchanged behavior).
    tokens = []
    for token_name_bracketed, surfaces in slot.result.token_mapping_summary.items():
        inner = token_name_bracketed.strip("[]")
        # Primero por ficha: dos fichas pueden compartir una superficie y seleccionar por superficie puntiaguda
        # ambos en el mismo lugar del documento.
        entity_id = entity_ids_by_token.get(inner) or next(
            (
                entity_ids_by_surface[surface]
                for surface in surfaces
                if surface in entity_ids_by_surface
            ),
            "",
        )
        tokens.append(
            SimpleNamespace(
                token_name=inner,
                token_id=inner,
                entity_id=entity_id,
                doc_id=doc_id,
                surfaces=surfaces,
            )
        )

    return {
        "original_blocks": original_blocks,
        "yoltd_blocks": yoltd_blocks,
        "render_items": render_items,
        # text_yoltd kept for backward compat (download flow, JSON API)
        "text_yoltd": slot.yoltd_text or _read_text(slot.result.output_path),
        "tokens": tokens,
    }


def _pdf_page_count(path: Path) -> int:
    """Obtiene el número de páginas sin mantener abierto el documento entre peticiones."""
    try:
        document = pymupdf.open(str(path))
    except (OSError, RuntimeError, pymupdf.FileDataError) as exc:
        raise HTTPException(status_code=409, detail="no se pudo abrir el PDF") from exc
    try:
        return document.page_count
    finally:
        document.close()


@router.get("/preview/{doc_id}/pdf-page")
async def pdf_page(request: Request, doc_id: str):
    """Renderiza una página PDF real del original o de la salida descargable."""
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None or slot.result is None or slot.output_path is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    if slot.parsed is None or slot.parsed.format != "pdf":
        raise HTTPException(status_code=409, detail="la vista visual solo está disponible para PDF")

    side = request.query_params.get("side", "source")
    if side not in {"source", "output"}:
        raise HTTPException(status_code=400, detail="lado PDF no válido")
    try:
        page_index = int(request.query_params.get("page", "0"))
        scale = float(request.query_params.get("scale", "1.0"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="página o escala no válidas") from exc
    page_count = _pdf_page_count(slot.input_path)
    if page_index < 0 or page_index >= page_count:
        raise HTTPException(status_code=416, detail="página fuera de rango")
    if not 0.5 <= scale <= 2.5:
        raise HTTPException(status_code=400, detail="escala fuera de rango")

    path = slot.input_path if side == "source" else slot.output_path
    try:
        document = pymupdf.open(str(path))
    except (OSError, RuntimeError, pymupdf.FileDataError) as exc:
        raise HTTPException(status_code=409, detail="no se pudo abrir el PDF solicitado") from exc
    try:
        if page_index >= document.page_count:
            raise HTTPException(status_code=409, detail="el PDF de salida no conserva esa página")
        page = document.load_page(page_index)
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        content = pixmap.tobytes("png")
    finally:
        document.close()
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "no-store"})


def _group_into_render_items(
    raw_blocks: list,
    original_blocks: list,
    yoltd_blocks: list[str],
) -> list[SimpleNamespace]:
    """Contrae una lista de bloques planos en elementos de representación de tabla/párrafo mixto.

    Los bloques adyacentes que comparten una referencia de ``tabla`` se pliegan en una sola tabla
    elemento con una cuadrícula de celdas (row_count x col_count); cada celda tiene su
    bloques internos más los textos yoltd paralelos. Bloques sin mesa
    los metadatos se convierten en elementos de párrafo independientes en el orden del documento.
    """
    items: list[SimpleNamespace] = []
    current_table_id: str | None = None
    current_grid: list[list[SimpleNamespace]] | None = None
    current_shape: tuple[int, int] | None = None

    def _flush_table() -> None:
        nonlocal current_table_id, current_grid, current_shape
        if current_table_id is not None and current_grid is not None and current_shape:
            items.append(
                SimpleNamespace(
                    kind="table",
                    table_id=current_table_id,
                    row_count=current_shape[0],
                    col_count=current_shape[1],
                    rows=current_grid,
                )
            )
        current_table_id = None
        current_grid = None
        current_shape = None

    for raw_block, orig_block, anon_text in zip(
        raw_blocks, original_blocks, yoltd_blocks, strict=True
    ):
        cell_ref = raw_block.table
        if cell_ref is None:
            _flush_table()
            items.append(SimpleNamespace(kind="paragraph", block=orig_block, anon_text=anon_text))
            continue

        if cell_ref.table_id != current_table_id:
            _flush_table()
            current_table_id = cell_ref.table_id
            current_shape = (cell_ref.row_count, cell_ref.col_count)
            current_grid = [
                [SimpleNamespace(blocks=[], anon_texts=[]) for _ in range(cell_ref.col_count)]
                for _ in range(cell_ref.row_count)
            ]

        # current_grid no es Ninguno cuando llegamos aquí: la rama de arriba
        # always assigns it when ``cell_ref.table_id != current_table_id``,
        # y la única otra ruta necesita una tabla coincidente existente. Explícito
        # check (not ``assert``) — python -O strips asserts.
        if current_grid is None:
            raise RuntimeError("table render grid not initialized")
        cell = current_grid[cell_ref.row][cell_ref.col]
        cell.blocks.append(orig_block)
        cell.anon_texts.append(anon_text)

    _flush_table()
    return items


@router.get("/preview/{doc_id}")
async def preview(request: Request, doc_id: str):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    if slot.result is None:
        raise HTTPException(status_code=409, detail="documento no procesado")

    warnings_by_tier: dict[str, list[dict]] = defaultdict(list)
    for warning in slot.result.warnings:
        warnings_by_tier[warning.tier].append(warning.model_dump(mode="json"))

    raw_blocks = slot.parsed.text_blocks if slot.parsed else []
    text_yoltd = slot.yoltd_text or _read_text(slot.result.output_path)
    payload = {
        "doc_id": doc_id,
        "text_blocks_original": [block.model_dump(mode="json") for block in raw_blocks],
        "text_yoltd": text_yoltd,
        "mapping_summary": slot.result.token_mapping_summary,
        "warnings_by_tier": dict(warnings_by_tier),
    }
    is_pdf = slot.parsed is not None and slot.parsed.format == "pdf"
    pdf_page_count = _pdf_page_count(slot.input_path) if is_pdf else 0
    pdf_output_size_human = ""
    pdf_output_version = 0
    if is_pdf and slot.output_path is not None and slot.output_path.exists():
        try:
            st = slot.output_path.stat()
            pdf_output_size_human = format_bytes_es(st.st_size)
            pdf_output_version = int(st.st_mtime_ns)
        except OSError:
            pass
    active_pdf_reduce_profile = state.config.pdf_reduce.profile
    if active_pdf_reduce_profile not in {"screen", "print"}:
        active_pdf_reduce_profile = "print"
    if request.headers.get("HX-Request") == "true":
        warnings = [
            warning
            for tier, items in payload["warnings_by_tier"].items()
            if tier in _BANNER_TIERS
            for warning in items
        ]
        preview_ctx = _build_preview_context(doc_id, slot)
        downloaded = request.query_params.get("downloaded") == "1"
        status = "downloaded" if downloaded else ("warning" if warnings else "done")
        entity_count = len(slot.result.entities)
        manual_count = sum(
            1 for entity in slot.result.entities if entity.detector == "manual_override"
        )
        # La descarga sólo está bloqueada en modo estricto; de lo contrario el botón
        # stays active and just carries a warning indicator + tooltip.
        download_blocked = state.config.strict_mode and slot.result.blocks_download(strict=True)
        return request.app.state.templates.TemplateResponse(
            request,
            "_preview_content.html",
            _base_context(request, state)
            | {
                "doc_id": doc_id,
                "warnings": warnings,
                "language_model_warning": any(
                    warning.get("code") == "LANGUAGE_MODEL_UNAVAILABLE" for warning in warnings
                ),
                "warning_count": len(warnings),
                "download_blocked": download_blocked,
                "filename": slot.input_path.name,
                "status": status,
                "entity_count": entity_count,
                "manual_count": manual_count,
                "is_pdf": is_pdf,
                "pdf_page_count": pdf_page_count,
                "pdf_token": state.token,
                "pdf_output_size_human": pdf_output_size_human,
                "pdf_output_version": pdf_output_version,
                "pdf_reduce_notice": slot.pdf_reduce_notice,
                "pdf_reduce_profile": active_pdf_reduce_profile,
            }
            | preview_ctx,
        )
    return payload


@router.post("/preview/{doc_id}/reduce-pdf")
async def reduce_pdf_preview(request: Request, doc_id: str):
    """Reduce bajo demanda el tamaño del PDF ya testado en la sesión actual."""
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None or slot.result is None or slot.output_path is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    if slot.parsed is None or slot.parsed.format != "pdf":
        raise HTTPException(status_code=409, detail="la reducción solo está disponible para PDF")

    if request.headers.get("content-type", "").startswith("application/json"):
        body = await request.json()
        profile = str(body.get("profile", "print"))
    else:
        form = await request.form()
        profile = str(form.get("profile", "print"))

    if profile not in {"screen", "print"}:
        raise HTTPException(status_code=400, detail="perfil de reducción PDF no válido")

    cfg = config_for_profile(profile, enabled=True)

    def _run_reduce():
        with state.processing_lock:
            source_path = slot.unreduced_output_path
            if source_path is None or not source_path.exists():
                base_copy = slot.output_path.with_name(f"{slot.output_path.stem}.base.pdf")
                shutil.copy2(slot.output_path, base_copy)
                slot.unreduced_output_path = base_copy
                source_path = base_copy
            return reduce_pdf_file(source_path, slot.output_path, config=cfg)

    report = await asyncio.to_thread(_run_reduce)
    slot.result = slot.result.model_copy(update={"pdf_reduce_report": report})
    if report.applied:
        slot.pdf_reduce_notice = (
            f"Tamaño reducido: {format_bytes_es(report.bytes_before)} → "
            f"{format_bytes_es(report.bytes_after)} ({report.saved_percent:.1f}% menor)"
        )
    elif report.reason == "check_failed":
        slot.pdf_reduce_notice = (
            "No se pudo verificar la copia reducida; se conservó el PDF testado sin cambios."
        )
    else:
        slot.pdf_reduce_notice = (
            f"Este PDF ya tiene el menor tamaño posible "
            f"({format_bytes_es(report.bytes_before)}). Se conservó la copia testada sin cambios."
        )

    if request.headers.get("HX-Request") == "true":
        return await preview(request, doc_id)
    return JSONResponse(
        {
            "doc_id": doc_id,
            "profile": profile,
            "notice": slot.pdf_reduce_notice,
            "report": report.model_dump(mode="json"),
        }
    )


def _override_token(override: ManualOverride, state) -> str | None:
    """El token que produce una anulación manual, o Ninguno si la sesión no ha emitido uno.

    Leer del mapa canónico de la sesión, de la misma manera que lo resuelve el pipeline, por lo que el
    La respuesta no puede desviarse de lo que realmente contiene el documento.
    """
    entity = materialize([override])[0]
    return state.core_session.mapping.by_key.get(normalize_to_canonical_key(entity))


@router.post("/preview/{doc_id}/token/{token_name}/unmask")
async def unmask_token(request: Request, doc_id: str, token_name: str):
    """Unmask a token: replace [TOKEN_N] back to its original surface text."""
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None or slot.result is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")

    bracketed = f"[{token_name}]"
    surfaces = slot.result.token_mapping_summary.get(bracketed)
    if not surfaces:
        raise HTTPException(status_code=404, detail="token no encontrado")

    first_surface = surfaces[0]

    # Collect categories before mutating entities
    categories = list({e.type.value for e in slot.result.entities if e.text in surfaces})

    # Mantenga las mutaciones de ranura bajo el bloqueo de sesión; el MVP local es de usuario único,
    # pero htmx aún puede emitir solicitudes superpuestas desde una pestaña del navegador.
    with request.app.state.session_manager._lock:
        # Por TOKEN, no por texto. `excluded_surfaces` reveló todos los lugares con el mismo
        # ortografía, y una ortografía conlleva dos fichas tan pronto como se escribe una máscara manual
        # "Personalizado" se encuentra al lado de la "Dirección" del detector: revelando uno de ellos revelado
        # both, with two different counts shown a moment earlier. Measured.
        slot.excluded_tokens.add(bracketed)
        if bracketed not in state.core_session.mapping.by_token:
            # La sesión no puede resolver este token; no emitió ningún token, por lo que no
            # La segunda ficha comparte la superficie y revelar mediante texto no revela nada.
            # Sin esto, un espacio cuyo resultado no provino del mapeo de esta sesión
            # mantendría silenciosamente el texto enmascarado después de que el usuario pidiera revelarlo.
            slot.excluded_surfaces.update(surfaces)
        # Suelta las máscaras manuales que producen ESTE token. dejándolos en
        # `manual_overrides` hizo que la verificación ya enmascarada de la ventana emergente los leyera como máscaras en
        # fuerza: retiró la oferta y una solicitud no agregó nada, por lo que un nombre al usuario
        # Se le pidió que se ocultara nuevamente y permaneció visible. En cambio, hacer coincidir por superficie arrojaría un
        # Máscara manual del mismo texto que lleva otro token.
        if slot.manual_overrides:
            slot.manual_overrides = [
                override
                for override in slot.manual_overrides
                if _override_token(override, state) != bracketed
            ]

    await processing_helpers.process_slot(request, state, slot)
    if slot.result is None:
        raise HTTPException(status_code=500, detail="falló el procesamiento")

    filtered_summary = dict(slot.result.token_mapping_summary)
    filtered_summary.pop(bracketed, None)
    filtered_counts = dict(slot.result.token_occurrence_counts)
    filtered_counts.pop(bracketed, None)
    slot.result = slot.result.model_copy(
        update={
            "token_mapping_summary": filtered_summary,
            "token_occurrence_counts": filtered_counts,
        }
    )
    slot.yoltd_text = (slot.yoltd_text or "").replace(bracketed, first_surface)

    try:
        write_feedback_event(
            ManualUnmask(
                event="manual_unmask",
                timestamp=datetime.now(UTC),
                token_type_unmask_reason=categories[0] if categories else "unknown",
                context_hash=_feedback_hash(first_surface),
            )
        )
    except (OSError, ValueError, TypeError):
        # La auditoría es secundaria al resultado que el usuario solicitó.
        pass

    # Return refreshed preview
    return await preview(request, doc_id)


@router.get("/preview/{doc_id}/token/{token_name}/sources")
async def token_sources(request: Request, doc_id: str, token_name: str):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    if slot is None or slot.result is None:
        raise HTTPException(status_code=404, detail="documento no encontrado")
    variants = slot.result.token_source_variants(token_name)
    return request.app.state.templates.TemplateResponse(
        request,
        "_tooltip_sources.html",
        _base_context(request, state)
        | {"variants": variants, "token_name": token_name, "doc_id": doc_id},
    )


def _read_text(output_path: str) -> str:
    try:
        return Path(output_path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
