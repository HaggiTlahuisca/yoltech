# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Upload routes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse

from yoltech.webapp.context import _base_context
from yoltech.webapp.routes import process as process_route
from yoltech.webapp.stages import STAGES, skipped_stage_ids_for_path

router = APIRouter()
_SUPPORTED_SUFFIXES = {
    ".docx",
    ".xlsx",
    ".pdf",
    ".txt",
    ".md",
    ".csv",
    ".html",
    ".htm",
    ".rtf",
}
_DEFAULT_MAX_UPLOAD_MB = 100


def _wants_html(request: Request) -> bool:
    """Devuelve True si la solicitud espera una respuesta HTML (htmx o formulario de navegador)."""
    if request.headers.get("HX-Request") == "true":
        return True
    accept = request.headers.get("Accept", "")
    return "text/html" in accept


@router.get("/", response_class=HTMLResponse)
async def upload_page(request: Request):
    state = request.app.state.session_manager.current()
    manager = getattr(request.app.state, "mac_model_manager", None)
    show_model_onboarding = (
        bool(getattr(request.app.state, "mac_app", False))
        and manager is not None
        and not manager.has_installed_model()
        and not bool(getattr(request.app.state, "model_onboarding_dismissed", False))
    )
    return request.app.state.templates.TemplateResponse(
        request,
        "upload.html",
        _base_context(request, state) | {"show_model_onboarding": show_model_onboarding},
    )


@router.post("/upload")
async def upload_file(request: Request, file: Annotated[UploadFile, File()]):
    filename = _safe_filename(file.filename)
    suffix = _suffix(filename)
    if suffix not in _SUPPORTED_SUFFIXES:
        if _wants_html(request):
            state = request.app.state.session_manager.current()
            if suffix:
                ext = suffix.lstrip(".")
            elif "." in filename:
                ext = filename.rsplit(".", 1)[-1].lower()
            else:
                ext = filename
            ctx = _base_context(request, state) | {
                "error": {
                    "category": "format",
                    "code": "UNSUPPORTED_FORMAT",
                    "extra": f"ext=.{ext}",
                }
            }
            return request.app.state.templates.TemplateResponse(request, "upload.html", ctx)
        raise HTTPException(status_code=400, detail="tipo de archivo no soportado")

    manager = request.app.state.session_manager
    upload_dir = manager.upload_dir.resolve()
    session_dir = (upload_dir / manager.current().session_id).resolve()
    if not session_dir.is_relative_to(upload_dir):
        raise HTTPException(status_code=400, detail="nombre de archivo no válido")
    session_dir.mkdir(parents=True, exist_ok=True)
    target = (session_dir / filename).resolve()
    if not target.is_relative_to(session_dir):
        raise HTTPException(status_code=400, detail="nombre de archivo no válido")

    max_bytes = _max_upload_bytes()
    total = 0
    try:
        with target.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=413, detail="archivo demasiado grande")
                handle.write(chunk)
    except HTTPException:
        target.unlink(missing_ok=True)
        raise

    slot = manager.new_doc_slot(target)
    if request.headers.get("HX-Request") == "true":
        state = manager.current()
        # El análisis no arranca aquí: primero se abre Configuración y el botón
        # "Cerrar y analizar" llama a POST /process/{id}/start.
        return request.app.state.templates.TemplateResponse(
            request,
            "_processing.html",
            _base_context(request, state)
            | {
                "doc_id": slot.doc_id,
                "filename": filename,
                "size_human": process_route._size_human(total),
                "stages": STAGES,
                "skipped_stage_ids": skipped_stage_ids_for_path(slot.input_path),
                "start_on_load": True,
            },
        )
    return {"doc_id": slot.doc_id, "filename": filename}


def _safe_filename(filename: str | None) -> str:
    name = Path((filename or "").replace("\\", "/")).name
    if not name or name in {".", ".."}:
        raise HTTPException(status_code=400, detail="nombre de archivo no válido")
    return name


def _max_upload_bytes() -> int:
    raw_value = os.environ.get("YOLTECH_MAX_UPLOAD_MB", str(_DEFAULT_MAX_UPLOAD_MB))
    try:
        megabytes = int(raw_value)
    except ValueError:
        megabytes = _DEFAULT_MAX_UPLOAD_MB
    return max(0, megabytes) * 1024 * 1024


def _suffix(filename: str | None) -> str:
    if not filename or "." not in filename:
        return ""
    return "." + filename.rsplit(".", 1)[1].lower()
