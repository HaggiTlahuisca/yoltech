# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""FastAPI app factory - see tech-spec §9."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from yoltech.webapp.network_status import NetworkStatus, offline_status, probe
from yoltech.webapp.session_manager import SessionManager
from yoltech.webapp.version import app_version

_STATIC = Path(__file__).parent / "static"
_TEMPLATES_DIR = Path(__file__).parent / "templates"

_TOKEN_PAT = re.compile(r"\[(\w+_\d+)\]")


def _render_block_with_entities(block, entities) -> Markup:
    """Ajustar los tramos de entidad en marcadores <span class="ent">.

    Las entidades deben llevar .start/.end (desplazamientos de caracteres en block.text) y
    .entity_id (un identificador de cadena estable para el intervalo).  Construir desde
    de derecha a izquierda para mantener correcta la aritmética de desplazamiento.
    """
    text: str = block.text
    # Ordene de forma descendente por inicio para construir de derecha a izquierda.
    spans = sorted(entities, key=lambda e: e.start, reverse=True)
    parts: list[str] = []
    last = len(text)
    for e in spans:
        if e.start < 0 or e.end > len(text) or e.end <= e.start:
            continue
        cls = "ent"
        if getattr(e, "source", "auto") == "manual":
            cls += " ent-manual"
        elif getattr(e, "tier", "P0") == "P2":
            cls += " ent-warn"
        entity_id = str(getattr(e, "entity_id", id(e)))
        parts.append(str(escape(text[e.end : last])))
        parts.append(
            f'<span class="{cls}" data-entity-id="{escape(entity_id)}">'
            f"{escape(text[e.start : e.end])}</span>"
        )
        last = e.start
    parts.append(str(escape(text[:last])))
    return Markup("".join(reversed(parts)))


def _render_yoltd_text(text: str, tokens: list) -> Markup:
    """Reemplace los marcadores de posición [Token_N] con marcadores <span class="tok">."""
    by_name = {str(getattr(tok, "token_name", tok)): tok for tok in tokens}

    def render_token(full: str, name: str, tok) -> str:
        cls = "tok"
        if getattr(tok, "source", "auto") == "manual":
            cls += " tok-manual"
        elif getattr(tok, "tier", "P0") == "P2":
            cls += " tok-warn"
        token_id = str(escape(getattr(tok, "token_id", name)))
        entity_id = str(escape(str(getattr(tok, "entity_id", ""))))
        doc_id = str(escape(str(getattr(tok, "doc_id", ""))))
        return (
            f'<span class="{cls}" data-token-id="{token_id}"'
            f' data-token-entity="{entity_id}"'
            f' hx-get="/preview/{doc_id}/token/{escape(name)}/sources"'
            f' hx-trigger="mouseenter delay:200ms"'
            f' hx-target="next .tk-tip-host" hx-swap="innerHTML">'
            f"{escape(full)}</span>"
            f'<span class="tk-tip-host"></span>'
        )

    parts: list[str] = []
    cursor = 0
    for match in _TOKEN_PAT.finditer(text):
        full = match.group(0)
        name = match.group(1)
        tok = by_name.get(name)
        parts.append(str(escape(text[cursor : match.start()])))
        parts.append(render_token(full, name, tok) if tok is not None else str(escape(full)))
        cursor = match.end()
    parts.append(str(escape(text[cursor:])))
    return Markup("".join(parts))


def create_app(
    *,
    strict_mode: bool = False,
    mask_amounts: bool = False,
    check_updates: bool = False,
    network_status: NetworkStatus | None = None,
    upload_dir_prefix: str = "yoltech-webapp-",
    default_language: str | None = None,
) -> FastAPI:
    from contextlib import asynccontextmanager

    from yoltech.core.audit.logger import setup_logging
    from yoltech.core.pipeline import _default_registry
    from yoltech.webapp import language_models

    setup_logging()

    # Un marcador de instalación "terminado" significa "reiniciar para activar" sólo mientras el
    # El proceso que ejecutó la instalación está activo. Encontrado al inicio con el modelo.
    # paquete ausente, la instalación no sobrevivió (por ejemplo, la herramienta uv env fue
    # reinstalado) — suelte el marcador para que Configuración → Ofertas de idiomas Descargar
    # nuevamente en lugar de una sugerencia de reinicio que nunca podrá hacerse realidad.
    language_models.reconcile_install_markers()

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        # Inicie el ciclo de vigilancia de cierre de pestañas.
        from yoltech.webapp import lifecycle

        app.state.lifecycle.check_task = asyncio.create_task(lifecycle._check_loop(app))
        try:
            yield
        finally:
            task = app.state.lifecycle.check_task
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

    app = FastAPI(
        title="yoltech",
        docs_url=None,
        redoc_url=None,
        lifespan=_lifespan,
    )
    app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")
    app.state.templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

    from yoltech.webapp.i18n import current_lang, t

    app.state.templates.env.globals["_"] = t
    app.state.templates.env.globals["current_lang"] = current_lang
    app.state.templates.env.globals["render_block_with_entities"] = _render_block_with_entities
    app.state.templates.env.globals["render_yoltd_text"] = _render_yoltd_text

    app.state.session_manager = SessionManager(upload_dir_prefix=upload_dir_prefix)
    app.state.session_manager.initialize(strict_mode=strict_mode, mask_amounts=mask_amounts)
    app.state.detector_registry = _default_registry()
    app.state.port = None
    # Nombres de host adicionales que acepta el middleware Host-guard además del integrado
    # 127.0.0.1/localhost. Vacío en producción; un operador puede ampliarlo mediante
    # ``YOLTECH_EXTRA_ALLOWED_HOSTS`` (separado por comas) si alguna vez se accede a la LAN
    # agregado, y el conjunto de pruebas lo configura como "testserver" (el Host the Starlette
    # TestClient sends).
    app.state.extra_allowed_hosts = _extra_allowed_hosts_from_env()
    app.state.app_version = app_version()
    app.state.default_language = default_language if default_language in {"es"} else None
    if network_status is not None:
        app.state.network_status = network_status
    elif check_updates:
        app.state.network_status = probe()
    else:
        app.state.network_status = offline_status()
    app.state.update_failure = None
    _register_middleware(app)
    _register_routes(app)
    _wire_lifecycle(app)
    return app


def _extra_allowed_hosts_from_env() -> frozenset[str]:
    """Analice ``YOLTECH_EXTRA_ALLOWED_HOSTS`` (separado por comas, opcional).

    Devuelve un conjunto vacío de forma predeterminada, por lo que la producción permanece en 127.0.0.1/localhost
    solamente. Esta es la única costura a través de la cual se ensancha el middleware Host-guard:
    tanto para un futuro cambio de acceso a LAN como para el cliente de prueba
    ``Host: servidor de pruebas``.
    """

    import os

    raw = os.environ.get("YOLTECH_EXTRA_ALLOWED_HOSTS", "")
    return frozenset(host.strip() for host in raw.split(",") if host.strip())


def _wire_lifecycle(app: FastAPI) -> None:
    """Adjunte el contenedor del estado del ciclo de vida a ``app.state``.

    La tarea en segundo plano ``_check_loop`` se inicia durante la vida útil de FastAPI
    contexto definido dentro de ``create_app``; aquí solo aseguramos el estado
    La clase de datos existe para que los manejadores de rutas puedan encontrarla.
    """

    from yoltech.webapp import lifecycle

    lifecycle.init_state(app)


def _register_middleware(app: FastAPI) -> None:
    from yoltech.webapp.middleware.cors import LocalhostOnlyCorsMiddleware
    from yoltech.webapp.middleware.csrf import CsrfMiddleware
    from yoltech.webapp.middleware.host_guard import HostGuardMiddleware
    from yoltech.webapp.middleware.lang import LangMiddleware
    from yoltech.webapp.middleware.no_store import NoStoreMiddleware
    from yoltech.webapp.middleware.session_token import SessionTokenMiddleware

    # Los seis middlewares son ASGI puro (sin ``BaseHTTPMiddleware`` /
    # ``@app.middleware("http")`` decoradores). Ambos amortiguan el
    # entire response body before forwarding it (encode/starlette#919),
    # que silenciosamente rompió nuestra transmisión SSE - ver
    # ``test_process_sse_events_arrive_incrementally_not_batched``.
    #
    # El orden importa: Starlette ejecuta el ÚLTIMO middleware agregado EXTERIOR.
    # ``NoStoreMiddleware`` solo agrega encabezados de respuesta; el guardia anfitrión directamente
    # inside it still rejects hostile hosts before session/CSRF processing.
    app.add_middleware(CsrfMiddleware)
    app.add_middleware(LocalhostOnlyCorsMiddleware)
    app.add_middleware(SessionTokenMiddleware)
    app.add_middleware(LangMiddleware)
    app.add_middleware(HostGuardMiddleware)
    app.add_middleware(NoStoreMiddleware)


def _register_routes(app: FastAPI) -> None:
    from yoltech.webapp import lifecycle
    from yoltech.webapp.routes import (
        about,
        detector,
        download,
        language,
        manual_overrides,
        preview,
        process,
        session,
        upload,
    )
    from yoltech.webapp.routes import (
        language_models as language_models_routes,
    )

    app.include_router(upload.router)
    app.include_router(process.router)
    app.include_router(manual_overrides.router)
    app.include_router(preview.router)
    app.include_router(download.router)
    app.include_router(session.router)
    app.include_router(detector.router)
    app.include_router(language.router)
    app.include_router(language_models_routes.router)
    app.include_router(about.router)
    app.include_router(lifecycle.router)


