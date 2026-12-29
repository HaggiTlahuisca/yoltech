# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Estado de los modelos de idioma incluidos en la app de Mac.

El modelo de español (GLiNER en ONNX: ``model_w4_e4.onnx`` y ``tokenizer.json``)
viaja dentro del paquete de Yoltech. No hay descargas en tiempo de ejecución: este
módulo solo informa si esos archivos están presentes para la interfaz de ajustes.
"""

from __future__ import annotations

from yoltech.core.language.packs.registry import default_registry

BUNDLED_LANGUAGE_CODES: tuple[str, ...] = ("es",)
_LABEL_KEYS: dict[str, str] = {"es": "settings.lang.spanish"}


class ModelInstallError(RuntimeError):
    """Operación de descarga, cancelación o borrado no aplicable: el modelo viene incluido."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def bundled_language_ready(code: str) -> bool:
    """Indica si los archivos del modelo del idioma ``code`` están presentes."""

    pack = default_registry().for_code(code)
    return pack is not None and pack.is_available()


class MacModelManager:
    """Informa del estado de los modelos incluidos; no descarga ni borra nada."""

    def row(self, code: str) -> dict[str, object]:
        if code not in BUNDLED_LANGUAGE_CODES:
            raise ValueError(f"unknown language: {code}")
        installed = bundled_language_ready(code)
        return {
            "code": code,
            "label_key": _LABEL_KEYS[code],
            "installed": installed,
            "ui_state": "installed" if installed else "missing",
            "install_phase": None,
            "reason_code": None,
            "reason_key": None if installed else "settings.lang.missing_bundled",
            "downloaded": 0,
            "download_total": 0,
            "progress_percent": 0,
            "installed_size": 0,
            "installed_size_label": "",
            "download_size": 0,
            "download_size_label": "",
            "downloadable": False,
            "mac_app": False,
        }

    def rows(self) -> list[dict[str, object]]:
        return [self.row(code) for code in BUNDLED_LANGUAGE_CODES]

    def has_installed_model(self) -> bool:
        return any(bundled_language_ready(code) for code in BUNDLED_LANGUAGE_CODES)

    def start(self, code: str) -> None:
        self.row(code)
        raise ModelInstallError("bundled_model")

    def cancel(self, code: str) -> None:
        self.row(code)
        raise ModelInstallError("bundled_model")

    def remove(self, code: str) -> None:
        self.row(code)
        raise ModelInstallError("bundled_model")
