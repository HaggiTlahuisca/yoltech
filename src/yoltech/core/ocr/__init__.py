# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""OCR — procesamiento de páginas escaneadas de PDF."""

from yoltech.core.ocr.runtime import RapidOcrRuntime, require_rapidocr

__all__ = ["RapidOcrRuntime", "require_rapidocr"]
