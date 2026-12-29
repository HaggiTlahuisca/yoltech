# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Pista de idioma mediante lingua-language-detector, ver tech-spec §4."""

from __future__ import annotations

from collections import Counter

from lingua import Language, LanguageDetectorBuilder

from yoltech.core.language.baseline import BASELINE_LANGUAGES
from yoltech.core.models import TextBlock

_MIN_BLOCK_CHARS = 50

# El paquete de español mexicano es la única línea base activa. Esta constante
# comparte la fuente de verdad con ``yoltech.core.detection.ner_base``.
_BASELINE_HINT_LANGUAGES = BASELINE_LANGUAGES
# La pista se usa para activar únicamente los detectores del paquete mexicano.
_DETECTOR = LanguageDetectorBuilder.from_languages(
    Language.SPANISH,
).build()
_CODE = {
    Language.SPANISH: "es",
}


def _resolve_hint(counts: dict[str, int]) -> str | None:
    """Combina los conteos de bloques por idioma en una cadena de pista canónica.

    Los idiomas de línea base (es, en) se incluyen siempre que se hayan detectado
    al menos una vez (conteo >= 1). Los idiomas adicionales solo se incluyen cuando
    su conteo de bloques es igual al conteo máximo por idioma, es decir, cuando son
    dominantes o codominantes, para que un solo bloque mal clasificado no los cuele
    en la pista. Devuelve ``None`` cuando no se detectó nada.

    Unión estable en el orden de prioridad de los detectores (es). El analizador de
    pista de la guarda NER separa por ``+``, así que el orden es solo cosmético, pero
    los consumidores posteriores (logs, telemetría) esperan que "ru+en" sea el formato canónico.
    """
    if not counts:
        return None
    top = max(counts.values())
    selected = {code for code, n in counts.items() if code in _BASELINE_HINT_LANGUAGES or n == top}
    ordered = [code for code in ("es",) if code in selected]
    return "+".join(ordered) or None


def detect_language_hint(blocks: list[TextBlock]) -> str | None:
    samples = [b.text for b in blocks if len(b.text) >= _MIN_BLOCK_CHARS]
    if not samples:
        return None
    counts: Counter[str] = Counter()
    for sample in samples:
        lang = _DETECTOR.detect_language_of(sample)
        if lang in _CODE:
            counts[_CODE[lang]] += 1
    return _resolve_hint(dict(counts))
