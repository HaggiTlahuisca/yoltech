# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de instituciones académicas y fundaciones (portado de anonimizador.py).

Los modelos NER generales detectan mal las instituciones académicas, y justamente
son lo que más delata la autoría de un documento. Este detector reconoce
expresiones como "Universidad Nacional Autónoma de México", "Facultad de
Derecho", "Instituto Tecnológico de Monterrey" o "Fundación Televisa" y las
clasifica como empresa (TokenType.COMPANY).

No aplica (?i): exige mayúscula inicial en el nombre propio, igual que el
script original, para no capturar frases comunes en minúsculas.
"""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.language.packs.spanish._filters import is_public_entity
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_INSTITUTION_RE = re.compile(
    r"\b(?:Universi(?:dad|dade|tat|ty)|Facult(?:ad|ade|y)|Faculdade|Institut[oe]?|"
    r"Escuela|Escola|Fundaci[óo]n)"
    r"(?:[ \t]+(?:(?:de|da|do|del|das|dos|of|for|la|les|y|e|i|d')[ \t]+)?"
    r"[A-ZÁÉÍÓÚÑ][\w'’-]+)+"
)


class InstitutionDetector:
    """Detecta nombres de universidades, facultades, institutos y fundaciones."""

    name: str = "institution"
    token_type: TokenType = TokenType.COMPANY
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        cfg = context.get("config")
        mask_public = getattr(cfg, "mask_public_entities", True) if cfg is not None else True
        entities: list[Entity] = []
        for block in blocks:
            for match in _INSTITUTION_RE.finditer(block.text):
                text = match.group(0)
                if not mask_public and is_public_entity(text):
                    continue
                entities.append(
                    Entity(
                        type=TokenType.COMPANY,
                        text=text,
                        span=TextSpan(
                            block_id=block.block_id,
                            start=match.start(),
                            end=match.end(),
                        ),
                        detector=self.name,
                    )
                )
        return entities