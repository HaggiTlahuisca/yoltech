# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Ayudantes lxml para análisis/escritura de docx: consulte la especificación técnica §5.

Módulo privado (prefijo de guión bajo). DocxParser y DocxWriter son los
personas que llaman; Las pruebas pueden importar los ayudantes directamente.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from lxml import etree # type: ignore

# Espacios de nombres OOXML que tocamos en MVP-0. Agregue nuevos aquí como sprints posteriores
# los necesita (por ejemplo, ``"r"`` para referencias de relaciones).
NAMESPACES: dict[str, str] = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}

_W = f"{{{NAMESPACES['w']}}}"
_CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
_RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"

_TEXT_XML_PARTS = (
    "word/document.xml",
    "word/footnotes.xml",
    "word/endnotes.xml",
)

_COMMENT_RELATIONSHIP_TYPES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments",
    "http://schemas.microsoft.com/office/2011/relationships/commentsExtended",
    "http://schemas.microsoft.com/office/2016/09/relationships/commentsIds",
}


def accept_all_changes(root: etree._Element) -> None:
    """Aplique ``w:ins`` / ``w:del`` aceptar todo en su lugar.

    - ``<w:ins>...</w:ins>`` se reemplaza por sus hijos (el texto insertado
      se convierte en contenido regular)
    - ``<w:del>...</w:del>`` se elimina al por mayor (el texto eliminado se elimina)

    El orden importa: suelte las eliminaciones ANTES de desenvolver las inserciones para que cualquier
    ``<w:ins>`` anidado dentro de ``<w:del>`` también se elimina.
    """
    # 1) eliminar eliminaciones (también cubre ins-in-del anidados)
    for el in list(root.iter(f"{_W}del")):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)

    # 2) unwrap remaining inserts
    for el in list(root.iter(f"{_W}ins")):
        parent = el.getparent()
        if parent is None:
            continue
        idx = list(parent).index(el)
        for offset, child in enumerate(list(el)):
            parent.insert(idx + offset, child)
        parent.remove(el)


def remove_comments(root: etree._Element) -> None:
    """Elimine ``w:commentRangeStart``, ``w:commentRangeEnd`` y
    Marcadores ``w:commentReference`` en línea.

    La parte separada ``word/comments.xml`` se elimina del archivo compartido.
    paquete de desinfectante.
    """
    for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
        for el in list(root.iter(f"{_W}{tag}")):
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)


def sanitize_docx_package(path: Path) -> bytes:
    """Devuelva un paquete docx con seguimiento de cambios aceptados y comentarios eliminados."""

    with zipfile.ZipFile(path) as zin:
        return sanitize_docx_package_bytes(zin)


def sanitize_docx_package_bytes(source: bytes | zipfile.ZipFile) -> bytes:
    """Desinfecta un paquete docx de ``bytes`` o un ``ZipFile`` abierto."""

    if isinstance(source, bytes):
        with zipfile.ZipFile(BytesIO(source)) as zin:
            return _sanitize_zip(zin)
    return _sanitize_zip(source)


def _sanitize_zip(zin: zipfile.ZipFile) -> bytes:
    out = BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            name = info.filename
            if _is_comment_part(name):
                continue

            data = zin.read(name)
            if _should_clean_word_xml(name):
                data = _clean_word_xml(data)
            elif name.endswith(".rels"):
                data = _drop_comment_relationships(data)
            elif name == "[Content_Types].xml":
                data = _drop_comment_content_types(data)

            zout.writestr(name, data)
    return out.getvalue()


def _should_clean_word_xml(name: str) -> bool:
    return (
        name in _TEXT_XML_PARTS
        or (name.startswith("word/header") and name.endswith(".xml"))
        or (name.startswith("word/footer") and name.endswith(".xml"))
    )


def _clean_word_xml(data: bytes) -> bytes:
    root = etree.fromstring(data)
    accept_all_changes(root)
    remove_comments(root)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _is_comment_part(name: str) -> bool:
    return name.startswith("word/comments") and name.endswith(".xml")


def _drop_comment_relationships(data: bytes) -> bytes:
    root = etree.fromstring(data)
    changed = False
    for rel in list(root.iter(f"{{{_RELATIONSHIPS}}}Relationship")):
        rel_type = rel.get("Type")
        target = rel.get("Target", "")
        if rel_type in _COMMENT_RELATIONSHIP_TYPES or target.startswith("comments"):
            parent = rel.getparent()
            if parent is not None:
                parent.remove(rel)
                changed = True
    if not changed:
        return data
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _drop_comment_content_types(data: bytes) -> bytes:
    root = etree.fromstring(data)
    changed = False
    for override in list(root.iter(f"{{{_CONTENT_TYPES}}}Override")):
        part_name = override.get("PartName", "")
        if part_name.startswith("/word/comments") and part_name.endswith(".xml"):
            parent = override.getparent()
            if parent is not None:
                parent.remove(override)
                changed = True
    if not changed:
        return data
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")
