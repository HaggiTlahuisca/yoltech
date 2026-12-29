# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""DocxParser — see tech-spec §5."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

import docx as python_docx
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml import etree

from yoltech.core.errors import EncryptedFileError, ParseError
from yoltech.core.models import ParsedDocument, Run, TableCellRef, TextBlock
from yoltech.core.parsers._docx_xml import (
    NAMESPACES,
    accept_all_changes,
    remove_comments,
    sanitize_docx_package,
)

_W = f"{{{NAMESPACES['w']}}}"
_DOCUMENT_XML = "word/document.xml"
_EMBEDDED_TEXT_XML_PARTS = ("word/footnotes.xml", "word/endnotes.xml")
_IRM_SIGNATURE_NAMES = ("EncryptedPackage", "EncryptionInfo")


def _element_key(elem) -> str:
    # lxml creates short-lived Python proxies around libxml2 nodes; once a
    # El proxy se recolecta como basura y su ``id()`` se puede reutilizar para un propósito diferente.
    # elemento, lo que provoca falsos positivos de deduplicación que eliminan silenciosamente las celdas de la tabla.
    # XPath se deriva de la posición del árbol y sobrevive al GC.
    return elem.getroottree().getpath(elem)


class DocxParser:
    def parse(self, path: Path) -> ParsedDocument:
        try:
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                if any(name in names for name in _IRM_SIGNATURE_NAMES):
                    raise EncryptedFileError(str(path), reason="IRM-protected docx")
        except zipfile.BadZipFile as exc:
            raise ParseError(f"{path}: paquete DOCX no válido ({exc})") from exc

        try:
            package = sanitize_docx_package(path)
        except (zipfile.BadZipFile, etree.XMLSyntaxError) as exc:
            if isinstance(exc, etree.XMLSyntaxError):
                malformed_part = self._find_malformed_text_xml_part(path)
                if malformed_part is not None:
                    xml_name, part_exc = malformed_part
                    raise ParseError(f"{path}: malformed {xml_name} ({part_exc})") from part_exc
            raise ParseError(f"{path}: no se pudo sanear docx package ({exc})") from exc

        try:
            with zipfile.ZipFile(BytesIO(package)) as zf:
                names = set(zf.namelist())
                if _DOCUMENT_XML not in names:
                    raise ParseError(f"{path}: missing {_DOCUMENT_XML}")
                raw_document = zf.read(_DOCUMENT_XML)
                other_parts = {name: zf.read(name) for name in names if name != _DOCUMENT_XML}
        except zipfile.BadZipFile as exc:
            raise ParseError(f"{path}: paquete DOCX no válido ({exc})") from exc

        # El desinfectante del paquete compartido ya aceptó realizar un seguimiento de los cambios y
        # Se eliminaron los comentarios en todas las partes XML con texto compatibles. Mantener
        # Esta verificación del cuerpo aquí, por lo que DOCX con formato incorrecto falla antes de python-docx.
        try:
            root = etree.fromstring(raw_document)
        except etree.XMLSyntaxError as exc:
            raise ParseError(f"{path}: malformed {_DOCUMENT_XML} ({exc})") from exc
        body = root.find(f"{_W}body")
        if body is None:
            raise ParseError(f"{path}: falta el elemento w:body en {_DOCUMENT_XML}")

        try:
            doc = python_docx.Document(BytesIO(package))
        except PackageNotFoundError as exc:
            raise ParseError(f"{path}: python-docx rechazó el paquete ({exc})") from exc

        text_blocks = self._iter_container_blocks(doc, "body")
        text_blocks.extend(self._collect_headers_footers(doc))
        text_blocks.extend(self._collect_footnotes_endnotes(other_parts, path))

        return ParsedDocument(format="docx", text_blocks=text_blocks, warnings=[])

    @staticmethod
    def _find_malformed_text_xml_part(
        path: Path,
    ) -> tuple[str, etree.XMLSyntaxError] | None:
        try:
            with zipfile.ZipFile(path) as zf:
                for xml_name in zf.namelist():
                    if not DocxParser._is_text_xml_part(xml_name):
                        continue
                    try:
                        etree.fromstring(zf.read(xml_name))
                    except etree.XMLSyntaxError as exc:
                        return xml_name, exc
        except zipfile.BadZipFile:
            return None
        return None

    @staticmethod
    def _is_text_xml_part(xml_name: str) -> bool:
        return (
            xml_name == _DOCUMENT_XML
            or xml_name in _EMBEDDED_TEXT_XML_PARTS
            or (xml_name.startswith("word/header") and xml_name.endswith(".xml"))
            or (xml_name.startswith("word/footer") and xml_name.endswith(".xml"))
        )

    def _paragraph_block(
        self,
        paragraph: Paragraph,
        block_id: str,
        table_cell: TableCellRef | None = None,
    ) -> TextBlock:
        cursor = 0
        runs: list[Run] = []
        parts: list[str] = []
        for r_idx, run in enumerate(paragraph.runs):
            run_text = run.text
            parts.append(run_text)
            runs.append(Run(run_id=r_idx, text_start=cursor, text_end=cursor + len(run_text)))
            cursor += len(run_text)
        return TextBlock(block_id=block_id, text="".join(parts), runs=runs, table=table_cell)

    def _iter_container_blocks(
        self,
        container,
        region_id: str,
        seen_paragraphs: set[str] | None = None,
        table_cell: TableCellRef | None = None,
    ) -> list[TextBlock]:
        blocks: list[TextBlock] = []
        paragraph_idx = 0
        table_idx = 0
        for item in container.iter_inner_content():
            if isinstance(item, Paragraph):
                if seen_paragraphs is not None:
                    paragraph_key = _element_key(item._p)
                    if paragraph_key in seen_paragraphs:
                        continue
                    seen_paragraphs.add(paragraph_key)
                blocks.append(
                    self._paragraph_block(
                        item,
                        f"{region_id}/p_{paragraph_idx}",
                        table_cell=table_cell,
                    )
                )
                paragraph_idx += 1
            elif isinstance(item, Table):
                blocks.extend(
                    self._iter_table_blocks(
                        item,
                        f"{region_id}/table_{table_idx}",
                        seen_paragraphs=seen_paragraphs,
                    )
                )
                table_idx += 1
        return blocks

    def _iter_table_blocks(
        self,
        table: Table,
        region_id: str,
        seen_paragraphs: set[str] | None = None,
    ) -> list[TextBlock]:
        blocks: list[TextBlock] = []
        seen_cells: set[str] = set()
        if seen_paragraphs is None:
            seen_paragraphs = set()
        row_count = len(table.rows)
        col_count = max((len(row.cells) for row in table.rows), default=0)
        for r_idx, row in enumerate(table.rows):
            for c_idx, cell in enumerate(row.cells):
                cell_key = _element_key(cell._tc)
                if cell_key in seen_cells:
                    continue
                seen_cells.add(cell_key)
                cell_ref = TableCellRef(
                    table_id=region_id,
                    row=r_idx,
                    col=c_idx,
                    row_count=row_count,
                    col_count=col_count,
                )
                blocks.extend(
                    self._iter_container_blocks(
                        cell,
                        f"{region_id}/r_{r_idx}/c_{c_idx}",
                        seen_paragraphs=seen_paragraphs,
                        table_cell=cell_ref,
                    )
                )
        return blocks

    def _collect_headers_footers(self, doc) -> list[TextBlock]:
        # Las secciones cuyo encabezado/pie de página esté ``vinculado_a_anterior`` reutilizan el
        # parte de la sección anterior: python-docx expone lo heredado
        # parte de la sección anterior, por lo que omitir el enlace aquí evita
        # extraer dos veces el mismo texto. Documentos de varias secciones con
        # *nueva* La PII en un encabezado heredado está fuera del alcance del Sprint 1;
        # Vuelva a consultar si los documentos legales piloto revelan el patrón.
        blocks: list[TextBlock] = []
        for sec_idx, section in enumerate(doc.sections):
            for kind, accessor in (
                ("default", "header"),
                ("first", "first_page_header"),
                ("even", "even_page_header"),
            ):
                part = getattr(section, accessor, None)
                if part is None or getattr(part, "is_linked_to_previous", True):
                    continue
                blocks.extend(self._iter_container_blocks(part, f"header_{sec_idx}_{kind}"))
            for kind, accessor in (
                ("default", "footer"),
                ("first", "first_page_footer"),
                ("even", "even_page_footer"),
            ):
                part = getattr(section, accessor, None)
                if part is None or getattr(part, "is_linked_to_previous", True):
                    continue
                blocks.extend(self._iter_container_blocks(part, f"footer_{sec_idx}_{kind}"))
        return blocks

    def _collect_footnotes_endnotes(
        self,
        parts: dict[str, bytes],
        path: Path,
    ) -> list[TextBlock]:
        blocks: list[TextBlock] = []
        for region, xml_name in (
            ("footnotes", "word/footnotes.xml"),
            ("endnotes", "word/endnotes.xml"),
        ):
            if xml_name not in parts:
                continue
            try:
                root = etree.fromstring(parts[xml_name])
            except etree.XMLSyntaxError as exc:
                raise ParseError(f"{path}: malformed {xml_name} ({exc})") from exc
            accept_all_changes(root)
            remove_comments(root)
            tag = "footnote" if region == "footnotes" else "endnote"
            for note in root.iter(f"{_W}{tag}"):
                note_type = note.get(f"{_W}type")
                if note_type in {"separator", "continuationSeparator", "continuationNotice"}:
                    continue
                note_id = note.get(f"{_W}id", "")
                for p_idx, paragraph in enumerate(note.iter(f"{_W}p")):
                    cursor = 0
                    runs: list[Run] = []
                    parts_str: list[str] = []
                    for r_idx, run in enumerate(paragraph.iter(f"{_W}r")):
                        run_text = "".join(t.text or "" for t in run.iter(f"{_W}t"))
                        parts_str.append(run_text)
                        runs.append(
                            Run(
                                run_id=r_idx,
                                text_start=cursor,
                                text_end=cursor + len(run_text),
                            )
                        )
                        cursor += len(run_text)
                    # El "|" el delimitador es privado para esta región; él
                    # nunca aparece en los ID de notas OOXML (que son números enteros)
                    # ni en índices de párrafos OOXML, por lo que el escritor puede
                    # split unambiguously.
                    blocks.append(
                        TextBlock(
                            block_id=f"{region}/p_{note_id}|{p_idx}",
                            text="".join(parts_str),
                            runs=runs,
                        )
                    )
        return blocks
