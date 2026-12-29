# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Jerarquía de excepciones para la biblioteca principal de yoltech.

Todas las excepciones públicas heredan de :class:`YoltechError`. Las personas que llaman deben
capte esta base cuando quieran convertir fallas de yoltech en errores de UI
sin filtrar detalles internos.
"""

from __future__ import annotations


class YoltechError(RuntimeError):
    """Clase base para todos los errores de yoltech."""


class UnsupportedFormatError(YoltechError):
    """El formato del archivo de entrada no es compatible (por ejemplo, no docx/pdf/xlsx)."""


class EncryptedFileError(YoltechError):
    """El archivo de entrada está cifrado o protegido con IRM y no se puede procesar."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: encrypted file rejected — {reason}")
        self.path = path
        self.reason = reason


class OcrUnavailableError(YoltechError):
    """Se requiere OCR local para las páginas PDF escaneadas, pero no está disponible."""

    def __init__(
        self,
        *,
        missing_executable: bool = False,
        missing_languages: tuple[str, ...] = (),
    ) -> None:
        self.missing_executable = missing_executable
        self.missing_languages = missing_languages
        if missing_executable:
            super().__init__(
                "el motor de OCR (RapidOCR) no está disponible: "
                "verifique que el paquete rapidocr-onnxruntime esté instalado "
                "y que los modelos ONNX estén presentes"
            )
        elif missing_languages:
            missing = ", ".join(missing_languages)
            super().__init__(
                "el motor de OCR no cubre los idiomas requeridos: " + missing
            )
        else:
            super().__init__("el entorno de ejecución del OCR no está disponible")


class ParseError(YoltechError):
    """No se pudo analizar el archivo de entrada."""


class WriteError(YoltechError):
    """No se pudo escribir el archivo de salida."""
