# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Payment card detector — 13-19 digits with Luhn validation."""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

# Separadores que aparecen entre grupos del número de tarjeta al copiar desde PDF o
# DOCX: espacio ASCII y guion, NBSP (U+00A0), espacio fino (U+2009), espacio de
# figura (U+2007), guion largo y medio (U+2013/U+2014), y punto. ``_is_valid`` quita
# todo lo que no sea dígito antes de la prueba de Luhn, así que ampliar la clase de
# separadores no afecta la validación.
_CARD_SEPARATORS = " .-" + "\u2013\u2014\u00a0\u2009\u2007"
_CARD_RE = re.compile(rf"(?<![+\d])\d(?:[{re.escape(_CARD_SEPARATORS)}]?\d){{12,18}}(?!\d)")


class CardDetector:
    """Detects payment card numbers using the Luhn checksum."""

    name: str = "card"
    token_type: TokenType = TokenType.NUMBER
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for block in blocks:
            for match in _CARD_RE.finditer(block.text):
                raw = match.group(0)
                if not self._is_valid(raw):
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

    @classmethod
    def _is_valid(cls, raw: str) -> bool:
        digits = [int(char) for char in raw if char.isdigit()]
        return 13 <= len(digits) <= 19 and cls._luhn_valid(digits)

    @staticmethod
    def _luhn_valid(digits: list[int]) -> bool:
        total = 0
        parity = len(digits) % 2
        for idx, digit in enumerate(digits):
            value = digit
            if idx % 2 == parity:
                value *= 2
                if value > 9:
                    value -= 9
            total += value
        return total % 10 == 0
