# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Language switcher endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from markupsafe import escape
from pydantic import BaseModel

from yoltech.webapp.i18n import current_lang
from yoltech.webapp.user_settings import save_ui_language

router = APIRouter()
SUPPORTED = {"es": "Español"}


class LangRequest(BaseModel):
    lang: str


@router.get("/session/lang/menu", response_class=HTMLResponse)
async def lang_menu(request: Request) -> HTMLResponse:
    current = current_lang()
    parts = [
        '<div class="lang-menu-popover" style="position:absolute;top:30px;right:0;'
        "background:#fff;border:1px solid #e4e4e7;border-radius:6px;padding:4px;"
        "min-width:140px;box-shadow:0 4px 12px rgba(0,0,0,0.08);font-size:11px;"
        'z-index:40;">'
    ]
    for code, name in SUPPORTED.items():
        selected = code == current
        bg = "background:#f4f4f5;" if selected else ""
        check = " ✓" if selected else ""
        parts.append(
            f'<div style="padding:6px 10px;{bg}cursor:pointer;border-radius:4px;"'
            f" onclick=\"window.setLang('{escape(code)}')\">"
            f"{escape(name)}{check}</div>"
        )
    parts.append("</div>")
    return HTMLResponse("".join(parts))


@router.post("/session/lang")
async def set_lang_endpoint(payload: LangRequest, request: Request, response: Response) -> dict:
    if payload.lang not in SUPPORTED:
        raise HTTPException(400, f"idioma no soportado: {payload.lang}")
    if bool(getattr(request.app.state, "mac_app", False)):
        save_ui_language(payload.lang)
        request.app.state.default_language = payload.lang
    response.set_cookie(
        "yoltech_lang",
        payload.lang,
        max_age=365 * 24 * 3600,
        samesite="lax",
    )
    return {"lang": payload.lang}
