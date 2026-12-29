# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""PlainTextWriter for txt, md, and csv outputs."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument
from yoltech.core.parsers._plain_text import decode_plain_text_bytes, split_lines_with_endings


class PlainTextWriter:
    """Apply span replacements inside original text lines."""

    def __init__(self, output_suffix: str = ".txt") -> None:
        self._output_suffix = output_suffix

    @property
    def output_suffix(self) -> str:
        return self._output_suffix

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
    ) -> None:
        try:
            decoded = decode_plain_text_bytes(input_path.read_bytes(), path=input_path)
        except OSError as exc:
            raise WriteError(f"no se pudo leer {input_path}: {exc}") from exc
        lines = split_lines_with_endings(decoded.text)
        line_values = [line_text for line_text, _ending in lines]
        line_endings = [ending for _line_text, ending in lines]

        parsed_block_ids = {block.block_id for block in parsed.text_blocks}
        entities_by_block: dict[str, list[tuple[Entity, str]]] = defaultdict(list)
        for entity, token in mapping.items():
            entities_by_block[entity.span.block_id].append((entity, token))

        for block_id, items in entities_by_block.items():
            if block_id not in parsed_block_ids:
                raise WriteError(f"falta el texto analizado de bloque de texto {block_id!r}")
            line_idx = self._parse_block_id(block_id)
            if line_idx < 0 or line_idx >= len(line_values):
                raise WriteError(f"bloque de texto {block_id!r} está fuera de las líneas disponibles")
            value = line_values[line_idx]
            items.sort(key=lambda item: item[0].span.start, reverse=True)
            for entity, token in items:
                if entity.span.end > len(value):
                    raise WriteError(
                        f"{block_id}: span [{entity.span.start}:{entity.span.end}] "
                        f"extends beyond line length {len(value)}"
                    )
                value = value[: entity.span.start] + token + value[entity.span.end :]
            line_values[line_idx] = value

        output_text = "".join(
            line_text + line_ending
            for line_text, line_ending in zip(line_values, line_endings, strict=True)
        )
        try:
            output_path.write_bytes(output_text.encode(decoded.encoding))
        except OSError as exc:
            raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc

    @staticmethod
    def _parse_block_id(block_id: str) -> int:
        prefix, sep, line_idx = block_id.partition("/")
        if prefix != "line" or sep != "/":
            raise WriteError(f"identificador de bloque de texto no válido {block_id!r}")
        try:
            return int(line_idx)
        except ValueError as exc:
            raise WriteError(f"identificador de bloque de texto no válido {block_id!r}") from exc
