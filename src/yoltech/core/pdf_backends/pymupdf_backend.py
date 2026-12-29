# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PyMuPDF-backed PDF runtime adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from yoltech.core.models import Warning_
from yoltech.core.pdf_backends.config import PYMUPDF_BACKEND


class PyMuPDFBackend:
    """Default PDF backend used by the PyPI/runtime channel."""

    name = PYMUPDF_BACKEND
    # `_clip_run_to_entity` interpolates from offsets, so no widths are needed.
    clips_partial_runs_without_char_widths = True

    def create_parser(self) -> Any:
        from yoltech.core.parsers.pdf_parser import PdfParser

        return PdfParser()

    def create_writer(self) -> Any:
        from yoltech.core.writers.pdf_writer import PdfWriter

        return PdfWriter()

    def scan_coverage(self, path: Path) -> list[Warning_]:
        from yoltech.core.coverage.format_warnings import scan_pdf

        return scan_pdf(path)
