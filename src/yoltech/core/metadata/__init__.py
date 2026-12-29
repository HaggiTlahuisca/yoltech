# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Metadata cleaners — see tech-spec §8."""

from typing import TYPE_CHECKING

from yoltech.core.metadata.base import MetadataCleaner
from yoltech.core.metadata.docx_cleaner import DocxMetadataCleaner
from yoltech.core.metadata.xlsx_cleaner import XlsxMetadataCleaner

if TYPE_CHECKING:
    from yoltech.core.metadata.pdf_cleaner import PdfMetadataCleaner

__all__ = [
    "DocxMetadataCleaner",
    "MetadataCleaner",
    "PdfMetadataCleaner",
    "XlsxMetadataCleaner",
]


def __getattr__(name: str) -> object:
    if name == "PdfMetadataCleaner":
        from yoltech.core.metadata.pdf_cleaner import PdfMetadataCleaner

        return PdfMetadataCleaner
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
