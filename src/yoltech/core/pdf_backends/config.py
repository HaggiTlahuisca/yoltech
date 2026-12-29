# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Configuration for PDF backend selection."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from yoltech.core.errors import UnsupportedFormatError

PYMUPDF_BACKEND = "pymupdf"
PDF_OXIDE_PIKEPDF_BACKEND = "pdf_oxide_pikepdf"
SUPPORTED_PDF_BACKENDS = {PYMUPDF_BACKEND, PDF_OXIDE_PIKEPDF_BACKEND}
SUPPORTED_DISTRIBUTIONS = {"pypi", "mac-app-lab"}


@dataclass(frozen=True)
class PdfBackendSettings:
    """Resolved PDF backend settings."""

    backend: str
    distribution: str
    allow_fallback: bool

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PdfBackendSettings:
        source = os.environ if env is None else env
        config_path = source.get("YOLTECH_DISTRIBUTION_CONFIG", "").strip()
        distribution_config = _load_distribution_config(config_path) if config_path else {}
        has_distribution_config = bool(config_path)

        configured_distribution = _string_value(distribution_config, "distribution")
        distribution = configured_distribution or source.get("YOLTECH_DISTRIBUTION", "pypi")
        distribution = distribution.strip() or "pypi"
        if distribution not in SUPPORTED_DISTRIBUTIONS:
            raise UnsupportedFormatError(f"distribución no compatible {distribution!r}")
        default_backend = (
            PDF_OXIDE_PIKEPDF_BACKEND if distribution == "mac-app-lab" else PYMUPDF_BACKEND
        )
        configured_backend = _string_value(distribution_config, "pdf_backend")
        if has_distribution_config:
            backend = configured_backend or default_backend
        else:
            backend = source.get("YOLTECH_PDF_BACKEND", default_backend)
        backend = backend.strip() or default_backend
        if backend not in SUPPORTED_PDF_BACKENDS:
            raise UnsupportedFormatError(f"backend PDF no compatible {backend!r}")

        configured_fallback = distribution_config.get("allow_pdf_backend_fallback")
        fallback_value = source.get("YOLTECH_ALLOW_PDF_BACKEND_FALLBACK")
        if configured_fallback is not None:
            allow_fallback = _bool_value(configured_fallback, "allow_pdf_backend_fallback")
        elif fallback_value is None:
            allow_fallback = distribution != "mac-app-lab"
        else:
            allow_fallback = _bool_value(fallback_value, "YOLTECH_ALLOW_PDF_BACKEND_FALLBACK")

        if distribution == "mac-app-lab" and backend == PYMUPDF_BACKEND:
            raise UnsupportedFormatError("mac-app-lab distribution cannot use the pymupdf backend")
        if distribution == "mac-app-lab" and allow_fallback:
            raise UnsupportedFormatError(
                "mac-app-lab distribution must disable PDF backend fallback"
            )

        return cls(
            backend=backend,
            distribution=distribution,
            allow_fallback=allow_fallback,
        )


def _load_distribution_config(config_path: str) -> dict[str, object]:
    try:
        data = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise UnsupportedFormatError(f"no se pudo leer PDF distribution config: {exc}") from exc
    if not isinstance(data, dict):
        raise UnsupportedFormatError("PDF distribution config must be a TOML table")
    return data


def _string_value(data: Mapping[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise UnsupportedFormatError(f"PDF distribution config field {key!r} must be a string")
    return value.strip()


def _bool_value(value: object, key: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    raise UnsupportedFormatError(f"PDF distribution config field {key!r} must be a boolean")
