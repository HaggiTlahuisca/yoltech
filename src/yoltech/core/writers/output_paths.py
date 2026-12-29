# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Helpers for writer selection and default output file names."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, cast

from yoltech.core.errors import YoltechError
from yoltech.core.models import Entity, ParsedDocument
from yoltech.core.parsers._plain_text import PlainTextFormat
from yoltech.core.parsers.format_detection import Format, detect_format
from yoltech.core.pdf_backends import resolve_pdf_backend
from yoltech.core.writers._facade import BlockDocxWriter
from yoltech.core.writers.docx_writer import DocxWriter
from yoltech.core.writers.html_writer import HtmlWriter
from yoltech.core.writers.plain_text_writer import PlainTextWriter
from yoltech.core.writers.xlsx_writer import XlsxWriter


class DocumentWriter(Protocol):
    @property
    def output_suffix(self) -> str: ...

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
    ) -> None: ...


def writer_for_format(format_: Format, input_suffix: str) -> DocumentWriter:
    suffix = input_suffix.lower()
    if format_ == "docx":
        return DocxWriter()
    if format_ == "xlsx":
        return XlsxWriter()
    if format_ == "pdf":
        return resolve_pdf_backend().create_writer()
    if format_ in {"txt", "md", "csv"}:
        return PlainTextWriter(output_suffix=f".{cast(PlainTextFormat, format_)}")
    if format_ == "html":
        return HtmlWriter(output_suffix=suffix if suffix in {".html", ".htm"} else ".html")
    if format_ == "rtf":
        return BlockDocxWriter()
    raise ValueError(f"formato no compatible {format_!r}")


def default_output_path(input_path: Path) -> Path:
    try:
        suffix = writer_for_format(detect_format(input_path), input_path.suffix).output_suffix
    except YoltechError:
        # Name derivation must not be the step that fails on unreadable
        # content: detection errors surface from process_document with
        # proper context, so fall back to the input suffix here.
        suffix = input_path.suffix
    return input_path.with_name(f"{input_path.stem}_yoltech_testado{suffix}")
