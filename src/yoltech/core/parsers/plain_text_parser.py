# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PlainTextParser para entradas txt, md y csv."""

from __future__ import annotations

from pathlib import Path

from yoltech.core.errors import ParseError, UnsupportedFormatError
from yoltech.core.models import ParsedDocument, TextBlock, Warning_
from yoltech.core.parsers._plain_text import (
    PlainTextFormat,
    decode_plain_text_bytes,
    split_lines_with_endings,
)


class PlainTextParser:
    """Extraiga bloques de texto a nivel de línea de archivos txt, md y csv."""

    def __init__(self, format_: PlainTextFormat) -> None:
        self._format: PlainTextFormat = format_

    def parse(self, path: Path) -> ParsedDocument:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ParseError(f"{path}: no se pudo leer text file ({exc})") from exc

        try:
            decoded = decode_plain_text_bytes(raw, path=path)
        except UnsupportedFormatError:
            raise

        lines = split_lines_with_endings(decoded.text)
        warnings: list[Warning_] = []
        if decoded.encoding == "cp1251":
            warnings.append(
                Warning_(
                    code="TEXT_ENCODING_LEGACY",
                    message="Se detectó codificación cp1251 heredada; la salida conservará cp1251.",
                    tier="informational",
                )
            )

        return ParsedDocument(
            format=self._format,
            text_blocks=[
                TextBlock(block_id=f"line/{line_idx}", text=line_text)
                for line_idx, (line_text, _ending) in enumerate(lines)
            ],
            warnings=warnings,
            source_encoding=decoded.encoding,
            line_endings=tuple(ending for _line_text, ending in lines),
        )
