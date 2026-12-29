# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PDF backend selection for runtime and Mac lab packaging."""

from yoltech.core.pdf_backends.config import PdfBackendSettings
from yoltech.core.pdf_backends.selector import resolve_pdf_backend

__all__ = ["PdfBackendSettings", "resolve_pdf_backend"]
