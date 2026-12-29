# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Limpieza de metadatos OOXML compartidos para paquetes docx/xlsx."""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

from lxml import etree # pyright: ignore[reportAttributeAccessIssue]

_CORE_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
}

_CORE_TARGETS = (
    "dc:creator",
    "cp:lastModifiedBy",
    "dc:title",
    "dc:subject",
    "dc:description",
    "cp:keywords",
    "dcterms:created",
    "dcterms:modified",
)
_APP_TARGETS = {"Company", "Manager", "Author", "LastAuthor", "Template"}
_CUSTOM_PROPS = "docProps/custom.xml"


def clean_ooxml_metadata(path: Path) -> None:
    with zipfile.ZipFile(path) as zin:
        contents = {name: zin.read(name) for name in zin.namelist()}

    if "docProps/core.xml" in contents:
        contents["docProps/core.xml"] = _clean_core_xml(contents["docProps/core.xml"])
    if "docProps/app.xml" in contents:
        contents["docProps/app.xml"] = _clean_app_xml(contents["docProps/app.xml"])

    for name in list(contents):
        if _is_custom_xml_member(name):
            contents.pop(name, None)

    if "[Content_Types].xml" in contents:
        contents["[Content_Types].xml"] = _drop_partname_prefix(
            contents["[Content_Types].xml"],
            "/customXml/",
        )
    if "_rels/.rels" in contents:
        contents["_rels/.rels"] = _drop_relationship_target_prefix(
            contents["_rels/.rels"],
            "customXml/",
        )
    for name in list(contents):
        if name.endswith(".rels"):
            contents[name] = _drop_relationship_target_prefix(contents[name], "customXml/")

    # Suelte custom.xml Y borre sus referencias para que el docx/xlsx resultante
    # pasa la validación de python-docx/Word/LibreOffice. Dejando huérfano
    # referencia en [Content_Types].xml o _rels/.rels hace que los abridores
    # raise `KeyError: docProps/custom.xml` when walking parts.
    if contents.pop(_CUSTOM_PROPS, None) is not None:
        if "[Content_Types].xml" in contents:
            contents["[Content_Types].xml"] = _drop_content_type_override(
                contents["[Content_Types].xml"], _CUSTOM_PROPS
            )
        if "_rels/.rels" in contents:
            contents["_rels/.rels"] = _drop_relationship_to(contents["_rels/.rels"], _CUSTOM_PROPS)

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zout:
        for name, data in contents.items():
            zout.writestr(name, data)
    path.write_bytes(buffer.getvalue())


def _is_custom_xml_member(name: str) -> bool:
    return name.startswith("customXml/")


def _drop_content_type_override(data: bytes, member: str) -> bytes:
    """Elimine la entrada <Override PartName="/{member}"/> de [Content_Types].xml."""
    root = etree.fromstring(data)
    ns = root.nsmap.get(None) or "http://schemas.openxmlformats.org/package/2006/content-types"
    target = f"/{member}"
    for override in root.findall(f"{{{ns}}}Override"):
        if override.get("PartName") == target:
            root.remove(override)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _drop_partname_prefix(data: bytes, prefix: str) -> bytes:
    root = etree.fromstring(data)
    ns = root.nsmap.get(None) or "http://schemas.openxmlformats.org/package/2006/content-types"
    for override in list(root.findall(f"{{{ns}}}Override")):
        if (override.get("PartName") or "").startswith(prefix):
            root.remove(override)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _drop_relationship_to(data: bytes, member: str) -> bytes:
    """Elimine <Relationship Target="{member}"/> (o absoluto) de un archivo .rels."""
    root = etree.fromstring(data)
    ns = root.nsmap.get(None) or "http://schemas.openxmlformats.org/package/2006/relationships"
    targets = {member, f"/{member}"}
    for rel in root.findall(f"{{{ns}}}Relationship"):
        if rel.get("Target") in targets:
            root.remove(rel)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _drop_relationship_target_prefix(data: bytes, prefix: str) -> bytes:
    root = etree.fromstring(data)
    ns = root.nsmap.get(None) or "http://schemas.openxmlformats.org/package/2006/relationships"
    for rel in list(root.findall(f"{{{ns}}}Relationship")):
        target = rel.get("Target") or ""
        normalized = target.lstrip("/")
        while normalized.startswith("../"):
            normalized = normalized.removeprefix("../")
        if normalized.startswith(prefix):
            root.remove(rel)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _clean_core_xml(data: bytes) -> bytes:
    root = etree.fromstring(data)
    for target in _CORE_TARGETS:
        prefix, _, tag = target.partition(":")
        ns = _CORE_NS[prefix]
        for element in root.findall(f"{{{ns}}}{tag}"):
            element.text = ""
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _clean_app_xml(data: bytes) -> bytes:
    root = etree.fromstring(data)
    for child in list(root):
        if etree.QName(child).localname in _APP_TARGETS:
            child.text = ""
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")
