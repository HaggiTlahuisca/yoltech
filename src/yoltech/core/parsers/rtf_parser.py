# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""RtfParser para entradas RTF convertidas en texto de párrafo plano."""

from __future__ import annotations

import re
from pathlib import Path

from yoltech.core.errors import ParseError
from yoltech.core.models import ParsedDocument, TextBlock

_ANSICPG_RE = re.compile(rb"\\ansicpg(\d+)")


class RtfParser:
    """Extraiga bloques de texto a nivel de párrafo de archivos RTF."""

    def parse(self, path: Path) -> ParsedDocument:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ParseError(f"{path}: no se pudo leer rtf file ({exc})") from exc

        try:
            source = _decode_rtf_bytes(raw)
            text = _rtf_to_text(source)
        except Exception as exc:
            raise ParseError(f"{path}: no se pudo analizar rtf ({exc})") from exc

        paragraphs = _paragraphs(text)
        return ParsedDocument(
            format="rtf",
            text_blocks=[
                TextBlock(block_id=f"body/p_{idx}", text=paragraph)
                for idx, paragraph in enumerate(paragraphs)
            ],
            warnings=[],
        )


def _decode_rtf_bytes(raw: bytes) -> str:
    """Decodifica el flujo de bytes RTF respetando su ``\ansicpgNNN`` declarado.

    Los productores heredados (comunes para las herramientas legales rusas) almacenan texto no ASCII
    como bytes literales de página de códigos en lugar de escapes ``\'xx``; decodificarlos como
    latin-1 alimentaría mojibake a los detectores y dejaría los nombres desenmascarados.
    Los escapes ``\'xx`` son ASCII puro y no se ven afectados por esta decodificación.
    striprtf los resuelve más adelante con la página de códigos declarada.
    """
    match = _ANSICPG_RE.search(raw)
    if match:
        try:
            return raw.decode(f"cp{int(match.group(1))}")
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode("latin-1")


def _rtf_to_text(source: str) -> str:
    # striprtf es una dependencia difícil: degradarse silenciosamente a un local más débil
    # stripper could leak PII, so a missing package must fail loudly.
    from striprtf.striprtf import rtf_to_text

    return str(rtf_to_text(source))


def _paragraphs(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return [line.strip() for line in normalized.split("\n") if line.strip()]
