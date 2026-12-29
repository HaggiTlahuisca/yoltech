# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""RFC detector — Mexican taxpayer IDs (Registro Federal de Contribuyentes, tier P0).

An RFC is a 3-letter (persona moral / company) or 4-letter (persona física /
individual) uppercase prefix, a YYMMDD incorporation/birth date, and a
3-character homoclave. Real documents write it with or without hyphens:
``GLO-851204-3A7`` / ``GLO8512043A7``. The embedded date is validated to keep
the pattern out of unrelated alphanumeric reference codes.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_RFC_RE = re.compile(r"\b[A-ZÑ&]{3,4}-?(\d{6})-?[A-Z\d]{3}\b")
_RFC_ATTACHED_LABEL_RE = re.compile(
    r"\b[A-ZÑ&]{3,4}-?(\d{6})-?[A-Z\d]{3}(?=R\.?F\.?C\.?)",
    re.IGNORECASE,
)
_RFC_BEFORE_REFERENCE_LABEL_RE = re.compile(
    r"\b[A-ZÑ&]{3,4}-?(\d{6})-?[A-Z\d]{3}(?=N[uú]mero\s+de\s+referencia)",
    re.IGNORECASE,
)


class RFCMxDetector:
    """Detects Mexican RFC taxpayer identifiers (hyphenated or compact)."""

    name: str = "rfc_mx"
    token_type: TokenType = TokenType.NUMBER
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for block in blocks:
            matches = (
                *_RFC_RE.finditer(block.text),
                *_RFC_ATTACHED_LABEL_RE.finditer(block.text),
                *_RFC_BEFORE_REFERENCE_LABEL_RE.finditer(block.text),
            )
            for match in matches:
                if not _is_valid_yymmdd(match.group(1)):
                    continue
                entities.append(
                    Entity(
                        type=TokenType.NUMBER,
                        text=match.group(0),
                        span=TextSpan(
                            block_id=block.block_id,
                            start=match.start(),
                            end=match.end(),
                        ),
                        detector=self.name,
                    )
                )
        return entities


def _is_valid_yymmdd(digits: str) -> bool:
    # Real calendar validation (month lengths, leap days). The century is
    # ambiguous; 20YY leap rules are a superset of 19YY for 1904-2099 (only
    # 1900 itself differs), so checking 20YY is the over-masking-safe choice.
    try:
        datetime.date(2000 + int(digits[:2]), int(digits[2:4]), int(digits[4:6]))
    except ValueError:
        return False
    return True
