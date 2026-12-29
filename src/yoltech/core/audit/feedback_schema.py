# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Esquema de las bitácoras de retroalimentación (JSONL, sin texto personal).

Cada línea de la bitácora es un evento JSON con el campo ``event``. Los
eventos válidos son ``document_summary``, ``manual_mask_added`` y
``manual_unmask``. Solo se guardan huellas (hashes) y conteos de contexto,
nunca el texto de la entidad.

Las líneas con evento desconocido o con campos inválidos generan ``ValueError``
(``pydantic.ValidationError`` hereda de ``ValueError``). El analizador las omite.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

DocumentFormat = Literal["docx", "xlsx", "pdf", "txt", "md", "csv", "html", "rtf"]
TokenTypeLiteral = str


class _EventBase(BaseModel):
    model_config = ConfigDict(extra="ignore")

    timestamp: datetime


class DocumentSummary(_EventBase):
    """Resumen de un documento procesado, con la estimación de recuperación."""

    event: Literal["document_summary"]
    document_format: str
    language_hint: str | None = None
    recall_estimate: float | None = None
    processing_time_ms: int = 0


class ManualMaskAdded(_EventBase):
    """El usuario enmascaró a mano algo que el detector no encontró."""

    event: Literal["manual_mask_added"]
    document_format: str | None = None
    language_hint: str | None = None
    token_type_chosen_by_user: TokenTypeLiteral
    active_detectors: tuple[str, ...] = ()
    context_hash: str
    context_preceding_3_words: str = ""
    context_following_3_words: str = ""
    context_preceding_hash: str = ""
    context_following_hash: str = ""
    context_preceding_word_count: int = 0
    context_following_word_count: int = 0


class ManualUnmask(_EventBase):
    """El usuario quitó una máscara que el detector había puesto (falso positivo)."""

    event: Literal["manual_unmask"]
    token_type_unmask_reason: TokenTypeLiteral
    context_hash: str


FeedbackEntry = DocumentSummary | ManualMaskAdded | ManualUnmask

_MODELS: dict[str, type[_EventBase]] = {
    "document_summary": DocumentSummary,
    "manual_mask_added": ManualMaskAdded,
    "manual_unmask": ManualUnmask,
}


def parse_feedback_line(line: str) -> FeedbackEntry:
    """Convierte una línea JSONL en el modelo de su evento.

    Lanza ``ValueError`` si la línea no es JSON válido, si el evento es
    desconocido o si faltan campos obligatorios.
    """

    data = json.loads(line)
    if not isinstance(data, dict):
        raise ValueError("la línea de retroalimentación debe ser un objeto JSON")
    model = _MODELS.get(str(data.get("event", "")))
    if model is None:
        raise ValueError(f"evento de retroalimentación desconocido: {data.get('event')!r}")
    return model.model_validate(data)  # type: ignore[return-value]


def default_feedback_log_path(*, day: date | None = None) -> Path:
    """Devuelve la ruta local predeterminada de la bitácora de feedback."""
    selected_day = day or datetime.now(UTC).date()
    return Path.home() / ".yoltech" / "logs" / f"feedback-{selected_day.isoformat()}.jsonl"


def write_feedback_event(
    event: FeedbackEntry,
    path: Path | None = None,
    *,
    ensure_timestamp: bool = True,
) -> Path:
    """Agrega un evento validado a una bitácora JSONL local y devuelve su ruta.

    La función serializa únicamente el modelo de evento ya validado. Crea la carpeta
    de destino si hace falta, usa UTF-8 y fuerza el vaciado del archivo. El archivo se
    abre en modo append; nunca se sobrescribe ni modifica el documento procesado.
    """
    if not isinstance(event, (DocumentSummary, ManualMaskAdded, ManualUnmask)):
        raise TypeError("event debe ser una entrada de feedback validada")

    if ensure_timestamp and event.timestamp.tzinfo is None:
        event = event.model_copy(update={"timestamp": event.timestamp.replace(tzinfo=UTC)})

    log_path = Path(path).expanduser() if path is not None else default_feedback_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    payload = event.model_dump_json(exclude_none=False)
    with log_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return log_path


__all__ = [
    "DocumentFormat",
    "DocumentSummary",
    "FeedbackEntry",
    "ManualMaskAdded",
    "ManualUnmask",
    "TokenTypeLiteral",
    "default_feedback_log_path",
    "parse_feedback_line",
    "write_feedback_event",
]
