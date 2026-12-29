# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""CLABE detector — Mexican 18-digit interbank account numbers (tier P0).

A bare 18-digit run is too generic to mask on its own, so a span is kept only
when (a) the control digit validates (weights 3-7-1 mod 10), or (b) an explicit
``CLABE`` label anchors it — either to the left in the same block, or in the
previous block (spreadsheets put the label and the value in separate cells).
The label fallback also accepts checksum-invalid values in controlled test data
when an explicit CLABE label identifies the value as sensitive.
"""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_CLABE_SEP = r"[ \t\u00a0\u202f\u2009\-]"
_CLABE_RE = re.compile(
    rf"(?<!\d)(?:"
    rf"\d{{18}}"
    rf"|\d{{3}}{_CLABE_SEP}+\d{{3}}{_CLABE_SEP}+\d{{11}}{_CLABE_SEP}+\d"
    rf"|\d{{3}}{_CLABE_SEP}+\d{{3}}{_CLABE_SEP}+\d{{4}}{_CLABE_SEP}+\d{{4}}{_CLABE_SEP}+\d{{3}}{_CLABE_SEP}+\d"
    rf"|\d{{4}}{_CLABE_SEP}+\d{{4}}{_CLABE_SEP}+\d{{4}}{_CLABE_SEP}+\d{{4}}{_CLABE_SEP}+\d{{2}}"
    rf"|\d{{3}}{_CLABE_SEP}+\d{{3}}{_CLABE_SEP}+\d{{12}}"
    rf")(?!\d)"
)
# Ancla de etiqueta al final: el texto debe TERMINAR con la etiqueta CLABE (opcionalmente
# seguida de calificadores como "interbancaria", "(18 dígitos)", "número", o un paréntesis
# de cierre con separador), es decir, la etiqueta introduce los dígitos que siguen. Una
# mención suelta en cualquier parte ("sin CLABE disponible") NO es etiqueta del número
# siguiente. Misma filosofía que el ancla ``\Z`` del RFC.
_CLABE_LABEL_RE = re.compile(
    r"CLABE(?:\s+interbancaria)?(?:\s*\([^)]{0,25}\))?(?:\s*(?:n[uú]mero|n[uú]m\.?|no\.?|#))?\s*\)?\s*[:.\-—]?\s*\Z",
    re.IGNORECASE,
)

_WEIGHTS = (3, 7, 1) * 6  # applied to the first 17 digits


class CLABEDetector:
    """Detects Mexican CLABE interbank account numbers."""

    name: str = "clabe"
    token_type: TokenType = TokenType.NUMBER
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for index, block in enumerate(blocks):
            previous_text = blocks[index - 1].text if index > 0 else ""
            for match in _CLABE_RE.finditer(block.text):
                raw = match.group(0)
                digits = re.sub(r"\D", "", raw)
                if len(digits) != 18:
                    continue
                if not (
                    _is_valid(digits)
                    or self._has_label_anchor(block.text, match.start(), previous_text)
                ):
                    continue
                entities.append(
                    Entity(
                        type=TokenType.NUMBER,
                        text=raw,
                        span=TextSpan(
                            block_id=block.block_id,
                            start=match.start(),
                            end=match.end(),
                        ),
                        detector=self.name,
                    )
                )
        return entities

    @staticmethod
    def _has_label_anchor(text: str, start: int, previous_text: str) -> bool:
        # Mismo bloque: la etiqueta debe ir justo antes de los dígitos ("CLABE: 0121…").
        left = text[max(0, start - 96) : start]
        if _CLABE_LABEL_RE.search(left):
            return True
        # Bloque anterior: debe TERMINAR con la etiqueta; una celda de etiqueta que
        # introduce la celda de valor ("Cuenta Bancaria (CLABE):" -> "BBVA — 0121…").
        return bool(_CLABE_LABEL_RE.search(previous_text))


def _is_valid(raw: str) -> bool:
    checksum = sum(
        (int(char) * weight) % 10 for char, weight in zip(raw[:17], _WEIGHTS, strict=False)
    )
    return (10 - checksum % 10) % 10 == int(raw[17])