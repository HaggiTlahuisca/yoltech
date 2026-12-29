# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Motor de reducción y optimización post-testado para archivos PDF en Yoltech."""

from __future__ import annotations

from yoltech.core.models import PdfReduceConfig, PdfReduceReport
from yoltech.core.pdf_reduce.optimizer import (
    reduce_pdf_bytes,
    reduce_pdf_file,
    verify_reduced_copy,
)
from yoltech.core.pdf_reduce.presets import (
    config_for_profile,
    config_from_cli,
    format_bytes_es,
    preset_print,
    preset_screen,
)

__all__ = [
    "PdfReduceConfig",
    "PdfReduceReport",
    "config_for_profile",
    "config_from_cli",
    "format_bytes_es",
    "preset_print",
    "preset_screen",
    "reduce_pdf_bytes",
    "reduce_pdf_file",
    "verify_reduced_copy",
]
