# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detección de formato mediante bytes mágicos y extensiones de texto conservadoras."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Literal

from yoltech.core.errors import ParseError, UnsupportedFormatError
from yoltech.core.parsers._plain_text import decode_plain_text_bytes

Format = Literal["docx", "xlsx", "pdf", "txt", "md", "csv", "html", "rtf"]
_TEXT_BY_SUFFIX: dict[str, Literal["txt", "md", "csv", "html"]] = {
    ".txt": "txt",
    ".md": "md",
    ".csv": "csv",
    ".html": "html",
    ".htm": "html",
}


def detect_format(path: Path) -> Format:
    """Devuelve la cadena de formato para ``ruta`` o genera un error del núcleo de yoltech.

    Reconoce docx (zip + ``word/document.xml``), xlsx (zip + ``xl/workbook.xml``),
    pdf (``%PDF`` mágico), rtf (``{
tf`` magic) y decodificación de texto
    Archivos ``.txt``/``.md``/``.csv``/``.html``/``.htm``.
    """
    if not path.exists():
        raise ParseError(f"{path}: archivo no encontrado")
    if not path.is_file():
        raise ParseError(f"{path}: se esperaba un archivo y se recibió una carpeta")

    with path.open("rb") as f:
        head = f.read(8)

    # RTF magic deliberately beats text suffixes, unlike %PDF/zip below: a real
    # RTF es ASCII puro y siempre se decodifica como texto, por lo que el enrutamiento tiene primero el sufijo
    # enviaría un RTF renombrado a .txt a través del canal de texto plano donde
    # Los nombres con escape \'xx evaden los detectores (fuga silenciosa de PII). lo inverso
    # (un .txt genuino que comienza con el literal "{\rtf") todavía aparece en yltd,
    # sólo a través del oleoducto RTF.
    if head.startswith(rb"{\rtf"):
        return "rtf"

    # Los sufijos de texto ganan a los bytes mágicos restantes: a .md/.csv/.txt/.html
    # El archivo puede comenzar legítimamente con "%PDF" o "PK\x03\x04" como texto literal,
    # mientras que las cargas útiles PDF/zip reales contienen bytes binarios, no se decodifican y
    # caer en la detección mágica.
    text_format = _TEXT_BY_SUFFIX.get(path.suffix.lower())
    text_error: UnsupportedFormatError | None = None
    if text_format is not None:
        try:
            decode_plain_text_bytes(path.read_bytes(), path=path)
        except UnsupportedFormatError as exc:
            text_error = exc
        else:
            return text_format

    if head.startswith(b"%PDF"):
        return "pdf"

    if not head.startswith(b"PK\x03\x04"):
        if text_error is not None:
            raise text_error
        raise UnsupportedFormatError(f"{path}: not a recognised office format")

    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
    except zipfile.BadZipFile as exc:
        raise UnsupportedFormatError(f"{path}: invalid zip ({exc})") from exc

    if "word/document.xml" in names:
        return "docx"
    if "xl/workbook.xml" in names:
        return "xlsx"

    raise UnsupportedFormatError(f"{path}: zip does not look like a known office document")
