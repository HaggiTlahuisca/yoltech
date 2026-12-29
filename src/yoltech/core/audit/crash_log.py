# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Escritor de registros de fallos: consulte las especificaciones técnicas §20.

Las cargas útiles de fallas omiten intencionalmente mensajes de excepción porque pueden contener
texto del documento sin formato. El rastreo está representado únicamente por un hash SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

_LOG_DIR = Path.home() / ".yoltech" / "logs"


class CrashEntry(BaseModel):
    """Evento de bloqueo sin PII escrito en ``crash-YYYY-MM-DD.jsonl``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event: Literal["crash"] = "crash"
    timestamp: datetime
    yoltech_version: str
    session_id: str
    phase: str
    error_type: str
    traceback_hash: str
    document_format: Literal["docx", "pdf", "xlsx", "txt", "md", "csv", "html", "rtf"] | None = None


def write_crash(
    *,
    session_id: str,
    phase: str,
    exc: BaseException,
    document_format: Literal["docx", "pdf", "xlsx", "txt", "md", "csv", "html", "rtf"]
    | None = None,
    app_version: str = "0.0.0",
) -> Path:
    """Append one crash event without raw exception text."""

    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC)
    entry = CrashEntry(
        timestamp=timestamp,
        yoltech_version=app_version,
        session_id=session_id,
        phase=phase,
        error_type=type(exc).__name__,
        traceback_hash=_traceback_hash(exc),
        document_format=document_format,
    )
    log_path = _LOG_DIR / f"crash-{timestamp.date().isoformat()}.jsonl"
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(entry.model_dump_json() + "\n")
    return log_path


def _traceback_hash(exc: BaseException) -> str:
    payload = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).encode()
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"


def write_processing_event(
    *,
    session_id: str,
    document_format: str | None,
    entity_count: int,
    warning_codes: list[str],
    success: bool,
    app_version: str = "0.0.0",
) -> Path:
    """Registra el resultado del procesamiento sin PII ni ruta/nombre del archivo."""
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC)
    payload = {
        "event": "processing",
        "timestamp": timestamp.isoformat(),
        "yoltech_version": app_version,
        "session_id": session_id,
        "document_format": document_format,
        "entity_count": entity_count,
        "warning_codes": sorted(set(warning_codes)),
        "success": success,
    }
    log_path = _LOG_DIR / f"processing-{timestamp.date().isoformat()}.jsonl"
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
    return log_path
