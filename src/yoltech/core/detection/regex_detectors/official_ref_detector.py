# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Official references detector — Oficios, Expedientes and Referencias.

Detects document tracking numbers such as:
- Número de oficio: 500-40-00-01-01-2026-11023
- Expediente: SAT.5S.1.2026-DC642600010868
- Número de referencia: 500-011261093428
"""

from __future__ import annotations

import re
from typing import Any

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

_OFICIO_RE = re.compile(
    r"\b(?:N[uú]mero\s+de\s+oficio|Oficio\s+(?:N[o°º]?\.?|n[uú]m\.?|n[uú]mero)|Oficio)\s*[:\s]\s*([A-Z0-9/\-\.]{5,50})\b",
    re.IGNORECASE,
)

_EXPEDIENTE_RE = re.compile(
    r"\b(?:N[uú]mero\s+de\s+expediente|Expediente\s+(?:N[o°º]?\.?|n[uú]m\.?|n[uú]mero)|Expediente|Exp\.?)\s*[:\s]\s*([A-Z0-9/\-\.]{5,50})\b",
    re.IGNORECASE,
)

_REFERENCIA_RE = re.compile(
    r"\b(?:N[uú]mero\s+de\s+referencia|Referencia\s+(?:N[o°º]?\.?|n[uú]m\.?|n[uú]mero)|Referencia|Ref\.?)\s*[:\s]\s*([A-Z0-9/\-\.]{5,50})\b",
    re.IGNORECASE,
)

_DOCUMENTO_RE = re.compile(
    r"\b(?:N[uú]mero\s+de\s+documento|Documento\s+(?:N[o°º]?\.?|n[uú]m\.?|n[uú]mero)|Documento|Doc\.?)\s*[:\s]\s*([A-Z0-9/\-\.]{5,50})\b",
    re.IGNORECASE,
)

# Formas estructurales confirmadas en el corpus jurídico sintético. Se mantienen
# separadas de las etiquetas porque algunos PDF repiten la cabecera con el valor
# y la etiqueta en ejecuciones/bloques contiguos, sin un espacio extraíble entre ellos.
_OFICIO_VALUE_RE = re.compile(
    r"\b\d{3}(?:-\d{2}){2,5}-\d{4}-\d{1,8}(?!\d)",
)
_EXPEDIENTE_VALUE_RE = re.compile(
    r"\bSAT\.[A-Z0-9]{1,8}\.[A-Z0-9]{1,8}(?:\.[A-Z0-9]{1,8})?\.\d{4}-[A-Z]{1,4}\d{8,16}(?!\d)",
    re.IGNORECASE,
)
_REFERENCIA_VALUE_RE = re.compile(r"\b\d{3}-\d{11,16}(?!\d)")
_JUICIO_VALUE_RE = re.compile(
    r"\b\d{1,6}-\d{4}-\d{2}-[A-Z](?:-\d{2}){3,5}-[A-Z0-9]{1,2}\b"
    r"|\b\d{1,6}/\d{2,4}-\d{2}-\d{2}-\d{1,2}(?:-\d{1,2})?\b",
    re.IGNORECASE,
)
_JUICIO_LABELED_RE = re.compile(
    r"\bjuicio(?:\s+de\s+nulidad|\s+contencioso\s+administrativo)?\s*"
    r"(?:n[uú]m\.?|n[uú]mero|no\.?)?\s*[:#]?\s*"
    r"(\d{1,6}-\d{4}-\d{2}-[A-Z](?:-\d{2}){3,5}-[A-Z0-9]{1,2}"
    r"|\d{1,6}/\d{2,4}-\d{2}-\d{2}-\d{1,2}(?:-\d{1,2})?)",
    re.IGNORECASE,
)
_SOLICITUD_VALUE_RE = re.compile(r"\b[A-Z]{2}\d{10,14}(?!\d)", re.IGNORECASE)
_ACLARACION_VALUE_RE = re.compile(r"\b[A-Z]{2}\d{10,16}(?!\d)", re.IGNORECASE)
_LABELED_CODE_RES = (
    (
        "solicitud_devolucion",
        re.compile(
            r"\b(?:solicitud\s+de\s+devoluci[oó]n|n[uú]mero\s+de\s+control)\s*:?\s*([A-Z]{2}\d{10,16}|\d{8,20})(?!\d)",
            re.IGNORECASE,
        ),
    ),
    (
        "caso_aclaracion",
        re.compile(
            r"\b(?:caso\s+de\s+aclaraci[oó]n|folio(?:\s+(?:n[uú]m\.?|n[uú]mero|no\.?))?)\s*:?\s*([A-Z]{2}\d{10,16}|\d{6,20})(?!\d)",
            re.IGNORECASE,
        ),
    ),
    (
        "operacion",
        re.compile(
            r"\b(?:n[uú]mero\s+de\s+)?operaci[oó]n\s*:?\s*(\d{8,20})(?!\d)",
            re.IGNORECASE,
        ),
    ),
)


class OfficialRefDetector:
    """Detecta códigos oficiales de referencia (Oficio, Expediente, Referencia, Documento)."""

    name: str = "official_ref"
    token_type: TokenType = TokenType.NUMBER
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    def detect(self, blocks: list[TextBlock], context: dict[str, Any]) -> list[Entity]:
        del context
        entities: list[Entity] = []

        def add_match(block: TextBlock, match: re.Match[str], group: int = 1, detector: str = "official_ref") -> None:
            value = match.group(group)
            if not any(char.isdigit() for char in value):
                return
            start, end = match.span(group)
            entities.append(
                Entity(
                    type=TokenType.NUMBER,
                    text=value,
                    span=TextSpan(block_id=block.block_id, start=start, end=end),
                    detector=detector,
                )
            )

        for block in blocks:
            text = block.text

            # 1. Oficios
            for match in _OFICIO_RE.finditer(text):
                add_match(block, match, detector="oficio")
            for match in _OFICIO_VALUE_RE.finditer(text):
                add_match(block, match, group=0, detector="oficio")

            # 2. Expedientes
            for match in _EXPEDIENTE_RE.finditer(text):
                add_match(block, match, detector="expediente")
            for match in _EXPEDIENTE_VALUE_RE.finditer(text):
                add_match(block, match, group=0, detector="expediente")

            # 3. Referencias
            for match in _REFERENCIA_RE.finditer(text):
                add_match(block, match, detector="referencia")
            for match in _REFERENCIA_VALUE_RE.finditer(text):
                add_match(block, match, group=0, detector="referencia")

            # 4. Documentos (SAT, autoridades y formatos con la etiqueta DOCUMENTO)
            for match in _DOCUMENTO_RE.finditer(text):
                add_match(block, match, detector="documento")

            # 5. Identificadores específicos que no deben confundirse con artículos,
            # años o números normativos. El juicio tiene una forma rígida; los demás
            # requieren la etiqueta jurídica que confirma su significado.
            for match in _JUICIO_VALUE_RE.finditer(text):
                add_match(block, match, group=0, detector="juicio")
            for match in _JUICIO_LABELED_RE.finditer(text):
                add_match(block, match, detector="juicio")
            for match in _SOLICITUD_VALUE_RE.finditer(text):
                if match.group(0).upper().startswith("DC"):
                    add_match(block, match, group=0, detector="solicitud_devolucion")
            for match in _ACLARACION_VALUE_RE.finditer(text):
                if match.group(0).upper().startswith("BD"):
                    add_match(block, match, group=0, detector="caso_aclaracion")
            for detector_name, pattern in _LABELED_CODE_RES:
                for match in pattern.finditer(text):
                    add_match(block, match, detector=detector_name)

        return entities