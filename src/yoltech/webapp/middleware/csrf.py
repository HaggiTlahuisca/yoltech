# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Protección CSRF para puntos finales de aplicaciones web que cambian de estado.

Implementado como un middleware ASGI puro (no ``BaseHTTPMiddleware``), por lo que
El contenedor no almacena en búfer las respuestas de transmisión. ``BaseHTTPMiddleware``
acumula todo el cuerpo de respuesta antes de enviarlo aguas arriba
(codificación/starlette#919), que silenciosamente interrumpió nuestro flujo de eventos SSE: el
El navegador recibió todos los eventos de etapa/hecho en un solo marco de red y el
la carga saltó de la zona de caída a `` ✓ terminada '' sin que se vea por etapa
animación.
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from yoltech.webapp.session_manager import SessionManager

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Puntos finales del ciclo de vida a los que los navegadores deben llegar a través de ``navigator.sendBeacon``
# en ``pagehide`` — ``sendBeacon`` no puede establecer encabezados personalizados, por lo que
# X-CSRF-Token check would block every tab-close signal. CSRF here would
# solo permitir que un atacante haga daño a una aplicación local de un solo usuario; No vale la pena el intercambio.
_CSRF_EXEMPT_PATHS = frozenset({"/heartbeat", "/disconnect"})


class CsrfMiddleware:
    """Requerir el token CSRF por sesión en solicitudes mutantes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope.get("method") in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        if scope.get("path") in _CSRF_EXEMPT_PATHS:
            await self.app(scope, receive, send)
            return

        manager: SessionManager = scope["app"].state.session_manager
        expected = manager.current().csrf_token

        # ``Solicitar`` sobre el alcance nos proporciona el encabezado tolerante de Starlette
        # accesores; no es necesario caminar ``scope["headers"]`` con la mano.
        request = Request(scope)
        supplied = request.headers.get("X-CSRF-Token")
        if supplied != expected:
            response = JSONResponse({"detail": "invalid csrf token"}, status_code=403)
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
