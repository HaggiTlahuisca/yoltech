# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Configuración del sistema de registro dual (archivos .log y .jsonl)."""

from __future__ import annotations

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_LOG_DIR = Path.home() / ".yoltech" / "logs"


class JsonlFormatter(logging.Formatter):
    """Formateador de registros en líneas JSON (.jsonl)."""

    def format(self, record: logging.LogRecord) -> str:
        data: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "file": record.filename,
            "line": record.lineno,
            "func": record.funcName,
        }
        if record.exc_info:
            data["exception"] = "".join(traceback.format_exception(*record.exc_info))
        if hasattr(record, "session_id"):
            data["session_id"] = getattr(record, "session_id")
        if hasattr(record, "doc_id"):
            data["doc_id"] = getattr(record, "doc_id")
        return json.dumps(data, ensure_ascii=False)


def get_log_dir() -> Path:
    _LOG_DIR.mkdir(parents=True, exist_ok=True)
    return _LOG_DIR


def setup_logging(level: int = logging.INFO) -> None:
    """Configura consola, bitácoras generales, JSONL y una bitácora legible de errores."""
    log_dir = get_log_dir()
    today_str = datetime.now(UTC).strftime("%Y-%m-%d")

    log_file_path = log_dir / f"yoltech-{today_str}.log"
    jsonl_file_path = log_dir / f"yoltech-{today_str}.jsonl"
    error_file_path = log_dir / f"yoltech-errores-{today_str}.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Evitar duplicar manejadores si ya están configurados
    if getattr(root_logger, "_yoltech_configured", False):
        return

    # 1. Manejador de archivo de texto plano (.log)
    file_handler = logging.FileHandler(log_file_path, encoding="utf-8")
    file_handler.setLevel(level)
    file_formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s:%(lineno)d | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_formatter)

    # 2. Manejador de archivo de líneas JSON (.jsonl)
    jsonl_handler = logging.FileHandler(jsonl_file_path, encoding="utf-8")
    jsonl_handler.setLevel(level)
    jsonl_handler.setFormatter(JsonlFormatter())

    # Bitácora separada para lectura humana. Incluye el traceback completo de los
    # errores registrados sin mezclarlo con los mensajes informativos normales.
    error_handler = logging.FileHandler(error_file_path, encoding="utf-8")
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)s:%(lineno)d | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    # 3. Manejador de consola (stdout)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(level)
    console_handler.setFormatter(file_formatter)

    root_logger.addHandler(file_handler)
    root_logger.addHandler(jsonl_handler)
    root_logger.addHandler(error_handler)
    root_logger.addHandler(console_handler)

    setattr(root_logger, "_yoltech_configured", True)
    def _uncaught_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logging.getLogger("yoltech.unhandled").critical(
            "Excepción no controlada",
            exc_info=(exc_type, exc_value, exc_traceback),
        )
        sys.__excepthook__(exc_type, exc_value, exc_traceback)

    sys.excepthook = _uncaught_exception
    logging.getLogger("yoltech").info(
        "Sistema de registro activado (.log, .jsonl y yoltech-errores-AAAA-MM-DD.log en %s)",
        log_dir,
    )
