# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Ventana Acerca de: explica cada opción de Configuración y el comportamiento de la zona de carga."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

router = APIRouter()


@router.get("/about/modal", response_class=HTMLResponse)
async def about_modal(request: Request):
    return request.app.state.templates.TemplateResponse(request, "_modal_about.html", {})
