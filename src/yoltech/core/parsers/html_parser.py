# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""HtmlParser para entradas .html y .htm."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from lxml import etree, html

from yoltech.core.errors import ParseError, UnsupportedFormatError
from yoltech.core.models import (
    HtmlBlockMap,
    HtmlSourceFragment,
    ParsedDocument,
    TextBlock,
)
from yoltech.core.parsers._plain_text import decode_plain_text_bytes

_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "body",
    "caption",
    "dd",
    "div",
    "dt",
    "figcaption",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "li",
    "main",
    "nav",
    "p",
    "pre",
    "section",
    "td",
    "th",
}
_PROTECTED_TAGS = {"head", "meta", "script", "style"}
_ATTRIBUTES = {"alt", "title"}
_HREF_PREFIXES = ("mailto:", "tel:")


class HtmlParser:
    """Extraiga texto a nivel de bloque y atributos que contengan PII de HTML."""

    def parse(self, path: Path) -> ParsedDocument:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ParseError(f"{path}: no se pudo leer html file ({exc})") from exc

        try:
            decoded = decode_plain_text_bytes(raw, path=path)
        except UnsupportedFormatError:
            raise

        root = _parse_html(decoded.text, path)
        text_blocks: list[TextBlock] = []
        html_offset_map: dict[str, HtmlBlockMap] = {}

        saw_block_element = False
        for element in root.iter():
            if not _is_element(element) or _is_protected_element(element):
                continue
            tag = _tag_name(element)
            if tag in _BLOCK_TAGS:
                saw_block_element = True
                text, fragments = _collect_block_text(root, element)
                if text.strip():
                    block_id = f"html/block/{len(text_blocks)}"
                    text_blocks.append(TextBlock(block_id=block_id, text=text))
                    html_offset_map[block_id] = HtmlBlockMap(fragments=fragments)
            for attr_name in _pii_attribute_names(element):
                value = element.get(attr_name)
                if not value:
                    continue
                block_id = f"html/attr/{len(text_blocks)}/{attr_name}"
                text_blocks.append(TextBlock(block_id=block_id, text=value))
                html_offset_map[block_id] = HtmlBlockMap(
                    fragments=[
                        HtmlSourceFragment(
                            element_path=_element_path(root, element),
                            slot="attr",
                            attr_name=attr_name,
                            text_start=0,
                            text_end=len(value),
                            value_start=0,
                            value_end=len(value),
                        )
                    ]
                )

        if not saw_block_element and not _is_protected_element(root):
            # Las entradas de fragmentos (raíces lxml como <span>/<a> o texto sin formato) tienen
            # ningún contenedor a nivel de bloque; sin esto todo el documento
            # produciría cero bloques de texto y la PII pasaría.
            text, fragments = _collect_block_text(root, root)
            if text.strip():
                block_id = f"html/block/{len(text_blocks)}"
                text_blocks.append(TextBlock(block_id=block_id, text=text))
                html_offset_map[block_id] = HtmlBlockMap(fragments=fragments)

        return ParsedDocument(
            format="html",
            text_blocks=text_blocks,
            warnings=[],
            source_encoding=decoded.encoding,
            html_offset_map=html_offset_map,
        )


def _parse_html(text: str, path: Path) -> html.HtmlElement:
    if not text.strip():
        return html.fromstring("<html></html>")
    try:
        return html.fromstring(text)
    except (etree.ParserError, etree.XMLSyntaxError) as exc:
        raise ParseError(f"{path}: no se pudo analizar html ({exc})") from exc


def _collect_block_text(
    root: etree._Element,
    block: etree._Element,
) -> tuple[str, list[HtmlSourceFragment]]:
    parts: list[str] = []
    fragments: list[HtmlSourceFragment] = []
    cursor = 0

    def append_value(
        owner: etree._Element,
        slot: Literal["text", "tail"],
        value: str | None,
    ) -> None:
        nonlocal cursor
        if not value:
            return
        start = cursor
        cursor += len(value)
        parts.append(value)
        fragments.append(
            HtmlSourceFragment(
                element_path=_element_path(root, owner),
                slot=slot,
                text_start=start,
                text_end=cursor,
                value_start=0,
                value_end=len(value),
            )
        )

    def walk(element: etree._Element) -> None:
        append_value(element, "text", element.text)
        for child in element:
            if _is_element(child) and not _is_protected_element(child):
                if child is not block and _tag_name(child) in _BLOCK_TAGS:
                    append_value(child, "tail", child.tail)
                    continue
                walk(child)
            append_value(child, "tail", child.tail)

    walk(block)
    return "".join(parts), fragments


def _pii_attribute_names(element: etree._Element) -> list[str]:
    if _is_protected_element(element):
        return []
    names: list[str] = []
    href = element.get("href")
    if href is not None and href.strip().casefold().startswith(_HREF_PREFIXES):
        names.append("href")
    for attr_name in _ATTRIBUTES:
        if element.get(attr_name):
            names.append(attr_name)
    return names


def _element_path(root: etree._Element, element: etree._Element) -> tuple[int, ...]:
    if element is root:
        return ()
    path: list[int] = []
    current: etree._Element | None = element
    while current is not None and current is not root:
        parent = current.getparent()
        if parent is None:
            raise ParseError("el elemento HTML se desvinculó del documento analizado")
        path.append(parent.index(current))
        current = parent
    path.reverse()
    return tuple(path)


def _is_element(node: etree._Element) -> bool:
    return isinstance(getattr(node, "tag", None), str)


def _is_protected_element(element: etree._Element) -> bool:
    return _tag_name(element) in _PROTECTED_TAGS


def _tag_name(element: etree._Element) -> str:
    return str(element.tag).casefold()
