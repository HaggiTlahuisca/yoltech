# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""CURP detector — Mexican unique population registry codes (tier P0).

A CURP is an 18-character highly identifying code: 4 letters derived from the
name (position 2 is the first internal vowel of the first surname), a YYMMDD
birth date, an H/M sex marker, a 2-letter state code, 3 internal consonants, a
disambiguation character, and a control digit. The structure is validated
field-by-field (date, sex, state); the control digit is deliberately NOT
enforced — synthetic/pilot data routinely fails it, the remaining structure is
already specific enough to keep false positives out, and in a redactor
over-masking beats leaking.
"""

from __future__ import annotations

import datetime
import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_CURP_RE = re.compile(
    r"\b([A-ZÑ][AEIOUX][A-ZÑ]{2})(\d{6})([HM])([A-Z]{2})([B-DF-HJ-NP-TV-ZÑ]{3})([A-Z\d])(\d)\b"
)

# 32 federal entities + NE (nacido en el extranjero).
_STATE_CODES = frozenset(
    {
        "AS",
        "BC",
        "BS",
        "CC",
        "CH",
        "CL",
        "CM",
        "CS",
        "DF",
        "DG",
        "GR",
        "GT",
        "HG",
        "JC",
        "MC",
        "MN",
        "MS",
        "NE",
        "NL",
        "NT",
        "OC",
        "PL",
        "QR",
        "QT",
        "SL",
        "SP",
        "SR",
        "TC",
        "TL",
        "TS",
        "VZ",
        "YN",
        "ZS",
    }
)


class CURPDetector:
    """Detects Mexican CURP population registry codes."""

    name: str = "curp"
    token_type: TokenType = TokenType.DATA
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []
        for block in blocks:
            for match in _CURP_RE.finditer(block.text):
                if not _is_valid_yymmdd(match.group(2)):
                    continue
                if match.group(4) not in _STATE_CODES:
                    continue
                entities.append(
                    Entity(
                        type=TokenType.DATA,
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
