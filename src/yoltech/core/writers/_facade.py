# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Writer façade for building synthetic documents from plain-text blocks.

Used by `yolt annotate render` to produce a minimal document whose
re-parsing yields identical (block_id, text) pairs (round-trip determinism).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument


class BlockDocxWriter:
    """Write parsed text blocks into a fresh minimal DOCX package."""

    output_suffix = ".docx"

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
    ) -> None:
        del input_path
        write_document_from_blocks(
            output_path,
            _mapped_blocks(parsed=parsed, mapping=mapping),
            fmt="docx",
        )


def write_document_from_blocks(
    out: Path,
    blocks: Sequence[tuple[str, str]],  # [(block_id, plain_text), ...]
    fmt: str,
) -> None:
    """Write a minimal document containing the given text blocks.

    The block_id values are stored as metadata only (not embedded in the
    output file). The docx parser will assign sequential ``body/p_<N>``
    ids (0-indexed) on read-back; callers that need round-trip id
    matching must account for parser numbering.

    Raises ``NotImplementedError`` for formats other than ``"docx"``.
    """
    if fmt == "docx":
        _write_docx(out, blocks)
        return
    raise NotImplementedError(f"format {fmt!r} not yet supported")


def _write_docx(out: Path, blocks: Sequence[tuple[str, str]]) -> None:
    import docx  # python-docx — already a project dependency

    document = docx.Document()
    # Remove the default empty paragraph that python-docx adds
    for para in list(document.paragraphs):
        p = para._element
        parent = p.getparent()
        if parent is not None:
            parent.remove(p)
    for _block_id, text in blocks:
        document.add_paragraph(text)
    try:
        document.save(str(out))
    except OSError as exc:
        raise WriteError(f"no se pudo escribir {out}: {exc}") from exc


def _mapped_blocks(
    *,
    parsed: ParsedDocument,
    mapping: dict[Entity, str],
) -> list[tuple[str, str]]:
    entities_by_block: dict[str, list[tuple[Entity, str]]] = defaultdict(list)
    for entity, token in mapping.items():
        entities_by_block[entity.span.block_id].append((entity, token))

    out: list[tuple[str, str]] = []
    for block in parsed.text_blocks:
        text = block.text
        items = entities_by_block.pop(block.block_id, [])
        items.sort(key=lambda item: item[0].span.start, reverse=True)
        for entity, token in items:
            if entity.span.end > len(text):
                raise WriteError(
                    f"{block.block_id}: span [{entity.span.start}:{entity.span.end}] "
                    f"extends beyond block length {len(text)}"
                )
            text = text[: entity.span.start] + token + text[entity.span.end :]
        out.append((block.block_id, text))

    if entities_by_block:
        block_id = next(iter(entities_by_block))
        raise WriteError(f"falta el texto analizado de block {block_id!r}")
    return out
