# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""DocxWriter — in-place run-level replacement (§5)."""

from __future__ import annotations

import zipfile
from collections import defaultdict
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import TypeVar

import docx as python_docx
from lxml import etree

from yoltech.core.errors import WriteError
from yoltech.core.models import Entity, ParsedDocument, Run, TextBlock
from yoltech.core.parsers._docx_xml import (
    NAMESPACES,
    sanitize_docx_package,
    sanitize_docx_package_bytes,
)

_W = f"{{{NAMESPACES['w']}}}"
_XML = "{http://www.w3.org/XML/1998/namespace}"
_NOTE_PARTS = {
    "footnotes": ("word/footnotes.xml", "footnote"),
    "endnotes": ("word/endnotes.xml", "endnote"),
}
RunRefT = TypeVar("RunRefT")


class DocxWriter:
    output_suffix = ".docx"

    def write(
        self,
        *,
        input_path: Path,
        parsed: ParsedDocument,
        mapping: dict[Entity, str],
        output_path: Path,
    ) -> None:
        sanitized_input = sanitize_docx_package(input_path)
        sanitized_parts = self._zip_parts(sanitized_input)
        doc = python_docx.Document(BytesIO(sanitized_input))

        blocks_by_id: dict[str, TextBlock] = {b.block_id: b for b in parsed.text_blocks}
        entities_by_block: dict[str, list[tuple[Entity, str]]] = defaultdict(list)
        for entity, token in mapping.items():
            entities_by_block[entity.span.block_id].append((entity, token))

        for block_id, items in entities_by_block.items():
            if self._is_note_block(block_id):
                continue
            block = blocks_by_id.get(block_id)
            if block is None:
                if self._has_manual_override(items):
                    raise WriteError(f"manual_override anchor {block_id} not found")
                raise WriteError(f"no se pudo resolver el bloque de texto {block_id!r}")
            try:
                paragraph = self._resolve_paragraph(doc, block_id)
            except (IndexError, ValueError) as exc:
                raise WriteError(
                    f"no se pudo resolver el párrafo DOCX del bloque {block_id!r}"
                ) from exc
            if paragraph is None:
                raise WriteError(f"no se pudo resolver el párrafo DOCX del bloque {block_id!r}")
            # Right-to-left ordering keeps earlier offsets valid as we
            # mutate the paragraph in place.
            items.sort(key=lambda item: item[0].span.start, reverse=True)
            for entity, token in items:
                self._apply_replacement(block, paragraph, entity, token)

        try:
            saved = BytesIO()
            doc.save(saved)
            output_bytes = self._apply_note_replacements(
                package=saved.getvalue(),
                source_parts=sanitized_parts,
                blocks_by_id=blocks_by_id,
                entities_by_block=entities_by_block,
            )
            output_path.write_bytes(sanitize_docx_package_bytes(output_bytes))
        except OSError as exc:
            raise WriteError(f"no se pudo escribir {output_path}: {exc}") from exc

    def _apply_replacement(
        self,
        block: TextBlock,
        paragraph,
        entity: Entity,
        token: str,
    ) -> None:
        span = entity.span
        first, last = self._find_run_range(block.runs, span.start, span.end)

        first_local_start = span.start - first.text_start
        last_local_end = span.end - last.text_start

        paragraph_runs = paragraph.runs
        self._prevalidate_replacement_runs(
            paragraph_runs,
            block.runs,
            first=first,
            last=last,
            block_id=block.block_id,
        )
        first_run = self._run_at(paragraph_runs, first.run_id, block_id=block.block_id)
        if first.run_id == last.run_id:
            # Single-run path.
            first_run.text = (
                first_run.text[:first_local_start] + token + first_run.text[last_local_end:]
            )
            return

        last_run = self._run_at(paragraph_runs, last.run_id, block_id=block.block_id)
        last_run_suffix = last_run.text[last_local_end:]

        first_run.text = first_run.text[:first_local_start] + token

        # Strip text from all intermediate runs (style preserved, content empty).
        for mid in block.runs:
            if mid.run_id <= first.run_id or mid.run_id >= last.run_id:
                continue
            self._run_at(paragraph_runs, mid.run_id, block_id=block.block_id).text = ""

        last_run.text = last_run_suffix

    def _prevalidate_replacement_runs(
        self,
        runs: Sequence[RunRefT],
        block_runs: list[Run],
        *,
        first: Run,
        last: Run,
        block_id: str,
    ) -> None:
        self._run_at(runs, first.run_id, block_id=block_id)
        if first.run_id == last.run_id:
            return
        self._run_at(runs, last.run_id, block_id=block_id)
        for mid in self._intermediate_runs(block_runs, first=first, last=last):
            self._run_at(runs, mid.run_id, block_id=block_id)

    @staticmethod
    def _intermediate_runs(block_runs: list[Run], *, first: Run, last: Run) -> list[Run]:
        return [run for run in block_runs if first.run_id < run.run_id < last.run_id]

    @staticmethod
    def _run_at(runs: Sequence[RunRefT], run_id: int, *, block_id: str) -> RunRefT:
        if run_id < 0 or run_id >= len(runs):
            raise WriteError(f"{block_id}: run_id {run_id} está fuera de los tramos disponibles ({len(runs)})")
        return runs[run_id]

    def _find_run_range(
        self,
        runs: list[Run],
        start: int,
        end: int,
    ) -> tuple[Run, Run]:
        first: Run | None = None
        last: Run | None = None
        for r in runs:
            if first is None and r.text_start <= start < r.text_end:
                first = r
            if r.text_start < end <= r.text_end:
                last = r
        if first is None or last is None:
            raise WriteError(
                f"could not map span [{start}:{end}] to runs in this block — "
                f"the span may extend beyond the paragraph"
            )
        return first, last

    @staticmethod
    def _has_manual_override(items: list[tuple[Entity, str]]) -> bool:
        return any(entity.detector == "manual_override" for entity, _token in items)

    def _resolve_container_paragraph(self, container, path: str):
        segments = path.split("/")
        current = container
        idx = 0
        while idx < len(segments):
            segment = segments[idx]
            if segment.startswith("p_"):
                return current.paragraphs[int(segment.removeprefix("p_"))]
            if segment.startswith("table_"):
                table = current.tables[int(segment.removeprefix("table_"))]
                row = table.rows[int(segments[idx + 1].removeprefix("r_"))]
                cell = row.cells[int(segments[idx + 2].removeprefix("c_"))]
                current = cell
                idx += 3
                continue
            raise ValueError(f"segmento de ruta de bloque DOCX no compatible {segment!r}")
        return None

    def _resolve_paragraph(self, doc, block_id: str):
        if block_id.startswith("body/"):
            return self._resolve_container_paragraph(doc, block_id.removeprefix("body/"))
        if block_id.startswith("header_") or block_id.startswith("footer_"):
            region, _kind_and_para = block_id.split("/", 1)
            is_header = region.startswith("header_")
            kind_part = (
                region.removeprefix("header_") if is_header else region.removeprefix("footer_")
            )
            sec_idx_str, kind = kind_part.split("_", 1)
            sec_idx = int(sec_idx_str)
            section = doc.sections[sec_idx]
            attr = self._region_attr(block_id, kind)
            container = getattr(section, attr, None)
            if container is None:
                return None
            return self._resolve_container_paragraph(container, _kind_and_para)
        return None

    @staticmethod
    def _region_attr(block_id: str, kind: str) -> str:
        if block_id.startswith("header_"):
            attrs = {
                "default": "header",
                "first": "first_page_header",
                "even": "even_page_header",
            }
        else:
            attrs = {
                "default": "footer",
                "first": "first_page_footer",
                "even": "even_page_footer",
            }
        try:
            return attrs[kind]
        except KeyError as exc:
            raise ValueError(f"tipo de encabezado o pie DOCX no compatible {kind!r}") from exc

    def _apply_note_replacements(
        self,
        *,
        package: bytes,
        source_parts: dict[str, bytes],
        blocks_by_id: dict[str, TextBlock],
        entities_by_block: dict[str, list[tuple[Entity, str]]],
    ) -> bytes:
        parts = self._zip_parts(package)
        order = self._zip_order(package)

        for region, (xml_name, tag_name) in _NOTE_PARTS.items():
            if xml_name not in source_parts:
                continue

            root = etree.fromstring(source_parts[xml_name])
            region_items = {
                block_id: items
                for block_id, items in entities_by_block.items()
                if block_id.startswith(f"{region}/")
            }
            for block_id, items in region_items.items():
                block = blocks_by_id[block_id]
                paragraph = self._resolve_note_paragraph(root, block_id, tag_name)
                items.sort(key=lambda item: item[0].span.start, reverse=True)
                for entity, token in items:
                    self._apply_xml_replacement(block, paragraph, entity, token)

            parts[xml_name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8")
            if xml_name not in order:
                order.append(xml_name)

        return self._zip_bytes(parts, order)

    def _resolve_note_paragraph(
        self,
        root: etree._Element,
        block_id: str,
        tag_name: str,
    ) -> etree._Element:
        note_id, paragraph_idx = self._parse_note_block_id(block_id)
        for note in root.iter(f"{_W}{tag_name}"):
            if note.get(f"{_W}id") != note_id:
                continue
            paragraphs = list(note.iter(f"{_W}p"))
            if paragraph_idx >= len(paragraphs):
                break
            return paragraphs[paragraph_idx]
        raise WriteError(f"no se pudo resolver el párrafo de nota DOCX del bloque {block_id!r}")

    @staticmethod
    def _parse_note_block_id(block_id: str) -> tuple[str, int]:
        # block_id is shaped as "<region>/p_<note_id>|<paragraph_idx>" where
        # "|" is a private delimiter chosen because it never appears in OOXML
        # note IDs (integers) nor in paragraph indices.
        _region, paragraph_id = block_id.split("/", 1)
        note_id, paragraph_idx = paragraph_id.removeprefix("p_").rsplit("|", 1)
        return note_id, int(paragraph_idx)

    def _apply_xml_replacement(
        self,
        block: TextBlock,
        paragraph: etree._Element,
        entity: Entity,
        token: str,
    ) -> None:
        span = entity.span
        first, last = self._find_run_range(block.runs, span.start, span.end)
        runs = list(paragraph.iter(f"{_W}r"))

        first_local_start = span.start - first.text_start
        last_local_end = span.end - last.text_start

        self._prevalidate_replacement_runs(
            runs,
            block.runs,
            first=first,
            last=last,
            block_id=block.block_id,
        )
        first_run = self._run_at(runs, first.run_id, block_id=block.block_id)
        if first.run_id == last.run_id:
            text = self._xml_run_text(first_run)
            self._set_xml_run_text(
                first_run,
                text[:first_local_start] + token + text[last_local_end:],
            )
            return

        last_run = self._run_at(runs, last.run_id, block_id=block.block_id)
        first_text = self._xml_run_text(first_run)
        last_suffix = self._xml_run_text(last_run)[last_local_end:]

        self._set_xml_run_text(first_run, first_text[:first_local_start] + token)
        for mid in self._intermediate_runs(block.runs, first=first, last=last):
            self._set_xml_run_text(
                self._run_at(runs, mid.run_id, block_id=block.block_id),
                "",
            )
        self._set_xml_run_text(last_run, last_suffix)

    @staticmethod
    def _xml_run_text(run: etree._Element) -> str:
        return "".join(t.text or "" for t in run.iter(f"{_W}t"))

    @staticmethod
    def _set_xml_run_text(run: etree._Element, text: str) -> None:
        # Note (Sprint-1 limitation): collapses all <w:t> siblings of a run
        # into the first one. If a run originally contained
        # <w:t>foo</w:t><w:br/><w:t>bar</w:t>, the <w:br/> is preserved but
        # the second <w:t> is removed. Sprint-1 detectors (email/phone) never
        # span an intra-run line break, so this is safe today. Revisit when
        # NER lands in Sprint 2 — Person/Address may legitimately span a
        # soft break.
        texts = list(run.iter(f"{_W}t"))
        if not texts:
            text_el = etree.Element(f"{_W}t")
            run.append(text_el)
            texts = [text_el]

        texts[0].text = text
        if text[:1].isspace() or text[-1:].isspace():
            texts[0].set(f"{_XML}space", "preserve")
        elif f"{_XML}space" in texts[0].attrib:
            del texts[0].attrib[f"{_XML}space"]

        for extra in texts[1:]:
            parent = extra.getparent()
            if parent is not None:
                parent.remove(extra)

    @staticmethod
    def _is_note_block(block_id: str) -> bool:
        return block_id.startswith("footnotes/") or block_id.startswith("endnotes/")

    @staticmethod
    def _zip_parts(package: bytes) -> dict[str, bytes]:
        with zipfile.ZipFile(BytesIO(package)) as zf:
            return {name: zf.read(name) for name in zf.namelist()}

    @staticmethod
    def _zip_order(package: bytes) -> list[str]:
        with zipfile.ZipFile(BytesIO(package)) as zf:
            return zf.namelist()

    @staticmethod
    def _zip_bytes(parts: dict[str, bytes], order: list[str]) -> bytes:
        out = BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            written: set[str] = set()
            for name in order:
                if name in parts and name not in written:
                    zout.writestr(name, parts[name])
                    written.add(name)
            for name, data in parts.items():
                if name not in written:
                    zout.writestr(name, data)
        return out.getvalue()
