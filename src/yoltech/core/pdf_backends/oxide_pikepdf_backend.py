# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Experimental PDF Oxide + pikepdf Mac lab backend."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from yoltech.core.models import Warning_
from yoltech.core.pdf_backends.config import PDF_OXIDE_PIKEPDF_BACKEND


class PdfOxidePikepdfBackend:
    """Experimental backend selector target.

    The kill-question harness for this stack lives outside runtime code. The
    parser, redaction-only writer, and narrow coverage adapter are available
    for Mac lab testing.
    """

    name = PDF_OXIDE_PIKEPDF_BACKEND
    # `_bbox_for_entity_overlap` returns the whole run when `Run.char_widths` are
    # missing or malformed, which is always the case for OCR-created runs.
    clips_partial_runs_without_char_widths = False

    def create_parser(self) -> Any:
        from yoltech.core.pdf_backends.oxide_pikepdf_parser import PdfOxidePikepdfParser

        return PdfOxidePikepdfParser()

    def create_writer(self) -> Any:
        from yoltech.core.pdf_backends.oxide_pikepdf_writer import PdfOxidePikepdfWriter

        return PdfOxidePikepdfWriter()

    def scan_coverage(self, path: Path) -> list[Warning_]:
        from yoltech.core.pdf_backends.oxide_pikepdf_coverage import (
            scan_pdf_oxide_pikepdf,
        )

        return scan_pdf_oxide_pikepdf(path)
