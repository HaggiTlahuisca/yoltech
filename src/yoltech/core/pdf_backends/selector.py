# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PDF backend resolver."""

from __future__ import annotations

from yoltech.core.pdf_backends.base import PdfBackend
from yoltech.core.pdf_backends.config import (
    PDF_OXIDE_PIKEPDF_BACKEND,
    PYMUPDF_BACKEND,
    PdfBackendSettings,
)


def resolve_pdf_backend(settings: PdfBackendSettings | None = None) -> PdfBackend:
    """Resolve the configured PDF backend without importing heavy PDF modules."""

    resolved = settings or PdfBackendSettings.from_env()
    if resolved.backend == PYMUPDF_BACKEND:
        from yoltech.core.pdf_backends.pymupdf_backend import PyMuPDFBackend

        return PyMuPDFBackend()
    if resolved.backend == PDF_OXIDE_PIKEPDF_BACKEND:
        from yoltech.core.pdf_backends.oxide_pikepdf_backend import PdfOxidePikepdfBackend

        return PdfOxidePikepdfBackend()
    raise AssertionError(f"unhandled PDF backend {resolved.backend!r}")
