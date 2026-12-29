# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""HtmlWriter for .html and .htm outputs."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from lxml import etree, html

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, HtmlSourceFragment, ParsedDocument
from yoltech.core.parsers._plain_text import decode_plain_text_bytes
from yoltech.core.parsers.html_parser import _parse_html


class HtmlWriter:
    """Apply span replacements through the parser's HTML offset map."""

    def __init__(self, output_suffix: str = ".html") -> None:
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
        root = _parse_html(decoded.text, input_path)

        block_by_id = {block.block_id: block for block in parsed.text_blocks}
        entities_by_block: dict[str, list[tuple[Entity, str]]] = defaultdict(list)
        for entity, token in mapping.items():
            if entity.span.block_id not in block_by_id:
                raise WriteError(f"falta el texto analizado de html block {entity.span.block_id!r}")
            entities_by_block[entity.span.block_id].append((entity, token))

        for block_id, items in entities_by_block.items():
            block = block_by_id[block_id]
            block_map = parsed.html_offset_map.get(block_id)
            if block_map is None:
                raise WriteError(f"falta el mapa de desplazamientos HTML del bloque {block_id!r}")
            items.sort(key=lambda item: item[0].span.start)
            for entity, _token in items:
                if entity.span.end > len(block.text):
                    raise WriteError(
                        f"{block_id}: span [{entity.span.start}:{entity.span.end}] "
                        f"extends beyond block length {len(block.text)}"
                    )
            for fragment in block_map.fragments:
                old_value = _fragment_value(root, fragment)
                new_value = _replace_fragment_value(old_value, fragment, items)
                _set_fragment_value(root, fragment, new_value)

        # docinfo.doctype reports libxml's default HTML 4 Transitional doctype
        # even when the source never declared one, so only re-emit a doctype
        # the source actually had. Serializing straight to the source byte
        # encoding lets lxml keep characters outside that encoding (e.g. an
        # emoji entity in a cp1251 file) as character references instead of
        # crashing on .encode().
        doctype = root.getroottree().docinfo.doctype
        source_has_doctype = decoded.text.lstrip().casefold().startswith("<!doctype")
        lxml_encoding = "utf-8" if decoded.encoding == "utf-8-sig" else decoded.encoding
        serialized = html.tostring(
            root,
            encoding=lxml_encoding,
            method="html",
            doctype=doctype if source_has_doctype and doctype else None,
        )
        if decoded.encoding == "utf-8-sig":
            serialized = b"\xef\xbb\xbf" + serialized
        try:
            output_path.write_bytes(serialized)
        except OSError as exc:
            raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc


def _replace_fragment_value(
    value: str,
    fragment: HtmlSourceFragment,
    items: list[tuple[Entity, str]],
) -> str:
    if fragment.value_end > len(value):
        raise WriteError("el mapa de desplazamientos HTML apunta fuera de un valor del DOM")

    inner = value[fragment.value_start : fragment.value_end]
    out: list[str] = []
    cursor = fragment.text_start
    for entity, token in items:
        if entity.span.end <= fragment.text_start:
            continue
        if entity.span.start >= fragment.text_end:
            break
        overlap_start = max(entity.span.start, fragment.text_start)
        overlap_end = min(entity.span.end, fragment.text_end)
        if cursor < overlap_start:
            out.append(_slice_fragment(inner, fragment, cursor, overlap_start))
        if fragment.text_start <= entity.span.start < fragment.text_end:
            out.append(token)
        cursor = max(cursor, overlap_end)
    if cursor < fragment.text_end:
        out.append(_slice_fragment(inner, fragment, cursor, fragment.text_end))

    return value[: fragment.value_start] + "".join(out) + value[fragment.value_end :]


def _slice_fragment(
    inner: str,
    fragment: HtmlSourceFragment,
    start: int,
    end: int,
) -> str:
    local_start = start - fragment.text_start
    local_end = end - fragment.text_start
    return inner[local_start:local_end]


def _fragment_value(root: etree._Element, fragment: HtmlSourceFragment) -> str:
    element = _element_at_path(root, fragment.element_path)
    if fragment.slot == "text":
        return element.text or ""
    if fragment.slot == "tail":
        return element.tail or ""
    if fragment.slot == "attr":
        if fragment.attr_name is None:
            raise WriteError("fragmento de atributo HTML sin attr_name")
        return element.get(fragment.attr_name, "")
    raise WriteError(f"ranura de fragmento HTML no compatible {fragment.slot!r}")


def _set_fragment_value(
    root: etree._Element,
    fragment: HtmlSourceFragment,
    value: str,
) -> None:
    element = _element_at_path(root, fragment.element_path)
    if fragment.slot == "text":
        element.text = value
        return
    if fragment.slot == "tail":
        element.tail = value
        return
    if fragment.slot == "attr":
        if fragment.attr_name is None:
            raise WriteError("fragmento de atributo HTML sin attr_name")
        element.set(fragment.attr_name, value)
        return
    raise WriteError(f"ranura de fragmento HTML no compatible {fragment.slot!r}")


def _element_at_path(root: etree._Element, path: tuple[int, ...]) -> etree._Element:
    element = root
    for index in path:
        children = list(element)
        if index >= len(children):
            raise WriteError(f"la ruta del mapa de desplazamientos HTML {path!r} no longer exists")
        element = children[index]
    return element
