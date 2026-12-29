# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Preferencias de usuario persistentes para la aplicación web local.

El modo estricto, el enmascaramiento de importe monetario y las preferencias de la interfaz de usuario de la aplicación nativa de Mac se almacenan en
``~/.yoltech/settings.json`` para que sobrevivan a los reinicios. Esta es una aplicación web/UI
preocupación, nunca uno ``núcleo``: el ``núcleo`` permanece libre de suposiciones sobre el estado del disco.

La ubicación se puede anular con ``YOLTECH_SETTINGS_PATH`` (utilizado por las pruebas
para que nunca toquen el directorio de inicio real). Todas las lecturas son tolerantes: una falta
o el archivo corrupto vuelve a los valores predeterminados en lugar de recuperarse.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

_DEFAULT_PATH = Path.home() / ".yoltech" / "settings.json"
_SUPPORTED_UI_LANGUAGES = frozenset({"es"})
_SUPPORTED_SETTINGS_PANES = frozenset({"detection", "languages", "updates", "privacy"})
_SUPPORTED_PDF_REDUCE_PROFILES = frozenset({"screen", "print"})


def settings_path() -> Path:
    override = os.environ.get("YOLTECH_SETTINGS_PATH")
    return Path(override) if override else _DEFAULT_PATH


def load_settings() -> dict:
    path = settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def load_strict_mode() -> bool:
    return bool(load_settings().get("strict_mode", False))


def save_strict_mode(value: bool) -> None:
    _save_setting("strict_mode", bool(value))


def load_mask_amounts() -> bool:
    return bool(load_settings().get("mask_amounts", False))


def save_mask_amounts(value: bool) -> None:
    _save_setting("mask_amounts", bool(value))


def load_mask_public_entities() -> bool:
    return bool(load_settings().get("mask_public_entities", False))


def save_mask_public_entities(value: bool) -> None:
    _save_setting("mask_public_entities", bool(value))


def load_pdf_black_box() -> bool:
    return bool(load_settings().get("pdf_black_box", True))


def save_pdf_black_box(value: bool) -> None:
    _save_setting("pdf_black_box", bool(value))


def load_pdf_reduce_enabled() -> bool:
    return bool(load_settings().get("pdf_reduce_enabled", True))


def save_pdf_reduce_enabled(value: bool) -> None:
    _save_setting("pdf_reduce_enabled", bool(value))


def load_pdf_reduce_profile() -> str:
    value = load_settings().get("pdf_reduce_profile", "print")
    return value if isinstance(value, str) and value in _SUPPORTED_PDF_REDUCE_PROFILES else "print"


def save_pdf_reduce_profile(value: str) -> None:
    if value not in _SUPPORTED_PDF_REDUCE_PROFILES:
        raise ValueError(f"perfil de reducción PDF no compatible: {value}")
    _save_setting("pdf_reduce_profile", value)


def load_ui_language() -> str | None:
    value = load_settings().get("ui_language")
    return value if isinstance(value, str) and value in _SUPPORTED_UI_LANGUAGES else None


def save_ui_language(value: str) -> None:
    if value not in _SUPPORTED_UI_LANGUAGES:
        raise ValueError(f"idioma de interfaz no compatible: {value}")
    _save_setting("ui_language", value)


def load_settings_pane() -> str:
    value = load_settings().get("settings_pane")
    return value if value in _SUPPORTED_SETTINGS_PANES else "detection"


def save_settings_pane(value: str) -> None:
    if value not in _SUPPORTED_SETTINGS_PANES:
        raise ValueError(f"panel de configuración no compatible: {value}")
    _save_setting("settings_pane", value)


def _save_setting(key: str, value: object) -> None:
    path = settings_path()
    data = load_settings()
    data[key] = value
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass

    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
