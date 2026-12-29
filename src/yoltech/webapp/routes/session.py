# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Session routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from yoltech.webapp.context import _base_context

router = APIRouter()


@router.get("/session/status")
async def status(request: Request):
    state = request.app.state.session_manager.current()
    counters = state.core_session.mapping.counters
    return {
        "session_id": state.session_id,
        "document_count": len(state.documents),
        "current_token_count_summary": {
            token_type.value: count for token_type, count in counters.items()
        },
        "language_hint": _first_language_hint(state),
    }


@router.post("/session/reset")
async def reset(request: Request):
    """Reset documents.

    For HX-Request (the "Clear" button in preview) we keep the existing session
    token so the page's `?t=TOKEN` URL remains valid, and we return the empty
    workspace fragment for innerHTML swap. For JSON callers we do a full reset
    (new token + new csrf) and return the new credentials.
    """
    manager = request.app.state.session_manager
    if request.headers.get("HX-Request") == "true":
        state = manager.clear_documents()
        return request.app.state.templates.TemplateResponse(
            request,
            "_empty.html",
            _base_context(request, state),
        )
    state = manager.reset()
    return {"session_id": state.session_id, "token": state.token, "csrf_token": state.csrf_token}


@router.post("/session/shutdown")
async def shutdown(request: Request):
    """Cierre limpio: elimina cachés __pycache__, cierra el navegador y finaliza el proceso."""
    import asyncio
    import os
    import shutil
    import sys
    from pathlib import Path

    # 1. Limpieza de directorios __pycache__ y archivos compilados
    base_dir = Path(__file__).resolve().parents[2]  # Raíz del paquete yoltech
    for root, dirs, files in os.walk(base_dir):
        for d in dirs:
            if d == "__pycache__":
                shutil.rmtree(Path(root) / d, ignore_errors=True)
        for f in files:
            if f.endswith((".pyc", ".pyo")):
                try:
                    os.remove(Path(root) / f)
                except OSError:
                    pass

    # 2. Borrar documentos, máscaras, tokens y el directorio temporal de cargas
    from yoltech.webapp.lifecycle import end_session

    end_session(request.app)

    # 3. Programar apagado del proceso después de responder a la solicitud HTTP
    async def _deferred_exit():
        await asyncio.sleep(0.5)
        os._exit(0)

    asyncio.create_task(_deferred_exit())

    # 3. Fragmento HTML devuelto al cliente para cerrar la pestaña y mostrar aviso
    html_response = """
    <div style="position:fixed;inset:0;background:#1a1a1a;color:#ede6d6;display:flex;flex-direction:column;align-items:center;justify-content:center;font-family:'Source Sans 3',system-ui,sans-serif;z-index:9999;text-align:center;padding:24px;">
        <img src="/static/brand/logo.png" alt="Yoltech" style="width:200px;max-width:60%;height:auto;margin-bottom:16px;">
        <h2 style="font-size:24px;margin-bottom:12px;color:#ede6d6;">✓ Aplicación cerrada limpiamente</h2>
        <p style="font-size:14px;color:#a8a8a8;max-width:480px;line-height:1.6;">
            Se han eliminado las cachés de ejecución (<code>__pycache__</code>) y detenido el servidor.<br>
            Puedes cerrar esta pestaña o ventana del navegador.
        </p>
        <script>
            setTimeout(function() {
                window.close();
            }, 300);
        </script>
    </div>
    """
    return HTMLResponse(content=html_response, status_code=200)


def _first_language_hint(state) -> str | None:
    for slot in state.documents.values():
        if slot.parsed and slot.parsed.language_hint:
            return slot.parsed.language_hint
    return None
