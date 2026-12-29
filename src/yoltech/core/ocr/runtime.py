# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Sondeo del runtime OCR local basado en RapidOCR (ONNX Runtime)."""

from __future__ import annotations

from dataclasses import dataclass

from yoltech.core.errors import OcrUnavailableError


@dataclass(frozen=True)
class RapidOcrRuntime:
    """Runtime OCR local resuelto (motor RapidOCR inicializado)."""

    engine: object
    version: str


def require_rapidocr() -> RapidOcrRuntime:
    """Devuelve el motor RapidOCR inicializado o lanza OcrUnavailableError.

    No hay ejecutable externo ni datos de idioma
    que sondar: los modelos ONNX viajan dentro del paquete
    ``rapidocr-onnxruntime``. Si el paquete no está instalado (o no se pudo
    empaquetar en el exe), el OCR no está disponible.
    """
    try:
        from rapidocr_onnxruntime import RapidOCR  # noqa: PLC0415
    except ImportError as exc:
        raise OcrUnavailableError(missing_executable=True) from exc
    try:
        engine = RapidOCR()
    except Exception as exc:  # modelos corruptos o runtime ONNX roto
        raise OcrUnavailableError() from exc
    return RapidOcrRuntime(engine=engine, version=_engine_version())


def _engine_version() -> str:
    try:
        import importlib.metadata  # noqa: PLC0415

        return importlib.metadata.version("rapidocr-onnxruntime")
    except Exception:
        return "rapidocr-onnxruntime"