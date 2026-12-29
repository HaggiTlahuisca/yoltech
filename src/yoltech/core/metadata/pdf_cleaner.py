# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Pdf metadata cleaner — see tech-spec §8."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pymupdf

from yoltech.core.errors import WriteError


class PdfMetadataCleaner:
    """Elimina la identificación de metadatos de PDF y valores de AcroForm."""

    def clean(self, path: Path) -> None:
        temp_path = path.with_name(f"{path.name}.metadata-cleaned.tmp")
        try:
            doc = pymupdf.open(str(path))
        except pymupdf.FileDataError as exc:
            raise WriteError(f"no se pudo abrir {path}: {exc}") from exc

        try:
            clean_pdf_document(doc)
            doc.save(str(temp_path), garbage=4, clean=True)
        except (OSError, RuntimeError) as exc:
            raise WriteError(f"no se pudieron limpiar los metadatos del PDF {path}: {exc}") from exc
        finally:
            doc.close()

        temp_path.replace(path)



_PDF_ANNOT_REDACT = 12  # pymupdf.PDF_ANNOT_REDACT: se mantiene literal para que el
# La búsqueda constante no depende del atributo pymupdf en tiempo de ejecución.
# exportado con ese nombre exacto en todas las versiones.


def _strip_redact_overlay_text(page: pymupdf.Page) -> None:
    """Reemplace cada anotación de Redactar en la ``página`` con una copia superpuesta vacía.

    Los archivos PDF importados pueden contener anotaciones de redacción con una carga útil de *texto superpuesto*
    (``page.add_redact_annot(rect, text="Alice Lawyer")``). cuando
    Se ejecuta ``apply_redactions()``, ese texto superpuesto se dibuja en la página.
    y debido a que ``scan_pdf`` ignora intencionalmente las anotaciones de Redact, el
    la superposición aterrizaría en la salida yoltd sin siquiera ser escaneada por NER.
    Eliminar cada Redact y volver a agregarlo con ``text=""`` conserva la
    rectángulo (por lo que el contenido subyacente aún se redacta) pero elimina el
    superposición controlada por el atacante.
    """

    redact_rects: list[pymupdf.Rect] = []
    for annot in list(page.annots() or []):
        annot_type = getattr(annot, "type", (None,))
        if annot_type and annot_type[0] == _PDF_ANNOT_REDACT:
            redact_rects.append(pymupdf.Rect(annot.rect))
            page.delete_annot(annot)
    for rect in redact_rects:
        page.add_redact_annot(rect, text="")


def clean_pdf_document(doc: pymupdf.Document) -> None:
    """Elimine los metadatos de identificación de PDF y elimine los widgets de formularios completos."""

    doc.set_metadata({})
    doc.del_xml_metadata()
    for page_idx in range(doc.page_count):
        page = doc.load_page(page_idx)
        # Aplique las anotaciones de Redact pendientes antes de eliminarlas todas.
        # anotaciones. ``scan_pdf`` ignora las anotaciones de Redact y
        # ``PdfWriter`` solo llama a ``apply_redactions()`` en páginas
        # donde TI agregó redacciones, por lo que llegó un Redact rect
        # en el PDF de origen no aplicado se eliminará mediante el bucle
        # a continuación y el contenido cubierto originalmente aparecería en
        # la salida. Antes de aplicar, eliminamos cualquier texto superpuesto de
        # those Redact annotations so attacker-controlled replacement
        # El texto (``add_redact_annot(rect, text="...")``) no se puede
        # incorporado en la página: ``scan_pdf`` nunca lo vería.
        _strip_redact_overlay_text(page)
        page.apply_redactions()
        widgets = list(cast(Any, page.widgets()) or [])
        for widget in widgets:
            if getattr(widget, "field_value", None):
                page.delete_widget(widget)
        for annot in list(page.annots() or []):
            page.delete_annot(annot)
        for link in list(page.get_links()):
            page.delete_link(link)
    doc.set_toc([])
