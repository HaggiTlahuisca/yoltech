# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Soporte de máscara manual para entidades afirmadas por el usuario."""

from yoltech.core.manual_mask.overrides import (
    DocxAnchor,
    ManualOverride,
    PdfAnchor,
    TextAnchor,
    XlsxAnchor,
)

__all__ = ["DocxAnchor", "ManualOverride", "PdfAnchor", "TextAnchor", "XlsxAnchor"]
