# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Limpieza estructural de objetos, enlaces, flujos y metadatos residuales en PDF."""

from __future__ import annotations

import re
import zlib

import pymupdf

from yoltech.core.models import PdfReduceConfig

_PRINT_PREF_KEYS = (
    "PrintScaling",
    "Duplex",
    "PickTrayByPDFSize",
    "PrintPageRange",
    "NumCopies",
    "PrintArea",
    "PrintClip",
)
_FORM_ACTION_TYPES = frozenset({"/SubmitForm", "/ImportData", "/ResetForm"})
_DO_OPERATOR_RE = re.compile(rb"/([^\s/<>\[\]()]+)\s+Do\b")
_DICT_KEY_RE = re.compile(r"/([^\s/<>\[\]()]+)\s+(\d+)\s+0\s+R")
_MAX_ACTION_CHAIN_DEPTH = 64
_MIN_FLATE_STREAM_BYTES = 64


def clean_document_structure(doc: pymupdf.Document, config: PdfReduceConfig) -> int:
    """Aplica limpieza estructural conservadora sobre el PDF en memoria.

    Devuelve el conteo aproximado de entradas/objetos limpiados (sin registrar PII).
    """
    cleaned = 0
    catalog_xref = doc.pdf_catalog()

    # 1. Miniaturas de página (/Thumb).
    if config.discard_thumbnails:
        for page_index in range(doc.page_count):
            page = doc.load_page(page_index)
            key_type, _ = doc.xref_get_key(page.xref, "Thumb")
            if key_type != "null":
                doc.xref_set_key(page.xref, "Thumb", "null")
                cleaned += 1

    # 2. Imágenes alternativas (/Alternates).
    if config.discard_alternate_images:
        cleaned += _discard_alternate_images(doc)

    # 3. Etiquetas de estructura (/StructTreeRoot, /MarkInfo, /StructParents).
    if config.discard_tags and catalog_xref > 0:
        for key in ("StructTreeRoot", "MarkInfo"):
            key_type, _ = doc.xref_get_key(catalog_xref, key)
            if key_type != "null":
                doc.xref_set_key(catalog_xref, key, "null")
                cleaned += 1
        for page_index in range(doc.page_count):
            page = doc.load_page(page_index)
            key_type, _ = doc.xref_get_key(page.xref, "StructParents")
            if key_type != "null":
                doc.xref_set_key(page.xref, "StructParents", "null")
                cleaned += 1

    # 4. Índices de búsqueda incrustados en /Catalog -> /PieceInfo.
    if config.discard_search_index and catalog_xref > 0:
        cleaned += _discard_search_index(doc, catalog_xref)

    # 5. Ajustes de impresión en /Catalog -> /ViewerPreferences.
    if config.discard_print_settings and catalog_xref > 0:
        cleaned += _discard_print_settings(doc, catalog_xref)

    # 6. Acciones de formulario (/SubmitForm, /ImportData, /ResetForm).
    if config.discard_form_actions:
        cleaned += _discard_form_actions(doc)

    # 7. Enlaces inválidos y destinos no referenciados.
    if config.remove_invalid_links:
        cleaned += _remove_invalid_links(doc)

    if config.remove_unreferenced_dests and catalog_xref > 0:
        cleaned += _prune_unreferenced_dests(doc, catalog_xref)

    # 8. Metadatos y XMP residuales (opcional).
    if config.discard_metadata:
        try:
            doc.set_metadata({})
            doc.del_xml_metadata()
            cleaned += 1
        except Exception:
            pass

    # 9. XObjects listados en /Resources de página pero nunca invocados con operador Do.
    cleaned += _prune_unused_page_xobjects(doc)

    # 10. Conversión LZW -> Flate y compresión Flate de flujos sin codificar.
    if config.lzw_to_flate or config.flate_unencoded:
        cleaned += _recompress_streams(doc, config)

    return cleaned


def _discard_alternate_images(doc: pymupdf.Document) -> int:
    cleaned = 0
    for xref in range(1, doc.xref_length()):
        if not doc.xref_is_image(xref):
            continue
        key_type, _ = doc.xref_get_key(xref, "Alternates")
        if key_type != "null":
            doc.xref_set_key(xref, "Alternates", "null")
            cleaned += 1
    return cleaned


def _discard_search_index(doc: pymupdf.Document, catalog_xref: int) -> int:
    cleaned = 0
    key_type, val = doc.xref_get_key(catalog_xref, "PieceInfo")
    if key_type == "null":
        return 0
    target_xref = catalog_xref
    prefix = "PieceInfo/"
    if key_type == "xref":
        try:
            target_xref = int(val.split()[0])
            prefix = ""
        except (ValueError, IndexError):
            return 0
    try:
        keys = doc.xref_get_keys(target_xref) if not prefix else []
        if prefix:
            piece_str = val
            keys = re.findall(r"/([^\s/<>\[\]()]+)", piece_str)
    except Exception:
        return 0
    for key in keys:
        if "index" in key.lower():
            try:
                doc.xref_set_key(target_xref, f"{prefix}{key}", "null")
                cleaned += 1
            except Exception:
                pass
    return cleaned


def _discard_print_settings(doc: pymupdf.Document, catalog_xref: int) -> int:
    cleaned = 0
    key_type, val = doc.xref_get_key(catalog_xref, "ViewerPreferences")
    if key_type == "null":
        return 0
    target_xref = catalog_xref
    prefix = "ViewerPreferences/"
    if key_type == "xref":
        try:
            target_xref = int(val.split()[0])
            prefix = ""
        except (ValueError, IndexError):
            return 0
    for pref_key in _PRINT_PREF_KEYS:
        try:
            ktype, _ = doc.xref_get_key(target_xref, f"{prefix}{pref_key}")
            if ktype != "null":
                doc.xref_set_key(target_xref, f"{prefix}{pref_key}", "null")
                cleaned += 1
        except Exception:
            pass
    return cleaned


def _discard_form_actions(doc: pymupdf.Document) -> int:
    """Elimina acciones de formulario peligrosas/innecesarias preservando /Next."""
    cleaned = 0
    for xref in range(1, doc.xref_length()):
        try:
            a_type, a_val = doc.xref_get_key(xref, "A")
        except Exception:
            continue
        if a_type == "null":
            continue
        if _action_is_form_action(doc, a_type, a_val, depth=0):
            next_val = _extract_next_action(doc, a_type, a_val)
            try:
                doc.xref_set_key(xref, "A", next_val if next_val else "null")
                cleaned += 1
            except Exception:
                pass
    return cleaned


def _action_is_form_action(doc: pymupdf.Document, a_type: str, a_val: str, depth: int) -> bool:
    if depth >= _MAX_ACTION_CHAIN_DEPTH:
        return False
    if a_type == "xref":
        try:
            action_xref = int(a_val.split()[0])
            s_type, s_val = doc.xref_get_key(action_xref, "S")
            return s_type == "name" and s_val in _FORM_ACTION_TYPES
        except Exception:
            return False
    return any(tok in a_val for tok in _FORM_ACTION_TYPES)


def _extract_next_action(doc: pymupdf.Document, a_type: str, a_val: str) -> str | None:
    if a_type != "xref":
        return None
    try:
        action_xref = int(a_val.split()[0])
        n_type, n_val = doc.xref_get_key(action_xref, "Next")
        if n_type != "null" and not _action_is_form_action(doc, n_type, n_val, depth=1):
            return n_val
    except Exception:
        return None
    return None


def _remove_invalid_links(doc: pymupdf.Document) -> int:
    cleaned = 0
    page_count = doc.page_count
    for page_index in range(page_count):
        page = doc.load_page(page_index)
        try:
            links = page.get_links()
        except Exception:
            continue
        for link in links:
            kind = link.get("kind")
            if kind == pymupdf.LINK_GOTO:
                target_page = link.get("page")
                if isinstance(target_page, int) and (target_page < 0 or target_page >= page_count):
                    try:
                        page.delete_link(link)
                        cleaned += 1
                    except Exception:
                        pass
    return cleaned


def _prune_unreferenced_dests(doc: pymupdf.Document, catalog_xref: int) -> int:
    """Elimina /Dests del catálogo si no existen enlaces ni marcadores en el documento."""
    try:
        if doc.get_toc(simple=True):
            return 0
    except Exception:
        return 0

    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        try:
            if page.get_links():
                return 0
        except Exception:
            return 0

    cleaned = 0
    key_type, _ = doc.xref_get_key(catalog_xref, "Dests")
    if key_type != "null":
        doc.xref_set_key(catalog_xref, "Dests", "null")
        cleaned += 1
    names_type, _ = doc.xref_get_key(catalog_xref, "Names/Dests")
    if names_type != "null":
        doc.xref_set_key(catalog_xref, "Names/Dests", "null")
        cleaned += 1
    return cleaned


def _prune_unused_page_xobjects(doc: pymupdf.Document) -> int:
    """Elimina entradas de /Resources/XObject nunca invocadas en una página no compartida."""
    # Detectar diccionarios /Resources compartidos por más de una página para no mutarlos.
    res_xref_counts: dict[int, int] = {}
    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        rtype, rval = doc.xref_get_key(page.xref, "Resources")
        if rtype == "xref":
            try:
                rxref = int(rval.split()[0])
                res_xref_counts[rxref] = res_xref_counts.get(rxref, 0) + 1
            except (ValueError, IndexError):
                pass

    cleaned = 0
    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        rtype, rval = doc.xref_get_key(page.xref, "Resources")
        if rtype == "xref":
            try:
                rxref = int(rval.split()[0])
                if res_xref_counts.get(rxref, 0) > 1:
                    continue
            except (ValueError, IndexError):
                continue

        xtype, xval = doc.xref_get_key(page.xref, "Resources/XObject")
        if xtype == "null":
            continue

        xobj_dict_str = xval
        xobj_target_xref = page.xref
        xobj_prefix = "Resources/XObject/"
        if xtype == "xref":
            try:
                xobj_xref = int(xval.split()[0])
                xobj_dict_str = doc.xref_object(xobj_xref, compressed=False)
                xobj_target_xref = xobj_xref
                xobj_prefix = ""
            except Exception:
                continue

        declared = _DICT_KEY_RE.findall(xobj_dict_str)
        if not declared:
            continue

        # Recolectar nombres invocados con operador Do en los streams de la página.
        invoked: set[str] = set()
        for content_xref in page.get_contents():
            try:
                raw_content = doc.xref_stream(content_xref)
            except Exception:
                raw_content = None
            if not raw_content:
                continue
            for match in _DO_OPERATOR_RE.finditer(raw_content):
                try:
                    invoked.add(match.group(1).decode("ascii"))
                except UnicodeDecodeError:
                    pass

        # Si hay Form XObjects invocados, no podamos recursivamente sus dependencias.
        for name, _ in declared:
            if name not in invoked:
                try:
                    doc.xref_set_key(xobj_target_xref, f"{xobj_prefix}{name}", "null")
                    cleaned += 1
                except Exception:
                    pass

    return cleaned


def _recompress_streams(doc: pymupdf.Document, config: PdfReduceConfig) -> int:
    """Convierte flujos LZW a Flate y comprime con Flate flujos sin filtro > 64 bytes."""
    cleaned = 0
    for xref in range(1, doc.xref_length()):
        if not doc.xref_is_stream(xref):
            continue
        if doc.xref_is_image(xref):
            continue
        try:
            obj_def = doc.xref_object(xref, compressed=False)
        except Exception:
            continue
        if not obj_def:
            continue
        if not config.discard_metadata and "/Type /Metadata" in obj_def:
            continue

        has_filter = "/Filter" in obj_def
        is_lzw = "/LZWDecode" in obj_def

        if is_lzw and config.lzw_to_flate:
            try:
                old_raw = doc.xref_stream_raw(xref)
                decoded = doc.xref_stream(xref)
            except Exception:
                continue
            if not decoded:
                continue
            flated = zlib.compress(decoded, level=9)
            if old_raw and len(flated) < len(old_raw):
                doc.update_stream(xref, flated, compress=False)
                doc.xref_set_key(xref, "Filter", "/FlateDecode")
                doc.xref_set_key(xref, "DecodeParms", "null")
                cleaned += 1
        elif (not has_filter) and config.flate_unencoded:
            try:
                raw = doc.xref_stream_raw(xref)
            except Exception:
                continue
            if not raw or len(raw) <= _MIN_FLATE_STREAM_BYTES:
                continue
            flated = zlib.compress(raw, level=9)
            if len(flated) < len(raw):
                doc.update_stream(xref, flated, compress=False)
                doc.xref_set_key(xref, "Filter", "/FlateDecode")
                cleaned += 1

    return cleaned
