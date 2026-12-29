# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Matcher literal tolerante para datos introducidos por la persona usuaria."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from yoltech.core.models import CustomMaskConfig, Entity, ParsedDocument, TextBlock, TextSpan, TokenType


@dataclass(frozen=True)
class CustomMatch:
    """Coincidencia en posiciones del texto original de un bloque."""

    start: int
    end: int
    entry: str


@dataclass(frozen=True)
class _NormalizedText:
    text: str
    source_indexes: tuple[int, ...]


def _fold_character(char: str, *, ignore_case: bool, ignore_accents: bool) -> str:
    value = char.casefold() if ignore_case else char
    if not ignore_accents:
        return value
    return "".join(
        part
        for part in unicodedata.normalize("NFD", value)
        if unicodedata.category(part) != "Mn"
    )


def _normalize(value: str, config: CustomMaskConfig) -> _NormalizedText:
    """Normaliza sin perder el índice de cada carácter resultante."""

    output: list[str] = []
    indexes: list[int] = []
    pending_space: tuple[int, int] | None = None

    for index, char in enumerate(value):
        is_line_break = char in "\r\n"
        if config.normalize_spaces and char.isspace() and (not is_line_break or config.allow_line_breaks):
            if pending_space is None:
                pending_space = (index, index + 1)
            else:
                pending_space = (pending_space[0], index + 1)
            continue

        if pending_space is not None:
            output.append(" ")
            indexes.append(pending_space[0])
            pending_space = None

        folded = _fold_character(
            char,
            ignore_case=config.ignore_case,
            ignore_accents=config.ignore_accents,
        )
        for folded_char in folded:
            output.append(folded_char)
            indexes.append(index)

    # Los espacios al final no forman parte de una frase buscada, pero mantenerlos
    # aquí conserva la correspondencia exacta cuando la entrada explícitamente termina
    # en un separador.
    if pending_space is not None and output:
        output.append(" ")
        indexes.append(pending_space[0])

    return _NormalizedText("".join(output), tuple(indexes))


def _whole_word_boundary(text: str, start: int, end: int) -> bool:
    before = text[start - 1] if start else ""
    after = text[end] if end < len(text) else ""
    return not (before.isalnum() or after.isalnum())


def _clean_entries(config: CustomMaskConfig) -> tuple[str, ...]:
    seen: set[str] = set()
    entries: list[str] = []
    for raw in config.entries:
        entry = raw.strip()
        if not entry or entry in seen:
            continue
        seen.add(entry)
        entries.append(entry)
    return tuple(entries)


def find_custom_matches(block: TextBlock, config: CustomMaskConfig) -> list[CustomMatch]:
    """Encuentra todas las entradas configuradas dentro de un bloque."""

    if not config.enabled or config.mode == "automatic" or not block.text:
        return []

    entries = _clean_entries(config)
    if not entries:
        return []

    source = _normalize(block.text, config)
    if not source.text:
        return []

    matches: list[CustomMatch] = []
    for entry in entries:
        needle = _normalize(entry, config).text.strip()
        if not needle:
            continue
        cursor = 0
        while True:
            start = source.text.find(needle, cursor)
            if start < 0:
                break
            end = start + len(needle)
            if not config.whole_words or _whole_word_boundary(source.text, start, end):
                original_start = source.source_indexes[start]
                original_end = source.source_indexes[end - 1] + 1
                matches.append(CustomMatch(original_start, original_end, entry))
            cursor = max(end, start + 1)

    # Una misma aparición puede corresponder a entradas repetidas después de normalizar.
    unique: dict[tuple[int, int], CustomMatch] = {}
    for match in matches:
        unique.setdefault((match.start, match.end), match)
    return sorted(unique.values(), key=lambda item: (item.start, -(item.end - item.start)))


def find_custom_entities(parsed: ParsedDocument, config: CustomMaskConfig) -> list[Entity]:
    """Convierte coincidencias en entidades compatibles con el pipeline actual."""

    entities: list[Entity] = []
    for block in parsed.text_blocks:
        for match in find_custom_matches(block, config):
            entities.append(
                Entity(
                    type=TokenType.DATA,
                    text=block.text[match.start : match.end],
                    span=TextSpan(block_id=block.block_id, start=match.start, end=match.end),
                    detector="custom_mask",
                    confidence=1.0,
                )
            )
    return entities
