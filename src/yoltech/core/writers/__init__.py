# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Writers — see tech-spec §5."""

from typing import TYPE_CHECKING

from yoltech.core.writers._facade import BlockDocxWriter, write_document_from_blocks
from yoltech.core.writers.docx_writer import DocxWriter
from yoltech.core.writers.html_writer import HtmlWriter
from yoltech.core.writers.output_paths import default_output_path, writer_for_format
from yoltech.core.writers.plain_text_writer import PlainTextWriter
from yoltech.core.writers.xlsx_writer import XlsxWriter

if TYPE_CHECKING:
    from yoltech.core.writers.pdf_writer import PdfWriter

__all__ = [
    "BlockDocxWriter",
    "DocxWriter",
    "HtmlWriter",
    "PdfWriter",
    "PlainTextWriter",
    "XlsxWriter",
    "default_output_path",
    "write_document_from_blocks",
    "writer_for_format",
]


def __getattr__(name: str) -> object:
    if name == "PdfWriter":
        from yoltech.core.writers.pdf_writer import PdfWriter

        return PdfWriter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
