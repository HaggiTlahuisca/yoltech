# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detección de idioma de UI por solicitud.

Middleware ASGI puro: consulte ``csrf.py`` para BaseHTTPMiddleware /
Justificación de la respuesta de transmisión (codificación/starlette#919). el anterior
La implementación utilizó ``@app.middleware("http")``, que Starlette enruta
a través de ``BaseHTTPMiddleware`` internamente y por lo tanto hereda el
mismo comportamiento de amortiguación corporal.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from yoltech.webapp.i18n import set_lang

_LANG_COOKIE_NAME = "yoltech_lang"
# La webapp solo maneja español de México; cualquier otro valor se descarta.
_IDIOMAS_SOPORTADOS = frozenset({"es"})


class LangMiddleware:
    """Establezca el contexto de idioma por solicitud desde cookie o ``Accept-Language``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Use Starlette's tolerant cookie parser — see SessionTokenMiddleware
        # ¿Por qué un analizador más estricto falla cuando se presionan aplicaciones de host local hermanas?
        # malformed cookies onto 127.0.0.1.
        request = Request(scope)
        lang = request.cookies.get(_LANG_COOKIE_NAME)
        if lang not in _IDIOMAS_SOPORTADOS:
            lang = None
        if not lang:
            preferred = getattr(request.app.state, "default_language", None)
            lang = preferred if preferred in _IDIOMAS_SOPORTADOS else None
        if not lang:
            lang = "es"
        set_lang(lang)
        await self.app(scope, receive, send)
