# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Estado de red e indicador de actualización (sonda de versión)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

import httpx
from packaging.version import InvalidVersion, Version

import yoltech

logger = logging.getLogger(__name__)

# Sin URL por defecto: la sonda solo consulta si se configura YOLTECH_VERSION_URL.
_DEFAULT_VERSION_URL = ""
_TIMEOUT_SECONDS = 2.0


@dataclass(frozen=True)
class NetworkStatus:
    state: str
    indicator: str
    banner: str
    latest_version: str | None = None
    update_payload: dict[str, Any] | None = None

    @property
    def update_available(self) -> bool:
        return self.state == "update_available"

    @property
    def color(self) -> str:
        return {
            "online_uptodate": "green",
            "update_available": "blue",
            "update_failed": "amber",
            "offline": "amber",
        }.get(self.state, "red")

    @property
    def label_key(self) -> str:
        return {
            "online_uptodate": "network.online_uptodate",
            "update_available": "network.update_available",
            "update_failed": "network.update_failed",
            "offline": "network.offline_ok",
        }.get(self.state, "network.no_network")


def probe(*, version_url: str | None = None) -> NetworkStatus:
    """Consulta el JSON de versión y devuelve el estado del banner de actualización."""

    if os.environ.get("YOLTECH_NO_UPDATE_CHECK") == "1":
        return offline_status()

    url = version_url or os.environ.get("YOLTECH_VERSION_URL", _DEFAULT_VERSION_URL)
    if not url:
        return offline_status()
    try:
        response = httpx.get(url, timeout=_TIMEOUT_SECONDS)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            return offline_status()
        # El esquema v1 usa la clave ``version``; ``latest`` se acepta por compatibilidad.
        latest_str = str(data.get("version") or data.get("latest") or "").strip()
    except (httpx.HTTPError, ValueError, TypeError):
        return offline_status()

    try:
        current = Version(yoltech.__version__)
    except InvalidVersion as exc:
        logger.warning("versión local inválida (%r): %s", yoltech.__version__, exc)
        return offline_status()

    try:
        latest = Version(latest_str)
    except InvalidVersion as exc:
        logger.warning("versión remota inválida desde %s (%r): %s", url, latest_str, exc)
        return offline_status()

    if latest > current:
        return NetworkStatus(
            state="update_available",
            indicator="blue",
            banner=f"Nueva versión disponible: {latest_str}",
            latest_version=latest_str,
            update_payload=data,
        )
    return NetworkStatus(
        state="online_uptodate",
        indicator="green",
        banner="Yoltech está actualizado",
        latest_version=latest_str,
        update_payload=data,
    )


def offline_status() -> NetworkStatus:
    return NetworkStatus(
        state="offline",
        indicator="amber",
        banner="Sin conexión: la comprobación de actualización no está disponible",
    )


def current_status(app: Any | None = None) -> NetworkStatus:
    """Devuelve el estado del app sin hacer trabajo de red por petición."""

    if app is None:
        return offline_status()
    state_obj = getattr(app, "state", None)
    network = getattr(state_obj, "network_status", None)
    failure = getattr(state_obj, "update_failure", None)
    if isinstance(failure, dict):
        reason = failure.get("reason")
        if isinstance(reason, str) and reason:
            # Ejecución desde código fuente, no instalada: no es un fallo.
            if "not installed" in reason:
                return offline_status()
            # Si hay una versión nueva disponible, se muestra en lugar del fallo.
            if isinstance(network, NetworkStatus) and network.update_available:
                return network
            short = reason.splitlines()[0].strip()
            if len(short) > 80:
                short = short[:77] + "…"
            return NetworkStatus(
                state="update_failed",
                indicator="amber",
                banner=short,
            )
    if isinstance(network, NetworkStatus):
        return network
    return offline_status()
