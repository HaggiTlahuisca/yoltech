# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Guardia CORS exclusivo de localhost para la aplicación web.

Middleware ASGI puro: consulte ``csrf.py`` para BaseHTTPMiddleware /
Justificación de la respuesta de transmisión (codificación/starlette#919).
"""

from __future__ import annotations

from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class LocalhostOnlyCorsMiddleware:
    """Rechace solicitudes de origen cruzado a menos que el origen sea 127.0.0.1.

    En los orígenes permitidos agregamos ``Access-Control-Allow-Origin`` y ``Vary``
    encabezados de la respuesta saliente. Para hacer eso sin almacenar en búfer el
    En el cuerpo de la respuesta envolvemos ``enviar`` y solo tocamos ``http.response.start``
    mensaje; Los trozos del cuerpo pasan intactos.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        origin = request.headers.get("Origin")

        if origin is not None and not _is_allowed_origin(scope, origin):
            response = JSONResponse({"detail": "origin not allowed"}, status_code=403)
            await response(scope, receive, send)
            return

        if origin is None:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"access-control-allow-origin", origin.encode("latin-1")))
                headers.append((b"vary", b"Origin"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _is_allowed_origin(scope: Scope, origin: str) -> bool:
    parsed = urlparse(origin)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        return False
    expected_port = getattr(scope["app"].state, "port", None)
    if expected_port is None:
        return parsed.port is None
    return parsed.port == expected_port
