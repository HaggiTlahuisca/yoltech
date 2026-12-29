# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Catálogo de modelos de idioma y descarga del modelo de español (capa de webapp).

El modelo de español es el GLiNER multi PII en ONNX de hansa-institute (Apache-2.0):
``model_w4_e4.onnx``, ``tokenizer.json`` y ``gliner_config.json``. Vienen en el repositorio;
si faltan, la interfaz los descarga desde Hugging Face y verifica cada archivo por tamaño y
SHA-256 antes de colocarlo en el directorio del modelo.

La comprobación "instalado" es el ``is_available()`` del paquete de idioma, la misma que usa
el detector, así que el modelo queda activo sin reiniciar en cuanto sus archivos están.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

# ¿Cuánto tiempo puede persistir un estado "en ejecución" antes de que se considere abandonado?
INSTALL_STALE_SECONDS = 900

_HF_BASE_URL = "https://huggingface.co/hansa-institute/gliner_multi_pii-v1-onnx-w4/resolve/main/"
_STAGING_DIR_NAME = ".download"


@dataclass(frozen=True)
class ModelFile:
    """Archivo del modelo con su tamaño y SHA-256 publicados en el repositorio de origen."""

    name: str
    size: int
    sha256: str


MODEL_FILES: tuple[ModelFile, ...] = (
    ModelFile(
        "model_w4_e4.onnx",
        245_661_754,
        "d156092bc39badb9a4a7b01bb11585f2f6069c76c3a9c8ab5bf69ad3294f1453",
    ),
    ModelFile(
        "tokenizer.json",
        16_331_948,
        "914bd3c8fb7b525af9e23b60d0ec7b1248ddb2b99014efd9c02ebeb022f8cab7",
    ),
    ModelFile(
        "gliner_config.json",
        732,
        "69e141f7fe1864e0d81ab0e542c68387d588db62393bcd93b471d54dcf0f5c16",
    ),
)


@dataclass(frozen=True)
class LanguageModel:
    """Un modelo de lenguaje de detección que se muestra en el catálogo."""

    code: str
    name: str


# Catálogo de modelos de idioma: solo español. La clave es el código ISO del paquete
# de idioma registrado en ``core.language.packs.registry``.
CATALOG: dict[str, LanguageModel] = {
    "es": LanguageModel(code="es", name="Español"),
}

_TASKS: dict[str, tuple[threading.Thread, threading.Event]] = {}
_TASKS_LOCK = threading.Lock()


class _Cancelled(Exception):
    """La descarga fue cancelada por el usuario."""


def _pack_installed(code: str) -> bool:
    from yoltech.core.language.packs.registry import default_registry

    pack = default_registry().for_code(code)
    return pack is not None and pack.is_available()


def _model_dir() -> Path:
    """Directorio donde el paquete de español busca sus archivos (se lee en cada llamada)."""

    from yoltech.core.language.packs.spanish import pack

    return pack._MODEL_DIR


def _state_dir() -> Path:
    """Devuelve el directorio que contiene los archivos de estado por idioma.

    El valor predeterminado es ``~/.yoltech``; las pruebas lo redireccionan con la
    variable de entorno ``YOLTECH_STATE_DIR``.
    """

    override = os.environ.get("YOLTECH_STATE_DIR")
    return Path(override) if override else Path.home() / ".yoltech"


def _status_path(code: str) -> Path:
    return _state_dir() / f"language_install_{code}.json"


def available_languages() -> list[dict]:
    """Devuelve una entrada por idioma del catálogo con un indicador de instalación local."""

    return [
        {"code": model.code, "name": model.name, "installed": _pack_installed(model.code)}
        for model in CATALOG.values()
    ]


def read_status(code: str) -> dict | None:
    """Lee el estado más reciente para ``code`` o ``None`` si falta o está dañado."""

    try:
        raw = _status_path(code).read_text(encoding="utf-8")
    except (FileNotFoundError, OSError):
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def reconcile_install_markers() -> list[str]:
    """Elimina marcadores "hecho" cuyo modelo ya no está presente en el paquete.

    Devuelve la lista de códigos de idioma cuyo marcador fue eliminado.
    """

    removed: list[str] = []
    for code in CATALOG:
        status = read_status(code)
        if not status or status.get("state") != "done":
            continue
        if _pack_installed(code):
            continue
        _status_path(code).unlink(missing_ok=True)
        removed.append(code)
    return removed


def is_stale(status: dict | None) -> bool:
    """Devuelve True si un estado "en ejecución" parece abandonado."""

    if not status or status.get("state") != "running":
        return False
    raw = status.get("timestamp")
    if not isinstance(raw, str):
        return True
    try:
        started = datetime.fromisoformat(raw)
    except ValueError:
        return True
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    age = (datetime.now(UTC) - started).total_seconds()
    return age > INSTALL_STALE_SECONDS


def row_view(lang: dict, status: dict | None) -> dict:
    """Asigna una entrada de ``available_languages`` y su estado a un dict de vista de fila.

    ``ui_state`` es uno de:
      - ``installed``: el modelo está presente.
      - ``done_restart``: marcador "hecho" pero el modelo aún no es activo (reintentar).
      - ``running``: descarga en curso (no obsoleta); se muestra el progreso.
      - ``failed``: último intento fallido o descarga obsoleta.
      - ``missing``: no instalado; se ofrece descargarlo.
    """

    state = status.get("state") if status else None
    if lang["installed"]:
        ui_state = "installed"
    elif state == "done":
        ui_state = "done_restart"
    elif state == "running" and not is_stale(status):
        ui_state = "running"
    elif state == "failed" or (state == "running" and is_stale(status)):
        ui_state = "failed"
    else:
        ui_state = "missing"

    return {
        "code": lang["code"],
        "name": lang["name"],
        "installed": lang["installed"],
        "ui_state": ui_state,
        "reason": (status or {}).get("reason"),
        "reason_key": None,
        "install_phase": None,
        "progress_percent": int((status or {}).get("progress") or 0),
        "downloadable": True,
        "mac_app": False,
    }


def language_rows() -> list[dict]:
    """Crea los dicts de vista de filas para cada idioma del catálogo."""

    return [row_view(lang, read_status(lang["code"])) for lang in available_languages()]


_REPLACE_ATTEMPTS = 40
_REPLACE_DELAY_SECONDS = 0.05


def _replace_with_retry(src: Path, dst: Path, *, best_effort: bool) -> None:
    """``os.replace`` reintentado: en Windows falla si un lector tiene abierto ``dst``.

    Con ``best_effort`` (escrituras de progreso) un fallo final se ignora; las escrituras de
    estado terminal lo propagan para que no se pierdan.
    """

    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                if best_effort:
                    return
                raise
            time.sleep(_REPLACE_DELAY_SECONDS)


def _write_status(
    code: str,
    state: str,
    reason: str | None = None,
    progress: int | None = None,
    *,
    best_effort: bool = False,
) -> None:
    payload: dict[str, object] = {
        "code": code,
        "state": state,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if reason is not None:
        payload["reason"] = reason
    if progress is not None:
        payload["progress"] = progress
    path = _status_path(code)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Escritura atómica: un lector nunca debe ver un archivo a medio escribir.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _replace_with_retry(tmp, path, best_effort=best_effort)


def _download_model(code: str, cancel: threading.Event) -> None:
    """Descarga, verifica y coloca los archivos del modelo. Corre en un hilo propio."""

    model_dir = _model_dir()
    staging = model_dir / _STAGING_DIR_NAME
    total = sum(model.size for model in MODEL_FILES)
    done = 0
    last_pct = -1
    try:
        staging.mkdir(parents=True, exist_ok=True)
        with httpx.Client(
            follow_redirects=True, timeout=httpx.Timeout(15.0, read=120.0)
        ) as client:
            for model in MODEL_FILES:
                part = staging / f"{model.name}.part"
                digest = hashlib.sha256()
                written = 0
                with client.stream("GET", _HF_BASE_URL + model.name) as resp:
                    resp.raise_for_status()
                    with part.open("wb") as fh:
                        for chunk in resp.iter_bytes(1024 * 1024):
                            if cancel.is_set():
                                raise _Cancelled()
                            fh.write(chunk)
                            digest.update(chunk)
                            written += len(chunk)
                            done += len(chunk)
                            pct = min(99, done * 100 // total)
                            if pct != last_pct:
                                last_pct = pct
                                _write_status(code, "running", progress=pct, best_effort=True)
                if written != model.size or digest.hexdigest() != model.sha256:
                    raise ValueError("digest_mismatch")
        for model in MODEL_FILES:
            (staging / f"{model.name}.part").replace(model_dir / model.name)
        _write_status(code, "done")
    except _Cancelled:
        _status_path(code).unlink(missing_ok=True)
    except Exception as exc:  # el motivo queda sin datos del usuario ni rutas
        try:
            _write_status(
                code, "failed", reason=f"No se pudo descargar el modelo ({type(exc).__name__})."
            )
        except OSError:
            pass  # sin estado escrito, la fila queda obsoleta y ofrece reintentar
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        with _TASKS_LOCK:
            _TASKS.pop(code, None)


def start_install(code: str) -> None:
    """Inicia la descarga del modelo ``code`` en un hilo y regresa de inmediato.

    No hace nada si el modelo ya está presente o si una descarga ya está en curso.
    Lanza ``ValueError`` si ``code`` no está en el catálogo.
    """

    if code not in CATALOG:
        raise ValueError(f"unknown language: {code}")
    if _pack_installed(code):
        return
    with _TASKS_LOCK:
        active = _TASKS.get(code)
        if active is not None and active[0].is_alive():
            return
        cancel = threading.Event()
        _write_status(code, "running", progress=0)
        thread = threading.Thread(
            target=_download_model,
            args=(code, cancel),
            name=f"language-download-{code}",
            daemon=True,
        )
        _TASKS[code] = (thread, cancel)
    thread.start()


def cancel_install(code: str) -> None:
    """Pide cancelar la descarga en curso del modelo ``code``.

    Lanza ``ValueError`` si ``code`` no está en el catálogo.
    """

    if code not in CATALOG:
        raise ValueError(f"unknown language: {code}")
    with _TASKS_LOCK:
        active = _TASKS.get(code)
    if active is not None:
        active[1].set()
    else:
        _status_path(code).unlink(missing_ok=True)
