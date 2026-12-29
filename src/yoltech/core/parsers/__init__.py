# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Parsers — see tech-spec §5."""

from typing import TYPE_CHECKING

from yoltech.core.parsers.docx_parser import DocxParser
from yoltech.core.parsers.format_detection import detect_format
from yoltech.core.parsers.html_parser import HtmlParser
from yoltech.core.parsers.plain_text_parser import PlainTextParser
from yoltech.core.parsers.xlsx_parser import XlsxParser

if TYPE_CHECKING:
    from yoltech.core.parsers.pdf_parser import PdfParser

__all__ = [
    "DocxParser",
    "HtmlParser",
    "PdfParser",
    "PlainTextParser",
    "XlsxParser",
    "detect_format",
]


def __getattr__(name: str) -> object:
    if name == "PdfParser":
        from yoltech.core.parsers.pdf_parser import PdfParser

        return PdfParser
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
