# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Ayudantes compartidos para formatos de texto sin formato."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from yoltech.core.errors import UnsupportedFormatError

PlainTextFormat = Literal["txt", "md", "csv"]
TextEncoding = Literal["utf-8", "utf-8-sig", "cp1251"]


@dataclass(frozen=True)
class DecodedPlainText:
    text: str
    encoding: TextEncoding


_ALLOWED_CONTROL_BYTES = {9, 10, 12, 13}


def decode_plain_text_bytes(data: bytes, *, path: Path) -> DecodedPlainText:
    """Decodifica una carga útil de texto sin formato utilizando la política conservadora del proyecto."""
    if _contains_binary_controls(data):
        raise UnsupportedFormatError(f"{path}: binary content is not supported as plain text")

    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return DecodedPlainText(data.decode("utf-8-sig"), "utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UnsupportedFormatError(f"{path}: text content is not valid utf-8") from exc

    try:
        return DecodedPlainText(data.decode("utf-8"), "utf-8")
    except UnicodeDecodeError:
        try:
            return DecodedPlainText(data.decode("cp1251"), "cp1251")
        except UnicodeDecodeError as exc:
            raise UnsupportedFormatError(
                f"{path}: text content is not valid utf-8 or cp1251"
            ) from exc


def split_lines_with_endings(text: str) -> list[tuple[str, str]]:
    """Return ``(line_text, original_line_ending)`` pairs."""
    out: list[tuple[str, str]] = []
    for part in text.splitlines(keepends=True):
        if part.endswith("\r\n"):
            out.append((part[:-2], "\r\n"))
        elif part.endswith("\n"):
            out.append((part[:-1], "\n"))
        elif part.endswith("\r"):
            out.append((part[:-1], "\r"))
        else:
            out.append((part, ""))
    if not out and text:
        out.append((text, ""))
    return out


def _contains_binary_controls(data: bytes) -> bool:
    return any(byte < 32 and byte not in _ALLOWED_CONTROL_BYTES for byte in data)
