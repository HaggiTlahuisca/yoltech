# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector toggle + settings routes."""

from __future__ import annotations

import platform
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from yoltech.core.models import CustomMaskConfig
from yoltech.webapp.i18n import current_lang
from yoltech.webapp.language_models import language_rows
from yoltech.webapp.user_settings import (
    load_settings_pane,
    save_mask_amounts,
    save_mask_public_entities,
    save_pdf_black_box,
    save_pdf_reduce_enabled,
    save_pdf_reduce_profile,
    save_settings_pane,
    save_strict_mode,
)

router = APIRouter()


class TogglePayload(BaseModel):
    enabled: bool


@router.post("/detector/{name}/toggle")
async def toggle_detector(request: Request, name: str):
    # Un detector con respaldo de configuración tiene su propio control persistente y permitir que esta ruta
    # llegar al registro también es por lo que los dos no están de acuerdo: la casilla de verificación dice habilitada
    # mientras el detector está inactivo. Rechazado en lugar de redirigido, por lo que es un cliente obsoleto
    # obtiene un error en lugar de escribir silenciosamente una preferencia de un control que no
    # longer exists.
    if (setting := _SETTING_BACKED_DETECTORS.get(name)) is not None:
        raise HTTPException(
            status_code=400,
            detail=f"detector {name!r} is controlled by the {setting!r} setting",
        )
    payload = await _toggle_payload(request)
    registry = request.app.state.detector_registry
    try:
        if payload.enabled:
            registry.enable(name)
        else:
            registry.disable(name)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="detector no encontrado") from exc
    return {"name": name, "enabled": payload.enabled}


async def _toggle_payload(request: Request) -> TogglePayload:
    if request.headers.get("content-type", "").startswith("application/json"):
        return TogglePayload.model_validate(await request.json())
    form = await request.form()
    value = form.get("enabled")
    return TogglePayload(enabled=value in {"true", "on", "1", "yes"})


_ACRONYMS = {"rfc", "curp", "nss"}
_LOCALE_SUFFIX = {"es": "ES"}


_DETECTOR_DISPLAY_NAMES = {
    "person_es": "Personas",
    "company_es": "Empresas",
    "email": "Correo electrónico",
    "phone": "Teléfono",
    "address": "Dirección",
    "date": "Fechas",
    "card": "Tarjetas bancarias",
    "clabe": "CLABE interbancaria",
    "rfc_mx": "RFC",
    "curp": "CURP",
    "url": "Direcciones web (URL)",
    "institution": "Instituciones públicas",
    "amount": "Montos numéricos",
    "crypto_wallet": "Billeteras de criptomonedas",
    "crypto_tx_hash": "Transacciones de criptomonedas",
    "crypto_secret": "Claves de criptomonedas",
    "official_ref": "Oficios, expedientes y referencias",
}


def _humanize_detector_name(name: str) -> str:
    """Turn 'person_es' / 'rfc' / 'nss_es' into readable labels in Spanish."""
    if name in _DETECTOR_DISPLAY_NAMES:
        return _DETECTOR_DISPLAY_NAMES[name]
    parts = name.split("_")
    rendered: list[str] = []
    for part in parts:
        lower = part.lower()
        if lower in _ACRONYMS:
            rendered.append(lower.upper())
        elif lower in _LOCALE_SUFFIX:
            rendered.append(f"({_LOCALE_SUFFIX[lower]})")
        else:
            rendered.append(part.capitalize())
    label = " ".join(rendered)
    return " ".join(label.split())


_CATEGORY_ORDER = [
    "people",
    "companies",
    "personal_ids",
    "financial",
    "contact",
    "documents",
    "other",
]
_CATEGORY_LABEL_KEY = {
    "people": "settings.cat.people",
    "companies": "settings.cat.companies",
    "personal_ids": "settings.cat.personal_ids",
    "financial": "settings.cat.financial",
    "contact": "settings.cat.contact",
    "documents": "settings.cat.documents",
    "other": "settings.cat.other",
}
_DETECTOR_CATEGORY = {
    "person_es": "people",
    "company_es": "companies",
    "amount": "financial",
    "email": "contact",
    "phone": "contact",
    "address": "contact",
    "date": "documents",
}


# Detectores cuyo ON/OFF reside en una CONFIGURACIÓN persistente en lugar de en el registro, y
# que por tanto NO debe aparecer también en la grilla genérica de detectores. Dos controles para uno
# El comportamiento puede no estar de acuerdo: deshabilitar "cantidad" en la cuadrícula eliminó "AmountDetector" de
# `registry.active()` mientras que `mask_amounts` se mantuvo verdadero, por lo que la casilla de verificación dedicada aún
# lectura habilitada, "USD 10,000" salió visible y el estado era irrecuperable del
# Interfaz de usuario. La casilla de verificación persistente es el control único.
_SETTING_BACKED_DETECTORS = {"amount": "mask_amounts"}


def _detector_category(name: str) -> str:
    return _DETECTOR_CATEGORY.get(name.lower(), "other")


@router.get("/settings/modal", response_class=HTMLResponse)
async def settings_modal(request: Request):
    registry = request.app.state.detector_registry
    flat = [
        {
            "name": d.name,
            "label": getattr(d, "display_name", None) or _humanize_detector_name(d.name),
            "enabled": registry.is_enabled(d.name),
            "required": getattr(d, "is_required", False),
            "tier": getattr(d, "tier", "P0"),
            "category": _detector_category(d.name),
        }
        for d in registry.all()
        if d.name not in _SETTING_BACKED_DETECTORS
    ]
    # Agrupar por categoría en orden estable.
    by_category: dict[str, list] = {cat: [] for cat in _CATEGORY_ORDER}
    for d in flat:
        by_category.setdefault(d["category"], []).append(d)
    # El `dict.items` de Jinja choca con el método incorporado, así que llámalo `detectores`.
    detector_categories = [
        {"key": cat, "label_key": _CATEGORY_LABEL_KEY[cat], "detectors": items}
        for cat in _CATEGORY_ORDER
        if (items := by_category.get(cat))
    ]
    # Mantenga la lista plana disponible para pruebas de compatibilidad con versiones anteriores.
    detectors = flat
    state = request.app.state.session_manager.current()
    requested_doc = request.query_params.get("doc_id")
    pending_doc_id = requested_doc if requested_doc in state.documents else None
    mac_app = bool(getattr(request.app.state, "mac_app", False))
    manager = getattr(request.app.state, "mac_model_manager", None)
    languages = manager.rows() if mac_app and manager is not None else language_rows()
    return request.app.state.templates.TemplateResponse(
        request,
        "_modal_settings.html",
        {
            "detectors": detectors,
            "detector_categories": detector_categories,
            "strict_mode": request.app.state.session_manager.strict_mode,
            "strict_locked": _strict_locked(request.app.state.session_manager),
            "mask_amounts": request.app.state.session_manager.mask_amounts,
            "pdf_black_box": request.app.state.session_manager.pdf_black_box,
            "pdf_reduce_enabled": request.app.state.session_manager.pdf_reduce_enabled,
            "pdf_reduce_profile": request.app.state.session_manager.pdf_reduce_profile,
            "mask_public_entities": request.app.state.session_manager.mask_public_entities,
            "custom_masks": request.app.state.session_manager.custom_masks,
            "languages": languages,
            "mac_app": mac_app,
            "updates_configured": bool(getattr(request.app.state, "mac_updates_configured", False)),
            "auto_update_check": bool(getattr(request.app.state, "mac_auto_update_check", False)),
            "settings_pane": load_settings_pane() if mac_app else "detection",
            "token": state.token,
            "current_lang": current_lang(),
            "csrf_token": state.csrf_token,
            "pending_doc_id": pending_doc_id,
        },
    )


@router.post("/settings/pane")
async def select_settings_pane(request: Request) -> Response:
    if not bool(getattr(request.app.state, "mac_app", False)):
        raise HTTPException(status_code=404, detail="no encontrado")
    form = await request.form()
    pane = form.get("pane")
    if not isinstance(pane, str):
        raise HTTPException(status_code=400, detail="falta el panel de configuración")
    try:
        save_settings_pane(pane)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="panel de configuración desconocido") from exc
    # El navegador cambia de panel de forma sincrónica; esta solicitud solo persiste el
    # selección para la próxima vez que se abra la configuración. Evite cambiar el modal,
    # lo que provoca un flash visible de ventana completa en WKWebView.
    return Response(status_code=204)


def _strict_locked(sm) -> bool:
    """Con «Solo datos personalizados» el modo estricto no puede estar activo.

    Así una advertencia de imagen sin analizar no bloquea la descarga de un documento en el que
    solo se ocultan los datos que la persona indicó expresamente.
    """
    return sm.custom_masks.mode == "custom"


@router.get("/settings/strict-mode/row", response_class=HTMLResponse)
async def strict_mode_row(request: Request):
    sm = request.app.state.session_manager
    return request.app.state.templates.TemplateResponse(
        request,
        "_strict_mode_row.html",
        {
            "strict_mode": sm.strict_mode,
            "strict_locked": _strict_locked(sm),
            "token": sm.current().token,
        },
    )


@router.post("/settings/strict-mode/toggle")
async def strict_toggle(request: Request):
    """Set strict mode to the state the checkbox posts. NOT a flip — see below."""
    sm = request.app.state.session_manager
    if _strict_locked(sm):
        # Una pestaña desactualizada no puede activarlo con «Solo datos personalizados».
        return JSONResponse(
            {"strict_mode": False, "locked": True},
            headers={"HX-Trigger": "yoltech:custom-masks-changed"},
        )
    payload = await _toggle_payload(request)
    sm.strict_mode = payload.enabled
    # Recuerde la elección entre reinicios (preferencia de aplicación web, no estado central).
    save_strict_mode(sm.strict_mode)
    # El modo estricto sólo determina si el documento (ya procesado) puede ser
    # downloaded — it never changes detection output. Fire a client event so
    # la vista previa vuelve a mostrar el botón de descarga/banner bloqueado en su lugar,
    # sin volver a ejecutar la tubería.
    #
    # El cuerpo devuelve el estado autoritativo para que la persona que llama no pueda quedarse adivinando
    # después de un reintento, por lo que la interfaz de usuario tiene algo con lo que reconciliarse.
    return JSONResponse(
        {"strict_mode": sm.strict_mode},
        headers={"HX-Trigger": "yoltech:strict-changed"},
    )


@router.post("/settings/mask-amounts/toggle")
async def mask_amounts_toggle(request: Request):
    """Set amount masking to the state the checkbox posts.

    Assigning rather than flipping is the whole point. ``not sm.mask_amounts`` made
    the route non-idempotent, so two identical POSTs — a retried request, a duplicate
    event, a stale second tab — went on -> off and left the checkbox looking enabled
    while the live AND persisted setting was off. The next document was then processed
    with amounts visible, which is the same silent privacy regression as the session
    reset: a preference that reads as on and is not.

    The desired state travels in the request (``enabled``), parsed by the same
    ``_toggle_payload`` the per-detector toggles have always used, so a checkbox
    posting its own value through ``hx-include="this"`` is authoritative and a replay
    is a no-op.
    """
    sm = request.app.state.session_manager
    payload = await _toggle_payload(request)
    sm.mask_amounts = payload.enabled
    # Recuerde la elección entre reinicios (preferencia de aplicación web, no estado central).
    save_mask_amounts(sm.mask_amounts)
    # A diferencia del modo estricto, esto cambia la *detección*, por lo que tiene efecto en el
    # siguiente documento procesado: no se puede editar nada en la vista previa ya renderizada.
    # volver a derivarse de él sin volver a ejecutar la tubería. Sin disparador HX.
    return JSONResponse({"mask_amounts": sm.mask_amounts})


@router.post("/settings/custom-masks")
async def custom_masks_update(request: Request):
    """Actualiza las máscaras personalizadas de la sesión actual.

    Los textos se mantienen únicamente en memoria y se copian al documento al iniciar
    el procesamiento; no se guardan en ``settings.json`` ni se escriben en registros.
    """
    form = await request.form()
    mode = str(form.get("custom_mode", "automatic"))
    entries_text = str(form.get("custom_entries", ""))
    entries = entries_text.splitlines()
    enabled = mode in {"custom", "combined"} and any(entry.strip() for entry in entries)
    try:
        custom_masks = CustomMaskConfig(
            enabled=enabled,
            mode=mode,
            entries=entries,
            ignore_case=_form_bool(form, "custom_ignore_case", default=False),
            ignore_accents=_form_bool(form, "custom_ignore_accents", default=False),
            normalize_spaces=_form_bool(form, "custom_normalize_spaces", default=False),
            allow_line_breaks=_form_bool(form, "custom_allow_line_breaks", default=False),
            whole_words=_form_bool(form, "custom_whole_words", default=False),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sm = request.app.state.session_manager
    sm.set_custom_masks(custom_masks)
    if custom_masks.mode == "custom":
        # «Solo datos personalizados»: el modo estricto se desactiva y no puede volver a marcarse.
        sm.strict_mode = False
        save_strict_mode(False)
    return JSONResponse(
        {
            "custom_masks": {
                "mode": custom_masks.mode,
                "entries_count": len(custom_masks.entries),
                "enabled": custom_masks.enabled,
            },
            "strict_mode": sm.strict_mode,
            "strict_locked": _strict_locked(sm),
        },
        headers={"HX-Trigger": "yoltech:custom-masks-changed, yoltech:strict-changed"},
    )


def _form_bool(form, name: str, *, default: bool) -> bool:
    value = form.get(name)
    if value is None:
        return default
    return str(value).lower() in {"true", "on", "1", "yes"}


@router.post("/settings/mask-public-entities/toggle")
async def mask_public_entities_toggle(request: Request):
    """Fija si se ocultan entes públicos al estado que envía la casilla (no alterna)."""
    sm = request.app.state.session_manager
    payload = await _toggle_payload(request)
    sm.mask_public_entities = payload.enabled
    save_mask_public_entities(sm.mask_public_entities)
    return JSONResponse({"mask_public_entities": sm.mask_public_entities})


@router.post("/settings/pdf-black-box/toggle")
async def pdf_black_box_toggle(request: Request):
    """Fija el modo de cuadro negro para PDF al estado que envía la casilla.

    Igual que el resto de casillas, se asigna el valor recibido (no se alterna), así que
    repetir la misma solicitud no cambia nada. Solo afecta a PDF; en otros formatos siempre se usan etiquetas.
    """
    sm = request.app.state.session_manager
    payload = await _toggle_payload(request)
    sm.pdf_black_box = payload.enabled
    save_pdf_black_box(sm.pdf_black_box)
    return JSONResponse({"pdf_black_box": sm.pdf_black_box})


@router.post("/settings/pdf-reduce")
async def pdf_reduce_settings(request: Request):
    """Guarda de forma idempotente la preferencia de reducción automática en PDF."""
    sm = request.app.state.session_manager
    if request.headers.get("content-type", "").startswith("application/json"):
        data = await request.json()
        enabled = bool(data.get("enabled", False))
        profile = str(data.get("profile", sm.pdf_reduce_profile))
    else:
        form = await request.form()
        enabled = _form_bool(form, "pdf_reduce_enabled", default=False)
        profile = str(form.get("pdf_reduce_profile", sm.pdf_reduce_profile))

    if profile not in {"screen", "print"}:
        raise HTTPException(status_code=400, detail="perfil de reducción PDF no válido")

    sm.pdf_reduce_profile = profile
    sm.pdf_reduce_enabled = enabled
    save_pdf_reduce_profile(profile)
    save_pdf_reduce_enabled(enabled)
    return JSONResponse(
        {
            "pdf_reduce_enabled": sm.pdf_reduce_enabled,
            "pdf_reduce_profile": sm.pdf_reduce_profile,
        }
    )


@router.post("/settings/open-logs-folder")
async def open_logs_folder(request: Request):
    if bool(getattr(request.app.state, "mac_app", False)):
        logs = Path.home() / "Library" / "Logs" / "Yoltech"
    else:
        logs = Path.home() / ".yoltech" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    cmd = {
        "Darwin": ["open", str(logs)],
        "Linux": ["xdg-open", str(logs)],
        "Windows": ["explorer", str(logs)],
    }.get(platform.system(), ["xdg-open", str(logs)])
    subprocess.Popen(cmd, start_new_session=True)
    return Response(status_code=204)
