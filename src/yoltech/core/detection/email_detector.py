# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de correos electrónicos: regex independiente del idioma.

Ver tech-spec §6 / §19 (nivel P0).
"""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

# Regex pragmática para correos. NO es RFC-5322: esa norma acepta direcciones
# que nunca aparecen en un documento real y rechaza algunas que sí aparecen. La
# forma de abajo cubre el vocabulario de direcciones que se encuentra en la práctica:
#
#   - parte local: letras / dígitos / puntuación común, al menos 1 carácter
#   - "@"
#   - etiquetas de dominio separadas por ".", con al menos un punto
#   - etiqueta de nivel superior de al menos 2 letras
_EMAIL = re.compile(
    r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]{0,62}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]{0,62}[A-Za-z0-9])?)*"
    r"\.[A-Za-z]{2,}\b"
)


# La parte de usuario de la autoridad de una URL se parece a una dirección:
# "https://user:pass@host.example.com/x" contiene "pass@host.example.com". Emitirla
# cuesta más que una entidad suelta: el correo tiene más prioridad que la URL en la
# resolución de conflictos, así que se descartaba la URL completa y la salida dejaba
# "https://user:" y "/x" a la vista. La regla 4 de tech-spec §6 ("el correo gana a la
# URL cuando hay una @") aplica a una cadena que ES una dirección, no a credenciales
# dentro de una autoridad.
#
# Se reconoce de forma estructural: un separador de esquema antes en el bloque, con
# solo caracteres de autoridad entre él y la coincidencia. La autoridad termina en el
# primer "/", "?", "#", espacio o separador de campo, así que un correo que solo SIGUE
# a una URL no se toca: "Website:https://example.com;Email:foo@example.com" conserva
# su dirección, que una versión anterior con `\S*` descartaba en silencio.
_URL_AUTHORITY_BEFORE = re.compile(r"://[^\s/?#;,\"'<>]*$")


class EmailDetector:
    """Detecta direcciones de correo en cualquier parte del documento."""

    name: str = "email"
    token_type: TokenType = TokenType.EMAIL
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        del context  # la detección de correos no depende del contexto del documento
        entities: list[Entity] = []
        for block in blocks:
            for match in _EMAIL.finditer(block.text):
                if _URL_AUTHORITY_BEFORE.search(block.text, 0, match.start()):
                    continue  # parte de usuario dentro de una URL, no una dirección propia
                entities.append(
                    Entity(
                        type=TokenType.EMAIL,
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
