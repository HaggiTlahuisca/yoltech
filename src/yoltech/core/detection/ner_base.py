# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Auxiliar compartido y neutral para detectores basados en NER."""

from __future__ import annotations

from typing import Any, ClassVar

from yoltech.core.language.base import LanguagePack, NERSpan
from yoltech.core.language.baseline import BASELINE_LANGUAGES
from yoltech.core.models import Entity, TextBlock, TextSpan, TokenType


def _has_latin(text: str) -> bool:
    return any(("A" <= ch <= "Z") or ("a" <= ch <= "z") for ch in text)


def _text_matches_language(text: str, lang_code: str) -> bool:
    if lang_code == "es":
        return _has_latin(text)
    return True


# Pistas de idioma que se tratan como "sin señal".
# El pipeline conserva una pista compacta del idioma detectado para aplicar la
# compuerta exclusiva de español de México.
_UNKNOWN_HINTS: frozenset[str] = frozenset({"", "unknown", "und"})

# Idiomas cuyos paquetes NER forman parte de la línea base siempre activa. Se
# ejecutan aunque el documento no traiga pista de idioma (o la traiga desconocida):
# el filtro por escritura basta para separar es (latino) y en (latino). Los paquetes
# adicionales (por ejemplo ``ge``) comparten la escritura latina con ``en``, así que
# NO se pueden separar solo por escritura; necesitan una pista de idioma positiva
# para ejecutarse. El conjunto vive en ``core.language.baseline`` (fuente única de
# verdad); aquí se reexporta con el nombre histórico para los sitios de llamada.
_BASELINE_LANGUAGES = BASELINE_LANGUAGES


def _hint_language_codes(language_hint: str | None) -> set[str]:
    """Interpreta una pista de idioma (posiblemente de varios) como conjunto de códigos.

    Las pistas de varios idiomas como ``"es+en"`` / ``"es,en"`` se separan en sus
    componentes. Devuelve un conjunto vacío para pistas nulas, vacías o desconocidas.
    """
    if not language_hint:
        return set()
    hint = language_hint.lower().strip()
    if hint in _UNKNOWN_HINTS:
        return set()
    return {
        part for part in hint.replace(",", "+").split("+") if part and part not in _UNKNOWN_HINTS
    }


def _document_language_blocks_detector(
    language_hint: str | None,
    requires_language: list[str] | None,
) -> bool:
    """Indica si la ``language_hint`` del documento excluye a este detector.

    Un detector con ``requires_language=["en"]`` debe quedarse en silencio en un
    documento cuya pista es ``"es"``, aunque el texto esté en escritura latina. La
    compuerta considera la línea base:

    * Una pista confiable / conocida ejecuta el detector solo con coincidencia positiva.
    * Con pista ausente / desconocida, solo se ejecutan los detectores que requieren
      un idioma de la LÍNEA BASE (es / en); los detectores adicionales puros (por
      ejemplo ``requires_language=["es"]``) se quedan en silencio porque su prosa
      latina no se distingue del inglés solo por escritura.
    """
    if not requires_language:
        return False
    hint_codes = _hint_language_codes(language_hint)
    if hint_codes:
        # Sugerencia segura/conocida: ejecute solo si hay una coincidencia positiva.
        return not any(code in hint_codes for code in requires_language)
    # Pista desconocida o ausente: permisivo SOLO para idiomas de la línea base.
    return not any(code in _BASELINE_LANGUAGES for code in requires_language)


def _pack_from_context(context: dict[str, Any]) -> LanguagePack:
    return context["pack"]


class _NerDetectorBase:
    """Las subclases concretas definen los atributos de clase; esta base hace el resto."""

    # Sobrescrituras de las subclases; tipadas para la compatibilidad de invarianza de Protocol.
    name: str = "base"
    token_type: TokenType = TokenType.PERSON
    enabled_by_default: bool = True
    requires_language: list[str] | None = None

    _ner_labels: ClassVar[tuple[str, ...]] = ()
    _lang_code: ClassVar[str] = ""

    def detect(
        self,
        blocks: list[TextBlock],
        context: dict[str, Any],
    ) -> list[Entity]:
        if _document_language_blocks_detector(context.get("language_hint"), self.requires_language):
            return []
        eligible_blocks = [
            block for block in blocks if _text_matches_language(block.text, self._lang_code)
        ]
        if not eligible_blocks:
            return []
        pack = _pack_from_context(context)
        if not pack.is_available():
            return []
        ner = pack.ner_model_loader()
        entities: list[Entity] = []
        for block in eligible_blocks:
            for span in ner.detect(block.text, entity_labels=self._ner_labels):
                if not self._accept_span(span, block.text):
                    continue
                entities.append(
                    Entity(
                        type=self.token_type,
                        text=span.text,
                        span=TextSpan(block_id=block.block_id, start=span.start, end=span.end),
                        detector=self.name,
                        language=self._lang_code,
                    )
                )
        return entities

    def _accept_span(self, span: NERSpan, block_text: str) -> bool:
        """Puerta por etiqueta; las subclases se anulan para filtrar tramos por etiqueta NER."""
        del span, block_text
        return True
