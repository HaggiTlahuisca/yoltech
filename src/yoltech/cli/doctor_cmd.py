# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""``yolt doctor`` — verificación rápida del estado del entorno.

Cada verificación codifica una condición de estado desactualizado que se
presentó en producción: Python fuera de rango, distribución
faltante, archivo de fallo previo
al renombrado que oculta el aviso de actualización y sonda de red rota. Ejecútelo
antes de instalar en equipos piloto y ante cualquier reporte de soporte del tipo
"el aviso muestra sin conexión".

Código de salida: 0 si todas las verificaciones pasan, 1 si alguna falla. Las
advertencias no cambian el código de salida, para que el comando sea cómodo en scripts.
"""

from __future__ import annotations

import argparse
import enum
import io
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

from yoltech.core.errors import OcrUnavailableError
from yoltech.core.ocr.runtime import require_rapidocr


class Status(enum.Enum):
    OK = "✓"
    WARN = "?"
    FAIL = "✗"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    message: str


@dataclass(frozen=True)
class Check:
    name: str
    fn: Callable[..., CheckResult]
    requires_network: bool = False


# ---------- verificaciones individuales ----------


def check_python_in_range() -> CheckResult:
    """Python debe estar en ``>=3.11,<3.13`` (rango soportado por Yoltech)."""

    major, minor = sys.version_info[:2]
    label = f"Python {major}.{minor}"
    if major != 3 or minor < 11:
        return CheckResult(
            name="python-in-range",
            status=Status.FAIL,
            message=f"{label}: por debajo del mínimo 3.11 (ver requires-python en pyproject.toml).",
        )
    if minor >= 13:
        return CheckResult(
            name="python-in-range",
            status=Status.FAIL,
            message=(
                f"{label}: por encima del límite 3.12 soportado por Yoltech. "
                "Reinstale "
                "con Python 3.12 (ver README)."
            ),
        )
    return CheckResult(
        name="python-in-range",
        status=Status.OK,
        message=f"{label} (en el rango soportado >=3.11,<3.13).",
    )


def check_project_installed() -> CheckResult:
    """Verifica que el paquete yoltech se importe desde el directorio del proyecto."""

    try:
        import yoltech
    except ImportError as exc:
        return CheckResult(
            name="yoltech",
            status=Status.FAIL,
            message=f"No se puede importar yoltech: {exc}. Ejecuta desde la carpeta del proyecto.",
        )
    return CheckResult(
        name="yoltech",
        status=Status.OK,
        message=f"yoltech {yoltech.__version__} cargado desde {Path(yoltech.__file__).parent}.",
    )


_OCR_INSTALL_GUIDANCE = (
    "El motor de OCR viaja dentro de la aplicación; si esta verificación falla, "
    "reinstale Yoltech o verifique que el paquete rapidocr-onnxruntime esté "
    "presente en el entorno, y vuelva a ejecutar `yolt doctor --no-network`."
)


def check_ocr_runtime() -> CheckResult:
    try:
        runtime = require_rapidocr()
    except OcrUnavailableError as exc:
        return CheckResult(
            name="ocr-runtime",
            status=Status.WARN,
            message=f"OCR no disponible: {exc}. {_OCR_INSTALL_GUIDANCE}",
        )
    return CheckResult(
        name="ocr-runtime",
        status=Status.OK,
        message=f"RapidOCR {runtime.version} disponible (modelos ONNX cargados).",
    )


def check_network_probe() -> CheckResult:
    url = os.environ.get("YOLTECH_VERSION_URL", "")
    if not url:
        return CheckResult(
            name="network",
            status=Status.WARN,
            message="YOLTECH_VERSION_URL no configurada; la comprobación de actualización está desactivada.",
        )
    try:
        response = httpx.get(url, timeout=2.0)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return CheckResult(
            name="network",
            status=Status.WARN,
            message=f"No se puede alcanzar {url} (sin conexión o DNS); el aviso de actualización no aparecerá.",
        )
    return CheckResult(
        name="network",
        status=Status.OK,
        message=f"{url} disponible, anuncia la versión {payload.get('version', '?')}.",
    )


# ---------- agregador ----------


# Inmutable para que el valor por defecto de los argumentos no pueda modificarse por accidente.
_ALL_CHECKS: tuple[Check, ...] = (
    Check("python-in-range", lambda **_: check_python_in_range()),
    Check("yoltech", lambda **_: check_project_installed()),
    Check("ocr-runtime", lambda **_: check_ocr_runtime()),
    Check("network", lambda **_: check_network_probe(), requires_network=True),
)


def _ensure_utf8_stdout() -> None:
    """Fuerza stdout a UTF-8 para que los íconos ✓/?/✗ se vean en Windows.

    Python 3.11/3.12 todavía usan cp1252 como valor predeterminado de ``sys.stdout``
    en Windows (PEP 686 se pospuso a 3.15). Escribir los íconos Unicode de estado
    provoca ``UnicodeEncodeError`` a menos que el operador defina antes ``PYTHONUTF8=1``.
    Aquí se reconfigura para que el comando funcione en cualquier equipo sin ajustes
    de entorno. No hace nada si stdout no es un ``TextIOWrapper`` (por ejemplo, un
    StringIO capturado en las pruebas).
    """

    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def run(argv: list[str], *, checks: Sequence[Check] = _ALL_CHECKS) -> int:
    _ensure_utf8_stdout()

    parser = argparse.ArgumentParser(prog="yolt doctor")
    parser.add_argument(
        "--no-network",
        action="store_true",
        help="omite las verificaciones que requieren red (úselo en equipos sin conexión o en CI).",
    )
    args = parser.parse_args(argv)

    exit_code = 0
    for check in checks:
        if args.no_network and check.requires_network:
            continue
        result = check.fn()
        print(f"{result.status.value} {result.name}: {result.message}")
        if result.status is Status.FAIL:
            exit_code = 1
    return exit_code
