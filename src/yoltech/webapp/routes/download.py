# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Download route."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter()


_HTML_FRAME = """<!doctype html>
<html lang="es"><head>
<meta charset="utf-8"><title>Yoltech</title>
<link rel="icon" type="image/svg+xml" href="/static/favicon.svg">
<link rel="stylesheet" href="/static/app.css">
</head>
<body><main class="page" style="padding:48px 0;max-width:640px">
<div class="error-block">
  <div style="display:flex;gap:10px"><span style="font-size:18px">⚠</span>
  <div><div class="title">{title}</div>
  {body}
  <div class="hint">{hint}</div>
  <div style="margin-top:16px">
    <a class="btn primary" href="/?t={token}">{back}</a>
  </div></div></div>
</div>
</main></body></html>"""


def _problem_page(
    *, title: str, body: str, hint: str, token: str, status_code: int = 409
) -> HTMLResponse:
    html = _HTML_FRAME.format(title=title, body=body, hint=hint, token=token, back="Regresar")
    return HTMLResponse(html, status_code=status_code)


@router.get("/download/{doc_id}")
async def download(request: Request, doc_id: str):
    state = request.app.state.session_manager.current()
    slot = state.documents.get(doc_id)
    token = state.token

    # El botón de descarga es un simple enlace `<una descarga>`, por lo que el navegador guarda
    # lo que sea que el servidor devuelva como un archivo independientemente del encabezado Aceptar
    # (Chrome envía `*/*` para los clics en el atributo de descarga). Devolver un JSON
    # HTTPException aquí haría que el navegador guardara un `{"detalle": ...}` críptico
    # gota. Siempre devuelva la página del problema HTML con estilo para que el archivo guardado, cuando
    # abierto, explica por qué el documento no se presentó.
    if slot is None:
        return _problem_page(
            title="No se encontró el documento",
            body="No hay ningún espacio con este ID en la sesión actual.",  # noqa: RUF001
            hint="Es posible que se haya borrado la sesión. Vuelve a cargar el archivo.",
            token=token,
            status_code=404,
        )

    if slot.result is None or slot.output_path is None:
        return _problem_page(
           title="No se encontró el documento",
            body="No hay ningún espacio con este ID en la sesión actual.",  # noqa: RUF001
            hint="Es posible que se haya borrado la sesión. Vuelve a cargar el archivo.",
            token=token,
        )

    # De forma predeterminada, la aplicación web NO bloquea la descarga: aparecen advertencias
    # en el botón de descarga (indicador + información sobre herramientas) y en el banner de advertencia,
    # dejando la llamada final al abogado que revisa el documento. Duro
    # el bloqueo solo ocurre cuando el operador inició explícitamente la aplicación en
    # strict mode (`yolt serve --strict`).
    if state.config.strict_mode and slot.result.blocks_download(strict=True):
        unsafe_codes = (
            ", ".join(w.code for w in slot.result.warnings if w.tier in {"unsafe", "risky"}) or "—"
        )
        return _problem_page(
            title="La descarga está bloqueada por advertencias",
            body=(
                f"El documento contiene estructuras que Yoltech no pudo "  # noqa: RUF001
                f"limpiar de manera confiable ({unsafe_codes}). Para evitar "
                f"una fuga de datos confidenciales, no se entrega el archivo."
            ),
            hint=(
                "Abre Configuración → desactiva el modo estricto o revisa "
                "manualmente las secciones problemáticas en el código fuente."
            ),
            token=token,
        )

    return FileResponse(
        slot.output_path,
        filename=slot.output_path.name,
        media_type="application/octet-stream",
    )
