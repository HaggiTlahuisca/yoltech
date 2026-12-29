# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Validación del encabezado del host para la aplicación web (reforzamiento de la vinculación de DNS).

Middleware ASGI puro: consulte ``csrf.py`` para BaseHTTPMiddleware /
Justificación de la respuesta de transmisión (codificación/starlette#919).

La aplicación web vincula 127.0.0.1 y ya protege las solicitudes con una verificación de origen
(``cors.py``) y un token por sesión (``session_token.py``). Una nueva vinculación de DNS
El ataque vuelve a vincular el nombre de host del atacante a 127.0.0.1 y luego recupera
mismo origen, por lo que NO se envía ningún encabezado de origen y la capa CORS lo envía;
hoy sólo el token de sesión se interpone en el camino. Aún hay una solicitud de rebote
lleva el nombre de host del atacante en ``Host``, por lo que validarlo aquí es el
Tercera capa estándar de defensa en profundidad. Registre este OUTERMOST para que un hostil
El host se rechaza antes de que se ejecute cualquier procesamiento de sesión/CSRF.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_DEFAULT_ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})


class HostGuardMiddleware:
    """Rechace solicitudes cuyo encabezado ``Host`` no sea un nombre de host local conocido."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        host = request.headers.get("Host")

        if not _is_allowed_host(scope, host):
            response = JSONResponse({"detail": "host not allowed"}, status_code=403)
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def _is_allowed_host(scope: Scope, host: str | None) -> bool:
    # Falta el encabezado del host (una ventaja HTTP/1.0; HTTP/1.1 exige una).
    if host is None:
        return False

    # ``urlsplit`` sobre una URL relativa al esquema analiza el nombre de host[:puerto] para nosotros y
    # maneja soportes IPv6; la misma convención en la que se basa ``cors.py``. Tanto el
    # split (IPv6 con formato incorrecto como ``[::1`` o ``[127.0.0.1]:8123``) y el
    # Acceso ``.port`` (no numérico ``:notaport`` o fuera de rango ``:99999``)
    # generar ValueError en entradas hostiles/basura: trate cualquier falla de este tipo como una
    # rechazo (403) en lugar de dejar que emerja como un 500.
    try:
        parsed = urlsplit(f"//{host}")
        hostname = parsed.hostname
        actual_port = parsed.port
    except ValueError:
        return False

    if hostname is None:
        return False

    allowed = _DEFAULT_ALLOWED_HOSTS | getattr(
        scope["app"].state, "extra_allowed_hosts", frozenset()
    )
    if hostname not in allowed:
        return False

    # Si hay un puerto presente en el encabezado del Host y la aplicación conoce su puerto, el
    # dos deben estar de acuerdo: la misma convención que ``_is_allowed_origin``.
    expected_port = getattr(scope["app"].state, "port", None)
    if expected_port is not None and actual_port is not None and actual_port != expected_port:
        return False

    return True
