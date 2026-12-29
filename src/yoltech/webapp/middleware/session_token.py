# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Aplicación del token de sesión para la aplicación web local.

Middleware ASGI puro: consulte ``csrf.py`` para BaseHTTPMiddleware /
Justificación de la respuesta de transmisión (codificación/starlette#919).
"""

from __future__ import annotations

from http import cookies as http_cookies

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from yoltech.webapp.session_manager import SessionManager

_SESSION_COOKIE_NAME = "yoltech_session"


class SessionTokenMiddleware:
    """Requerir el token de sesión aleatorio en un parámetro de consulta o cookie.

    En una solicitud válida, configuramos la cookie de sesión en la respuesta saliente;
    Los fragmentos del cuerpo pasan intactos para que la transmisión SSE siga funcionando.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        manager: SessionManager = scope["app"].state.session_manager
        expected = manager.current().token
        # Utilice ``Request.cookies`` (y ``query_params``) de Starlette para que
        # comparte su analizador tolerante. 127.0.0.1 cookies se comparten entre
        # puertos, por lo que cualquier aplicación localhost hermana puede enviar un formato ligeramente incorrecto
        # encabezado de cookie en el mismo navegador; el estricto anterior
        # ``http.cookies.SimpleCookie`` parser would drop EVERYTHING
        # including our valid ``yoltech_session``. Starlette's parser
        # tolera espacios, valores sin comillas y otros bordes RFC 6265bis
        # cases.
        request = Request(scope)
        supplied = request.query_params.get("t") or request.cookies.get(_SESSION_COOKIE_NAME)
        if supplied != expected:
            response = JSONResponse({"detail": "invalid session token"}, status_code=401)
            await response(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                try:
                    current_token = manager.current().token
                except RuntimeError:
                    # La sesión se cerró durante esta misma solicitud (botón Salir): la respuesta
                    # debe llegar igualmente para que la pestaña se pueda cerrar.
                    current_token = expected
                cookie = http_cookies.SimpleCookie()
                cookie[_SESSION_COOKIE_NAME] = current_token
                morsel = cookie[_SESSION_COOKIE_NAME]
                morsel["httponly"] = True
                morsel["samesite"] = "lax"
                morsel["path"] = "/"
                headers = list(message.get("headers", []))
                headers.append(
                    (b"set-cookie", morsel.OutputString().encode("latin-1")),
                )
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)
