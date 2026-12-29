# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Coverage scanner for the experimental PDF Oxide + pikepdf backend."""

from __future__ import annotations

import importlib
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from yoltech.core.models import Warning_
from yoltech.core.pdf_backends.oxide_pdf_images import image_coverages, page_has_large_ink_image

_Tier = Literal["informational", "risky", "unsafe"]


def scan_pdf_oxide_pikepdf(path: Path) -> list[Warning_]:
    """Return best-effort coverage warnings without importing PyMuPDF."""

    warnings: list[Warning_] = []
    try:
        PdfDocument = importlib.import_module("pdf_oxide").PdfDocument
    except ImportError:
        return warnings

    try:
        doc = PdfDocument(str(path))
    except Exception:
        return warnings

    try:
        page_count = int(doc.page_count)
        if _pdf_has_annotations(doc, page_count):
            _append_once(
                warnings,
                code="PDF_ANNOTATION_UNSUPPORTED",
                message="las anotaciones no se anonimizan",
                tier="unsafe",
            )
        if _pdf_has_unchecked_images(doc, page_count):
            _append_once(
                warnings,
                code="PDF_IMAGE_UNCHECKED",
                message="las imágenes grandes con contenido en páginas PDF con capa de texto no se analizan con OCR; los datos personales que sólo estén dentro de la imagen podrían permanecer visibles",
                tier="risky",
            )
        if _pdf_has_outline(doc):
            _append_once(
                warnings,
                code="PDF_BOOKMARK_UNSUPPORTED",
                message="los títulos del índice se eliminan durante la anonimización",
                tier="unsafe",
            )
        if _pdf_has_forms_or_xfa(doc):
            _append_once(
                warnings,
                code="PDF_FORM_UNSUPPORTED",
                message="los campos de formulario no se anonimizan con el backend PDF Oxide",
                tier="unsafe",
            )
        if _pdf_has_layers(doc):
            _append_once(
                warnings,
                code="PDF_LAYER_UNSUPPORTED",
                message="las capas de contenido opcional no se anonimizan",
                tier="unsafe",
            )
        if _pdf_has_signature(doc):
            _append_once(
                warnings,
                code="PDF_SIGNATURE_WILL_INVALIDATE",
                message="la firma criptográfica quedará invalidada",
                tier="informational",
            )
    finally:
        close = getattr(doc, "close", None)
        if callable(close):
            close()

    _append_pikepdf_warnings(path, warnings)
    return warnings


def _pdf_has_annotations(doc: Any, page_count: int) -> bool:
    get_annotations = getattr(doc, "get_annotations", None)
    if not callable(get_annotations):
        return False
    for page_idx in range(page_count):
        with suppress(Exception):
            if _has_items(get_annotations(page_idx)):
                return True
    return False


def _pdf_has_unchecked_images(doc: Any, page_count: int) -> bool:
    """Misma regla que PyMuPDF: imagen grande con contenido oscuro en una página con texto."""

    for page_idx in range(page_count):
        try:
            if not bool(doc.has_text_layer(page_idx)):
                continue
            coverages = image_coverages(doc, page_idx)
            if page_has_large_ink_image(doc, page_idx, coverages):
                return True
        except Exception:
            continue
    return False


def _pdf_has_outline(doc: Any) -> bool:
    get_outline = getattr(doc, "get_outline", None)
    if not callable(get_outline):
        return False
    with suppress(Exception):
        return bool(get_outline())
    return False


def _pdf_has_forms_or_xfa(doc: Any) -> bool:
    get_form_fields = getattr(doc, "get_form_fields", None)
    has_xfa = getattr(doc, "has_xfa", None)
    with suppress(Exception):
        if callable(get_form_fields) and _has_items(get_form_fields()):
            return True
    with suppress(Exception):
        if callable(has_xfa) and bool(has_xfa()):
            return True
    return False


def _pdf_has_layers(doc: Any) -> bool:
    get_layers = getattr(doc, "get_layers", None)
    if not callable(get_layers):
        return False
    with suppress(Exception):
        return bool(get_layers())
    return False


def _pdf_has_signature(doc: Any) -> bool:
    signature_count = getattr(doc, "signature_count", None)
    if not callable(signature_count):
        return False
    with suppress(Exception):
        count = signature_count()
        if isinstance(count, int | float | str):
            return int(count) > 0
        return bool(count)
    return False


def _append_pikepdf_warnings(path: Path, warnings: list[Warning_]) -> None:
    try:
        pikepdf = importlib.import_module("pikepdf")
    except ImportError:
        return

    try:
        with pikepdf.open(path) as pdf:
            if _pikepdf_has_embedded_files(pdf):
                _append_once(
                    warnings,
                    code="PDF_EMBEDDED_FILE_UNSUPPORTED",
                    message="los archivos incrustados no se anonimizan",
                    tier="unsafe",
                )
            if _pikepdf_has_link_annotations(pdf):
                _append_once(
                    warnings,
                    code="PDF_LINK_UNSUPPORTED",
                    message="las acciones de enlace no se anonimizan",
                    tier="unsafe",
                )
    except Exception:
        return


def _pikepdf_has_embedded_files(pdf: Any) -> bool:
    names = getattr(getattr(pdf, "Root", None), "Names", None)
    if names is None:
        return False
    with suppress(Exception):
        return "/EmbeddedFiles" in names
    with suppress(Exception):
        return bool(names.get("/EmbeddedFiles"))
    return False


def _pikepdf_has_link_annotations(pdf: Any) -> bool:
    for page in pdf.pages:
        annotations = page.get("/Annots")
        if annotations is None:
            continue
        for annotation in annotations:
            with suppress(Exception):
                if str(annotation.get("/Subtype")) == "/Link":
                    return True
    return False


def _append_once(
    warnings: list[Warning_],
    *,
    code: str,
    message: str,
    tier: _Tier,
) -> None:
    if any(warning.code == code for warning in warnings):
        return
    warnings.append(Warning_(code=code, message=message, tier=tier))


def _has_items(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, Iterable):
        return any(True for _item in value)
    return bool(value)
