# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Ciclo de vida de la aplicación web con reconocimiento de pestañas.

Un servidor FastAPI local de un solo usuario no tiene por qué sobrevivir a la pestaña del navegador
fue lanzado para: los pilotos no saben cómo matar procesos, y el modelo de idioma
Tiene ~500 MB de RAM. Este módulo le da al navegador una manera de decirle al
servidor "Me fui" para que el servidor pueda apagarse por sí solo limpiamente.

Mecanismo
---------

El navegador hace dos cosas en paralelo:

* envía un JSON ``POST /heartbeat`` cada ``_HEARTBEAT_INTERVAL_SECONDS``
  con su ID de pestaña;
* envía un JSON ``POST /disconnect`` a través de ``navigator.sendBeacon`` en
  ``ocultar página`` (que se activa al cerrar la pestaña, alejarse y actualizar la pestaña).

El servidor mantiene dos partes de estado:

* ``_active_tabs``: un conjunto de identificadores de pestañas actualmente considerados activos. un latido del corazón
  agrega una identificación de pestaña; una desconexión lo elimina.
* ``_last_heartbeat_at``: marca de tiempo monótona del latido más reciente
  desde cualquier pestaña.

Una tarea asíncrona en segundo plano se activa cada ``_CHECK_INTERVAL_SECONDS`` y
inspecciona el estado:

1. Si ``_active_tabs`` está vacío Y al menos ``_BEACON_GRACE_SECONDS`` tiene
   transcurrido desde la última desconexión (por lo que una actualización tiene tiempo para volver a registrarse)
   la pestaña), activa el apagado elegante.
2. Si ``_last_heartbeat_at`` es anterior a ``_HEARTBEAT_TIMEOUT_SECONDS``
   (cubre pestaña bloqueada, cierre del navegador, interrupción de la red), activación elegante
   apagado — independientemente de ``_active_tabs``.

El cierre elegante envía ``SIGTERM`` al proceso actual; mangos de uvicornio
eso, finaliza cualquier solicitud HTTP en vuelo y sale con el código 0.

Regla de procesamiento atómico
----------------------

Si alguna ranura de documento en la sesión actual es ``status == "procesando"``,
el cierre se aplaza. El usuario cerró la pestaña pero hay una canalización en segundo plano.
todavía funcionando; matarlo perdería la salida por la que el usuario regresó.
Una vez que se completa el procesamiento, se vuelve a evaluar la siguiente marca ``_check_loop``.

Período de gracia inicial
--------------------

``_last_heartbeat_at`` se establece en la hora de inicio del proceso. el
``_HEARTBEAT_TIMEOUT_SECONDS`` de gracia significa incluso si el navegador nunca
realiza una única solicitud (por ejemplo, CLI inicia el navegador, el usuario lo cierra)
instantáneamente), el servidor espera el tiempo de espera completo antes de apagarse.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import APIRouter, Request

router = APIRouter()
_log = logging.getLogger(__name__)

# --- Tunables -----------------------------------------------------------------

# El navegador envía un latido en este intervalo. Se activa el bucle de verificación del lado del servidor
# a la misma cadencia. 30 segundos es lo suficientemente corto como para detectar el cierre de pestañas dentro de un
# minuto en la ruta de tiempo de espera, tiempo suficiente para no inundar el registro de acceso.
_HEARTBEAT_INTERVAL_SECONDS: float = 30.0

# Marca del bucle de verificación del servidor. Independiente de la cadencia de latidos del navegador;
# vinculado a él aquí para mayor claridad.
_CHECK_INTERVAL_SECONDS: float = 30.0

# Si no hay latidos en este tiempo → suponga que el navegador se cerró de forma abrupta (fallo o
# cierre forzado, sin el aviso de pagehide). 30 minutos evita terminar la sesión por suspender el
# equipo o por que el navegador congele o descarte una pestaña en segundo plano; cambiar de
# pestaña o de ventana nunca cuenta como cierre.
_HEARTBEAT_TIMEOUT_SECONDS: float = 1800.0

# Después de una desconexión provocada por "ocultar página", espere este tiempo antes de
# apagándose. Al actualizar una pestaña se activa "ocultar página" E inmediatamente
# lo vuelve a abrir; Si la nueva pestaña late dentro de la ventana de gracia, cierre
# is cancelled.
_BEACON_GRACE_SECONDS: float = 10.0


@dataclass
class LifecycleState:
    """Estado de tiempo de ejecución mutable para la detección de cierre de pestañas.

    Vive en ``app.state`` en lugar de como un dictado a nivel de módulo, por lo que es múltiple
    Las instancias de prueba de la aplicación no comparten el estado.
    """

    active_tabs: set[str] = field(default_factory=set)
    last_heartbeat_at: float = field(default_factory=time.monotonic)
    last_disconnect_at: float | None = None
    shutdown_requested: bool = False
    # La tarea asíncrona que ejecuta ``_check_loop``. Almacenado en estado para que el
    # El manejador de vida útil ``shutdown`` puede cancelarlo limpiamente.
    check_task: asyncio.Task[None] | None = None


def init_state(app) -> LifecycleState:
    """Adjunte un ``LifecycleState`` nuevo a ``app.state.lifecycle``."""

    state = LifecycleState()
    app.state.lifecycle = state
    return state


# --- HTTP routes --------------------------------------------------------------


@router.post("/heartbeat")
async def heartbeat(request: Request) -> dict[str, str]:
    """Mark a tab as live.

    Body: JSON ``{"tab_id": "<uuid>"}``. The body is intentionally tiny so
    that the cost of polling does not show up in pilot bandwidth numbers.
    """

    state: LifecycleState = request.app.state.lifecycle
    payload = await _read_tab_id(request)
    tab_id = payload.get("tab_id", "")
    if isinstance(tab_id, str) and tab_id:
        state.active_tabs.add(tab_id)
    state.last_heartbeat_at = time.monotonic()
    # Un latido que aterriza dentro de la ventana de gracia de la baliza debe cancelarse.
    # el cierre pendiente: el mismo navegador ha vuelto (actualización de pestaña).
    state.last_disconnect_at = None
    return {"status": "ok"}


@router.post("/disconnect")
async def disconnect(request: Request) -> dict[str, str]:
    """Mark a tab as gone.

    Browsers send this via ``navigator.sendBeacon`` from a ``pagehide``
    handler. ``sendBeacon`` always uses ``POST`` and is best-effort: if
    the browser is killed (-9), we never see it, and the timeout path
    takes over.
    """

    state: LifecycleState = request.app.state.lifecycle
    payload = await _read_tab_id(request)
    tab_id = payload.get("tab_id", "")
    if isinstance(tab_id, str) and tab_id:
        state.active_tabs.discard(tab_id)
    if not state.active_tabs:
        state.last_disconnect_at = time.monotonic()
    return {"status": "ok"}


# --- Background check loop ----------------------------------------------------


async def _check_loop(app) -> None:
    """Periodically inspect lifecycle state and trigger shutdown.

    Reads tunables at iteration time so tests can patch them.
    """

    from yoltech.webapp import lifecycle as _self

    while True:
        await asyncio.sleep(_self._CHECK_INTERVAL_SECONDS)
        if _should_shut_down(app):
            _request_shutdown(app)
            return


def _should_shut_down(app) -> bool:
    """Devuelve True si el servidor debe cerrarse ahora."""

    state: LifecycleState = app.state.lifecycle
    if state.shutdown_requested:
        return False
    # El iniciador nativo posee la vida útil del backend a través de una tubería principal-stdin.
    # Los temporizadores de WKWebView pueden pausarse en App Nap, por lo que los latidos no son válidos
    # señal de vida para la distribución de Mac.
    if bool(getattr(app.state, "mac_app", False)):
        return False
    if _has_processing_slot(app):
        return False

    now = time.monotonic()

    # Revisión del PR #41 (medio): si acaba de llegar una desconexión, posponga la
    # rama de tiempo de espera de latido para que una actualización tenga toda su gracia de baliza
    # ventana para conseguir un nuevo latido del corazón. Sin esta guardia, un rancio
    # ``last_heartbeat_at`` (por ejemplo, suspensión de la computadora portátil + 5 min) más una llegada
    # la desconexión se cerraría dentro de la ventana de gracia a través del
    # rama de tiempo de espera, matando al servidor antes de que la pestaña recargada
    # primer latido. La rama de gracia de baliza de abajo todavía se dispara una vez
    # la ventana en sí transcurre, por lo que esto es puramente un "prefiero lo más
    # specific signal" guard.
    if (
        state.last_disconnect_at is not None
        and now - state.last_disconnect_at < _BEACON_GRACE_SECONDS
    ):
        return False

    # Ruta de baliza: todas las pestañas desaparecieron, la ventana de gracia transcurrió.
    if (
        not state.active_tabs
        and state.last_disconnect_at is not None
        and now - state.last_disconnect_at >= _BEACON_GRACE_SECONDS
    ):
        _log.info("lifecycle: all tabs disconnected, shutting down")
        return True

    # Ruta de tiempo de espera del latido: la pestaña probablemente falló, el navegador se cerró o
    # network outage longer than our patience.
    if now - state.last_heartbeat_at >= _HEARTBEAT_TIMEOUT_SECONDS:
        _log.info(
            "lifecycle: no heartbeat for %.0fs, shutting down",
            now - state.last_heartbeat_at,
        )
        return True

    return False


def _has_processing_slot(app) -> bool:
    """Atomic-processing rule: any slot mid-pipeline blocks shutdown."""

    session_manager = getattr(app.state, "session_manager", None)
    if session_manager is None:
        return False
    try:
        session = session_manager.current()
    except RuntimeError:
        # Aún no se ha inicializado ninguna sesión: no hay nada que proteger.
        return False
    return any(slot.status == "processing" for slot in getattr(session, "documents", {}).values())


def end_session(app) -> None:
    """Borra todos los datos de la sesión: documentos, máscaras, tokens y directorio temporal.

    Se llama justo antes de terminar el proceso. Lo usan el botón "Salir" y el cierre automático.
    """

    session_manager = getattr(app.state, "session_manager", None)
    if session_manager is not None:
        session_manager.cleanup()
    pid_file = getattr(app.state, "pid_file", None)
    if pid_file is not None:
        Path(pid_file).unlink(missing_ok=True)


def _request_shutdown(app) -> None:
    """Termina la sesión y envía SIGTERM al proceso para un apagado limpio de uvicorn."""

    state: LifecycleState = app.state.lifecycle
    state.shutdown_requested = True
    # En Windows os.kill(SIGTERM) termina el proceso sin ejecutar ``finally``, así que los datos
    # se borran antes de enviar la señal.
    end_session(app)
    os.kill(os.getpid(), signal.SIGTERM)


# --- Helpers ------------------------------------------------------------------


async def _read_tab_id(request: Request) -> dict[str, object]:
    """Parse JSON body from a heartbeat or disconnect request.

    ``navigator.sendBeacon`` posts a ``Blob`` with a JSON payload; FastAPI's
    ``await request.json()`` handles that the same as a regular POST. We
    tolerate malformed bodies because the tunable is only the tab id, and a
    missing tab id is OK on the heartbeat side (we still bump the timer).
    """

    try:
        payload = await request.json()
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    return payload
