# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Rutas para la interfaz de usuario de descarga del modelo de idioma opcional (modal de configuración).

Envoltorios HTTP delgados alrededor de :mod:`yoltech.webapp.language_models`: una POST para
iniciar una instalación independiente (regresa inmediatamente con una fila de autosondeo) y una
OBTÉN esas encuestas htmx para actualizar la fila. Todo el trabajo de descarga/instalación ocurre en un
trabajador independiente: estos controladores nunca bloquean una descarga de red.

La lógica de vista (cuál de instalado / en ejecución / falló / hecho-reinicio /
disponible para mostrar) se contrae en una sola cadena ``ui_state`` mediante
:func:`yoltech.webapp.language_models.row_view` — la fuente compartida utilizada por
ambas rutas y el bucle modal de configuración, por lo que la plantilla permanece
luz lógica.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from yoltech.mac_app.bundled_models import ModelInstallError
from yoltech.webapp.context import mac_model_status
from yoltech.webapp.language_models import (
    CATALOG,
    available_languages,
    cancel_install,
    read_status,
    row_view,
    start_install,
)

router = APIRouter()


def _row_for(request: Request, code: str) -> dict:
    """Cree la vista de una sola fila para el ``código`` del estado local actual."""

    manager = getattr(request.app.state, "mac_model_manager", None)
    if bool(getattr(request.app.state, "mac_app", False)) and manager is not None:
        try:
            return manager.row(code)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="idioma desconocido") from exc
    for lang in available_languages():
        if lang["code"] == code:
            return row_view(lang, read_status(code))
    # Unreachable: callers validate ``code`` against CATALOG first.
    raise HTTPException(status_code=404, detail="idioma desconocido")


def _render_row(request: Request, code: str) -> HTMLResponse:
    state = request.app.state.session_manager.current()
    row = _row_for(request, code)
    headers = None
    if row.get("installed"):
        headers = {"HX-Trigger": "yoltech:model-installed, yoltech:models-changed"}
    elif row.get("ui_state") in {"running", "cancelling"}:
        headers = {"HX-Trigger": "yoltech:models-changed"}
    return request.app.state.templates.TemplateResponse(
        request,
        "_language_row.html",
        {"lang": row, "token": state.token},
        headers=headers,
    )


def _render_model_status(request: Request) -> HTMLResponse:
    state = request.app.state.session_manager.current()
    _mac_manager(request)
    return request.app.state.templates.TemplateResponse(
        request,
        "_model_status.html",
        {
            "model_status": mac_model_status(request),
            "session_token": state.token,
        },
    )


def _mac_manager(request: Request):
    if not bool(getattr(request.app.state, "mac_app", False)):
        raise HTTPException(status_code=404, detail="no encontrado")
    manager = getattr(request.app.state, "mac_model_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="administrador de modelos no disponible")
    return manager


@router.get("/settings/languages/onboarding", response_class=HTMLResponse)
async def language_onboarding(request: Request) -> HTMLResponse:
    manager = _mac_manager(request)
    if manager.has_installed_model() or bool(
        getattr(request.app.state, "model_onboarding_dismissed", False)
    ):
        return HTMLResponse("")
    state = request.app.state.session_manager.current()
    return request.app.state.templates.TemplateResponse(
        request,
        "_modal_model_onboarding.html",
        {"languages": manager.rows(), "token": state.token},
    )


@router.get("/settings/languages/modal", response_class=HTMLResponse)
async def language_models_modal(request: Request) -> HTMLResponse:
    manager = _mac_manager(request)
    state = request.app.state.session_manager.current()
    return request.app.state.templates.TemplateResponse(
        request,
        "_modal_language_models.html",
        {"languages": manager.rows(), "token": state.token},
    )


@router.get("/settings/languages/status", response_class=HTMLResponse)
async def language_models_status(request: Request) -> HTMLResponse:
    return _render_model_status(request)


@router.post("/settings/languages/onboarding/basic", response_class=HTMLResponse)
async def continue_without_language_model(request: Request) -> HTMLResponse:
    _mac_manager(request)
    request.app.state.model_onboarding_dismissed = True
    return HTMLResponse("")


@router.post("/settings/languages/{code}/download", response_class=HTMLResponse)
async def download_language(request: Request, code: str):
    if bool(getattr(request.app.state, "mac_app", False)):
        manager = _mac_manager(request)
        try:
            manager.start(code)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="idioma desconocido") from exc
        except ModelInstallError as exc:
            raise HTTPException(status_code=409, detail="hay una operación de modelo en curso") from exc
        return _render_row(request, code)
    if code not in CATALOG:
        raise HTTPException(status_code=404, detail="idioma desconocido")
    try:
        start_install(code)
    except ValueError as exc:  # defensive: CATALOG check above already guards
        raise HTTPException(status_code=404, detail="idioma desconocido") from exc
    return _render_row(request, code)


@router.get("/settings/languages/{code}/status", response_class=HTMLResponse)
async def language_status(request: Request, code: str):
    if not bool(getattr(request.app.state, "mac_app", False)) and code not in CATALOG:
        raise HTTPException(status_code=404, detail="idioma desconocido")
    return _render_row(request, code)


@router.post("/settings/languages/{code}/cancel", response_class=HTMLResponse)
async def cancel_language_download(request: Request, code: str):
    if not bool(getattr(request.app.state, "mac_app", False)):
        if code not in CATALOG:
            raise HTTPException(status_code=404, detail="idioma desconocido")
        cancel_install(code)
        return _render_row(request, code)
    manager = _mac_manager(request)
    try:
        manager.cancel(code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="idioma desconocido") from exc
    except ModelInstallError as exc:
        raise HTTPException(status_code=409, detail="hay una operación de modelo en curso") from exc
    return _render_row(request, code)


@router.post("/settings/languages/{code}/remove", response_class=HTMLResponse)
async def remove_language(request: Request, code: str):
    if not bool(getattr(request.app.state, "mac_app", False)):
        raise HTTPException(status_code=404, detail="no encontrado")
    manager = _mac_manager(request)
    try:
        manager.remove(code)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="idioma desconocido") from exc
    except ModelInstallError as exc:
        raise HTTPException(status_code=409, detail="el modelo no se puede eliminar") from exc
    response = _render_row(request, code)
    response.headers["HX-Trigger"] = "yoltech:models-changed"
    return response
