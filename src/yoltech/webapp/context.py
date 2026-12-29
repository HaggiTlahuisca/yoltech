# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Shared template context helpers."""

from __future__ import annotations

from starlette.requests import Request

from yoltech.webapp.i18n import current_lang
from yoltech.webapp.network_status import current_status


def _base_context(request: Request, state) -> dict:
    """Devuelve las claves de contexto base requeridas por base.html/topbar.

    Las personas que llaman combinan la carga útil específica de la ruta en la parte superior:
        contexto = _base_context(solicitud, estado) | {"doc_id": doc_id, ...}
    """
    network = current_status(request.app)
    mac_app = bool(getattr(request.app.state, "mac_app", False))
    return {
        "request": request,
        "current_lang": current_lang(),
        "app_version": request.app.state.app_version,
        "csrf_token": state.csrf_token,
        "session_token": state.token,
        "network": network,
        "mac_app": mac_app,
        "model_status": mac_model_status(request) if mac_app else None,
        "update_available": network.update_available,
        "update_version": network.latest_version or "",
        "update_notes_url": _update_notes_url(network),
    }


def mac_model_status(request: Request) -> dict[str, object]:
    """Devuelve el estado de instalación del modelo actual para la barra superior de la aplicación nativa."""

    manager = getattr(request.app.state, "mac_model_manager", None)
    rows = manager.rows() if manager is not None else []
    active_rows = [row for row in rows if row.get("ui_state") in {"running", "cancelling"}]
    progress_values = [max(0, min(100, int(row.get("progress_percent", 0)))) for row in active_rows]
    progress_percent = (
        (sum(progress_values) + len(progress_values) // 2) // len(progress_values)
        if progress_values
        else None
    )
    return {
        "installed_codes": [str(row["code"]).upper() for row in rows if bool(row.get("installed"))],
        "downloading": bool(active_rows),
        "progress_percent": progress_percent,
    }


def _update_notes_url(network) -> str | None:
    """Extract 
    """

    payload = network.update_payload if isinstance(network.update_payload, dict) else {}
    candidate = payload.get("notes_url")
    if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
        return candidate
    return None
