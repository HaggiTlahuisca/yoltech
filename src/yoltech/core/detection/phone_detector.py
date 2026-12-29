# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Detector de teléfonos: sensible al idioma mediante la biblioteca ``phonenumbers``.

Ver tech-spec §6 / §19 (nivel P0).
"""

from __future__ import annotations

import re
from typing import Any

import phonenumbers

from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType

# Regiones por defecto para números en formato nacional ambiguo sin `+`.
# El MVP-0 incluye contenido en es/en; los fixtures sintéticos en inglés usan
# números locales de Reino Unido y Estados Unidos. Los números internacionales
# se reconocen en cualquier región y se deduplican por span.
_DEFAULT_REGIONS = ("MX", "GB", "US")
# Punto de sustitución para pruebas de los metadatos de paquetes; en producción se usa default_registry().
_REGISTRY: Any | None = None
# Libphonenumber emite actualmente estos falsos positivos con forma de reporte como
# la cadena numérica cruda exacta, sin puntuación alrededor. Los números de teléfono
# separados por puntos no son formatos nacionales válidos para las regiones por defecto
# de arriba; revisa este filtro si `_DEFAULT_REGIONS` crece a locales donde sí lo sean.
_DATE_OR_DATE_RANGE_RE = re.compile(r"^\d{1,2}(?:[-\u2013]\d{1,2})?\.\d{1,2}\.\d{2,4}$")
_YEAR_AMOUNT_RE = re.compile(r"^(?:19|20)\d{2}\s*[-\u2013]\s*\d[\d\s\u00a0]*\d$")
_OCR_INTERNATIONAL_PHONE_RE = re.compile(r"(?<!\w)\+\d{1,3}\s+\d{3,4}\s+\d{4}\b")
_PUBLIC_PHONE_CONTEXT_RE = re.compile(
    r"(?:\.gob\.mx\b|secretar(?:ía|ia)\b|sat\b|shcp\b|juzgado\b|tribunal\b|"
    r"gobierno\b|dependencia\b|instituci(?:ón|on)\s+p(?:ú|u)blica\b)",
    re.IGNORECASE,
)


def _is_report_numeric_false_positive(raw: str) -> bool:
    """Indica si ``raw`` es una fecha, rango o monto de reporte, no un teléfono."""

    compact = raw.strip()
    if _DATE_OR_DATE_RANGE_RE.fullmatch(compact):
        return True
    if _YEAR_AMOUNT_RE.fullmatch(compact):
        right_side = re.split(r"[-\u2013]", compact, maxsplit=1)[1]
        right_digits = sum(ch.isdigit() for ch in right_side)
        return right_digits >= 4
    return False


def _e164_for_non_default_national_match(
    match: phonenumbers.PhoneNumberMatch, region: str
) -> str | None:
    if region in _DEFAULT_REGIONS or match.raw_string.lstrip().startswith("+"):
        return None
    if not phonenumbers.is_possible_number(match.number):
        return None
    return phonenumbers.format_number(match.number, phonenumbers.PhoneNumberFormat.E164)


def _language_registry() -> Any:
    if _REGISTRY is not None:
        return _REGISTRY
    from yoltech.core.language.packs.registry import default_registry

    return default_registry()


class PhoneDetector:
    """Detecta números de teléfono en cualquier parte del documento.

    Usa :class:`phonenumbers.PhoneNumberMatcher`, que recorre el texto y devuelve
    cada span que se interpreta como número válido (o posiblemente válido) en la
    región por defecto o en formato internacional.
    """

    name: str = "phone"
    token_type: TokenType = TokenType.PHONE
    # Desmarcado por defecto: los números de teléfono dan muchos falsos positivos en documentos
    # administrativos. Se activa desde Configuración.
    enabled_by_default: bool = False
    requires_language: list[str] | None = None

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        regions = _regions_for_context(context)
        entities: list[Entity] = []
        for block in blocks:
            seen: set[tuple[int, int]] = set()
            public_context = bool(_PUBLIC_PHONE_CONTEXT_RE.search(block.text))
            for region in regions:
                for match in phonenumbers.PhoneNumberMatcher(block.text, region):
                    if _is_report_numeric_false_positive(match.raw_string):
                        continue
                    if public_context:
                        continue
                    key = (match.start, match.end)
                    if key in seen:
                        continue
                    seen.add(key)
                    entities.append(
                        Entity(
                            type=TokenType.PHONE,
                            text=match.raw_string,
                            span=TextSpan(
                                block_id=block.block_id,
                                start=match.start,
                                end=match.end,
                            ),
                            detector=self.name,
                            normalized_text=_e164_for_non_default_national_match(match, region),
                        )
                    )
            for match in _OCR_INTERNATIONAL_PHONE_RE.finditer(block.text):
                key = (match.start(), match.end())
                if key in seen:
                    continue
                seen.add(key)
                entities.append(
                    Entity(
                        type=TokenType.PHONE,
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


def _regions_for_context(context: dict[str, Any]) -> tuple[str, ...]:
    regions: list[str] = list(_DEFAULT_REGIONS)
    hint = str(context.get("language_hint") or "").lower()
    hint_codes = {part for part in hint.replace(",", "+").split("+") if part}
    for pack in _language_registry().all_packs():
        if pack.code not in hint_codes:
            continue
        for region in getattr(pack, "phone_regions", ()):
            if region not in regions:
                regions.append(region)
    return tuple(regions)
