# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Advertencias de cobertura por formato (especificación técnica §18)."""

from __future__ import annotations

import contextlib
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from lxml import etree, html # type: ignore

from yoltech.core import pdf_image_rules
from yoltech.core.errors import UnsupportedFormatError
from yoltech.core.models import Warning_
from yoltech.core.parsers._docx_xml import NAMESPACES
from yoltech.core.parsers._plain_text import decode_plain_text_bytes

if TYPE_CHECKING:
    import pymupdf

_W_NS = NAMESPACES["w"]
_MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_Tier = Literal["informational", "risky", "unsafe"]


def scan_docx(path: Path) -> list[Warning_]:
    warnings: list[Warning_] = []
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            custom_xml_payloads = [
                zf.read(name) for name in names if _is_custom_xml_payload_part(name)
            ]
            body_xml = zf.read("word/document.xml") if "word/document.xml" in names else None
            rels_xml = (
                zf.read("word/_rels/document.xml.rels")
                if "word/_rels/document.xml.rels" in names
                else None
            )
    except zipfile.BadZipFile:
        return warnings

    if any(not _is_default_empty_bibliography_custom_xml(data) for data in custom_xml_payloads):
        warnings.append(
            Warning_(
                code="DOCX_CUSTOMXML_UNSUPPORTED",
                message="las partes XML personalizadas no se anonimizan",
                tier="unsafe",
            )
        )

    if body_xml is None:
        return warnings

    try:
        root = etree.fromstring(body_xml)
    except etree.XMLSyntaxError:
        return warnings
    body = root.find(f"{{{_W_NS}}}body")
    if body is None:
        return warnings

    _append_if_found(
        warnings,
        body,
        f".//{{{_W_NS}}}txbxContent",
        code="DOCX_TEXTBOX_UNSUPPORTED",
        message="el contenido de los cuadros de texto no se anonimiza",
        tier="risky",
    )
    _append_if_found(
        warnings,
        body,
        f".//{{{_W_NS}}}drawing",
        code="DOCX_SHAPE_UNSUPPORTED",
        message="el contenido de dibujos o formas no se anonimiza",
        tier="risky",
    )
    _append_if_found(
        warnings,
        body,
        f".//{{{_W_NS}}}object",
        code="DOCX_OLE_UNSUPPORTED",
        message="el contenido de objetos OLE no se anonimiza",
        tier="risky",
    )
    _append_if_found(
        warnings,
        body,
        f".//{{{_MC_NS}}}AlternateContent",
        code="DOCX_ALTERNATECONTENT_UNSUPPORTED",
        message="el contenido alterno (AlternateContent) no se anonimiza",
        tier="risky",
    )
    _append_if_found(
        warnings,
        body,
        f".//{{{_W_NS}}}instrText",
        code="DOCX_CROSSREF_MAY_DRIFT",
        message="las referencias cruzadas pueden desajustarse después de la anonimización",
        tier="informational",
    )

    for bookmark in body.findall(f".//{{{_W_NS}}}bookmarkStart"):
        if _looks_like_pii(bookmark.get(f"{{{_W_NS}}}name", "")):
            warnings.append(
                Warning_(
                    code="DOCX_BOOKMARK_PII_IN_NAME",
                    message="el nombre de un marcador puede contener datos personales",
                    tier="unsafe",
                )
            )
            break

    if rels_xml is not None and _rels_have_pii_target(rels_xml):
        warnings.append(
            Warning_(
                code="DOCX_HYPERLINK_PII_IN_URL",
                message="el destino de un hipervínculo puede contener datos personales",
                tier="unsafe",
            )
        )

    return warnings


def scan_xlsx(path: Path) -> list[Warning_]:
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            has_formula, has_hyperlink = _xlsx_has_formula_or_hyperlink(zf, names)
    except zipfile.BadZipFile:
        return []

    warnings: list[Warning_] = []
    if any(name.startswith("xl/charts/") for name in names):
        warnings.append(
            Warning_(
                code="XLSX_CHART_UNSUPPORTED",
                message="el contenido de las gráficas no se anonimiza",
                tier="risky",
            )
        )
    if any(name.startswith("xl/drawings/") for name in names):
        warnings.append(
            Warning_(
                code="XLSX_DRAWING_UNSUPPORTED",
                message="el contenido de dibujos o formas no se anonimiza",
                tier="risky",
            )
        )
    if any(name.startswith("xl/pivotCache/") for name in names):
        warnings.append(
            Warning_(
                code="XLSX_PIVOT_CACHE_UNSUPPORTED",
                message="el contenido de la caché de tablas dinámicas no se anonimiza",
                tier="risky",
            )
        )
    if any(name.startswith("xl/embeddings/") for name in names):
        warnings.append(
            Warning_(
                code="XLSX_EMBEDDED_UNSUPPORTED",
                message="el contenido de objetos incrustados no se anonimiza",
                tier="unsafe",
            )
        )
    if has_formula:
        warnings.append(
            Warning_(
                code="XLSX_FORMULA_UNSUPPORTED",
                message="las celdas con fórmulas se vacían durante la anonimización",
                tier="unsafe",
            )
        )
    if has_hyperlink:
        warnings.append(
            Warning_(
                code="XLSX_HYPERLINK_UNSUPPORTED",
                message="los hipervínculos se eliminan durante la anonimización",
                tier="unsafe",
            )
        )
    return warnings


def scan_pdf(path: Path) -> list[Warning_]:
    import pymupdf

    warnings: list[Warning_] = []
    try:
        doc = pymupdf.open(str(path))
    except pymupdf.FileDataError:
        return warnings

    try:
        if cast(Any, doc).embfile_count() > 0:
            warnings.append(
                Warning_(
                    code="PDF_EMBEDDED_FILE_UNSUPPORTED",
                    message="los archivos incrustados no se anonimizan",
                    tier="unsafe",
                )
            )
        if _pdf_has_non_redact_annotation(doc):
            warnings.append(
                Warning_(
                    code="PDF_ANNOTATION_UNSUPPORTED",
                    message="las anotaciones no se anonimizan",
                    tier="unsafe",
                )
            )
        if _pdf_has_links(doc):
            warnings.append(
                Warning_(
                    code="PDF_LINK_UNSUPPORTED",
                    message="las acciones de enlace no se anonimizan",
                    tier="unsafe",
                )
            )
        if _pdf_has_toc(doc):
            warnings.append(
                Warning_(
                    code="PDF_BOOKMARK_UNSUPPORTED",
                    message="los títulos del índice se eliminan durante la anonimización",
                    tier="unsafe",
                )
            )
        if _pdf_has_signature_marker(doc):
            warnings.append(
                Warning_(
                    code="PDF_SIGNATURE_WILL_INVALIDATE",
                    message="la firma criptográfica quedará invalidada",
                    tier="informational",
                )
            )
        if _pdf_has_unchecked_image_on_text_page(doc):
            warnings.append(
                Warning_(
                    code="PDF_IMAGE_UNCHECKED",
                    message="las imágenes grandes con contenido en páginas PDF con capa de texto no se analizan con OCR; los datos personales que sólo estén dentro de la imagen podrían permanecer visibles",
                    tier="risky",
                )
            )
    finally:
        doc.close()

    return warnings


def scan_html(path: Path) -> list[Warning_]:
    try:
        decoded = decode_plain_text_bytes(path.read_bytes(), path=path)
    except OSError:
        return []
    except UnsupportedFormatError:
        return []

    if not decoded.text.strip():
        return []
    try:
        root = html.fromstring(decoded.text)
    except (etree.ParserError, etree.XMLSyntaxError):
        return []

    warnings: list[Warning_] = []
    script_pii = False
    script_seen = False
    for script in root.iter("script"):
        script_seen = True
        if _looks_like_pii(script.text_content()):
            script_pii = True
            warnings.append(
                Warning_(
                    code="HTML_SCRIPT_PII_SUSPECTED",
                    message="el contenido de los scripts puede contener datos personales y no se anonimiza",
                    tier="unsafe",
                )
            )
            break
    if script_seen and not script_pii:
        warnings.append(
            Warning_(
                code="HTML_SCRIPT_UNCHECKED",
                message="el contenido de los scripts no se anonimiza",
                tier="risky",
            )
        )

    for comment in root.xpath("//comment()"):
        if _looks_like_pii(comment.text or ""):
            warnings.append(
                Warning_(
                    code="HTML_COMMENT_PII_SUSPECTED",
                    message="un comentario HTML puede contener datos personales y no se anonimiza",
                    tier="unsafe",
                )
            )
            break

    for meta in root.iter("meta"):
        if _meta_has_pii(meta):
            warnings.append(
                Warning_(
                    code="HTML_META_PII_SUSPECTED",
                    message="una etiqueta meta HTML puede contener datos personales y no se anonimiza",
                    tier="unsafe",
                )
            )
            break

    if _html_has_hidden_text(root):
        warnings.append(
            Warning_(
                code="HTML_HIDDEN_TEXT",
                message="el texto oculto en HTML se anonimiza, pero puede no verse en la vista previa",
                tier="informational",
            )
        )

    return warnings


def scan_rtf(path: Path) -> list[Warning_]:
    warnings = [
        Warning_(
            code="RTF_CONVERTED_TO_DOCX",
            message="El archivo RTF se convierte a DOCX; el formato original no se conserva.",
            tier="informational",
        )
    ]
    try:
        raw = path.read_bytes()
    except OSError:
        return warnings
    if b"\\object" in raw or b"\\pict" in raw:
        warnings.append(
            Warning_(
                code="RTF_OBJECT_DROPPED",
                message="Los objetos o imágenes incrustados en el RTF se eliminan durante la conversión.",
                tier="risky",
            )
        )
    return warnings



def _pdf_has_unchecked_image_on_text_page(doc: pymupdf.Document) -> bool:
    for page_idx in range(doc.page_count):
        page = doc.load_page(page_idx)
        if not _page_has_extractable_text(page):
            continue
        for xref in _large_image_xrefs(page):
            if _image_has_ink(doc, xref):
                return True
    return False


def _large_image_xrefs(page: pymupdf.Page) -> list[int]:
    page_area = abs(float(page.rect.width) * float(page.rect.height))
    if page_area <= 0:
        return []
    result: list[int] = []
    for image in page.get_images(full=True):
        xref = int(image[0])
        covered = 0.0
        for rect in page.get_image_rects(xref):
            clipped = rect & page.rect
            covered += max(0.0, float(clipped.width) * float(clipped.height))
        if pdf_image_rules.is_large_image(covered / page_area):
            result.append(xref)
    return result


def _image_has_ink(doc: pymupdf.Document, xref: int) -> bool:
    """Indica si la imagen tiene trazos oscuros, sin OCR. Si no se puede decodificar, cuenta como contenido."""
    try:
        pix = pymupdf.Pixmap(doc, xref)
        if pix.colorspace is None or pix.colorspace.n != 3 or pix.alpha:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        pix.shrink(3)
        samples = pix.samples
        stride = pix.n
        total = pix.width * pix.height
        if total <= 0:
            return False
        dark = 0
        for i in range(0, len(samples), stride):
            luminance = 0.299 * samples[i] + 0.587 * samples[i + 1] + 0.114 * samples[i + 2]
            if luminance < pdf_image_rules.INK_LUMA_THRESHOLD:
                dark += 1
        return pdf_image_rules.has_ink(dark / total)
    except Exception:
        return True



def _page_has_extractable_text(page: pymupdf.Page) -> bool:
    with contextlib.suppress(Exception):
        return bool(str(page.get_text()).strip())
    return False


def _append_if_found(
    warnings: list[Warning_],
    root: etree._Element,
    path: str,
    *,
    code: str,
    message: str,
    tier: _Tier,
) -> None:
    if root.find(path) is not None:
        warnings.append(Warning_(code=code, message=message, tier=tier))


def _looks_like_pii(value: str) -> bool:
    return bool(value) and ("@" in value or (len(value) >= 4 and any(ch.isdigit() for ch in value)))


def _meta_has_pii(meta: etree._Element) -> bool:
    key = (meta.get("name") or meta.get("property") or "").strip().casefold()
    if key not in {"author", "description"} and not key.startswith("og:"):
        return False
    return _looks_like_pii(meta.get("content", ""))


def _html_has_hidden_text(root: etree._Element) -> bool:
    for element in root.iter():
        if not isinstance(getattr(element, "tag", None), str):
            continue
        hidden = element.get("hidden") is not None
        style = element.get("style", "")
        display_none = "display:none" in style.replace(" ", "").casefold()
        if (hidden or display_none) and "".join(element.itertext()).strip():
            return True
    return False


def _is_custom_xml_payload_part(name: str) -> bool:
    return (
        name.startswith("customXml/")
        and name.endswith(".xml")
        and "/_rels/" not in name
        and not Path(name).name.startswith("itemProps")
    )


def _is_default_empty_bibliography_custom_xml(data: bytes) -> bool:
    try:
        root = etree.fromstring(data)
    except etree.XMLSyntaxError:
        return False

    tag = etree.QName(root)
    return (
        tag.namespace == "http://schemas.openxmlformats.org/officeDocument/2006/bibliography"
        and tag.localname == "Sources"
        and len(root) == 0
        and not (root.text or "").strip()
    )


def _xlsx_has_formula_or_hyperlink(
    zf: zipfile.ZipFile,
    names: set[str],
) -> tuple[bool, bool]:
    has_formula = False
    has_hyperlink = False
    for name in names:
        if not (name.startswith("xl/worksheets/") and name.endswith(".xml")):
            continue
        try:
            with zf.open(name) as handle:
                for _event, element in etree.iterparse(handle, events=("start",), recover=True):
                    localname = etree.QName(element).localname
                    if localname == "f":
                        has_formula = True
                    elif localname == "hyperlink":
                        has_hyperlink = True
                    element.clear()
                    if has_formula and has_hyperlink:
                        return has_formula, has_hyperlink
        except (KeyError, OSError, etree.XMLSyntaxError):
            continue
    return has_formula, has_hyperlink


def _rels_have_pii_target(data: bytes) -> bool:
    try:
        rels = etree.fromstring(data)
    except etree.XMLSyntaxError:
        return False
    for rel in rels.findall(f"{{{_RELS_NS}}}Relationship"):
        rel_type = rel.get("Type", "")
        if rel_type != "hyperlink" and not rel_type.endswith("/hyperlink"):
            continue
        target = rel.get("Target", "")
        if _looks_like_pii(target):
            return True
    return False



def _pdf_has_non_redact_annotation(doc: pymupdf.Document) -> bool:
    for page_idx in range(doc.page_count):
        page = doc.load_page(page_idx)
        for annot in page.annots() or []:
            if getattr(annot, "type", (None, ""))[1] != "Redact":
                return True
    return False



def _pdf_has_links(doc: pymupdf.Document) -> bool:
    for page_idx in range(doc.page_count):
        page = doc.load_page(page_idx)
        if page.get_links():
            return True
    return False


def _pdf_has_toc(doc: pymupdf.Document) -> bool:
    return any(len(item) >= 2 and str(item[1]).strip() for item in doc.get_toc(simple=True))


def _pdf_has_signature_marker(doc: pymupdf.Document) -> bool:
    try:
        return doc.get_sigflags() > 0
    except RuntimeError:
        return False
