# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Medición de resolución efectiva (PPI) de imágenes embebidas en un PDF."""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf


@dataclass
class ImageMeasurement:
    """Resumen de dimensiones y resolución efectiva mínima de un XObject de imagen."""

    xref: int
    width: int = 0
    height: int = 0
    bpc: int = 0
    colorspace: str = ""
    smask: int = 0
    effective_ppi: float | None = None
    occurrences: int = 0
    unmeasured_uses: bool = False


def measure_document_images(
    doc: pymupdf.Document,
) -> tuple[dict[int, ImageMeasurement], dict[int, int]]:
    """Recorre todas las páginas y calcula el menor PPI efectivo de cada imagen.

    Si una misma imagen (``xref``) se dibuja varias veces a distintas escalas, se conserva
    el **menor** PPI efectivo entre todas sus apariciones, evitando degradar el uso más
    grande donde requiere mayor detalle.

    Devuelve ``(mediciones_por_xref, conteo_referencias_smask)``.
    """
    measurements: dict[int, ImageMeasurement] = {}
    smask_owners: dict[int, set[int]] = {}

    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)

        # 1. Recolectar metadatos y relaciones de SMask desde la tabla de imágenes de la página.
        for item in page.get_images(full=True):
            xref = int(item[0])
            if xref <= 0:
                continue
            smask = int(item[1]) if len(item) > 1 and item[1] else 0
            width = int(item[2]) if len(item) > 2 else 0
            height = int(item[3]) if len(item) > 3 else 0
            bpc = int(item[4]) if len(item) > 4 else 0
            colorspace = str(item[5]) if len(item) > 5 and item[5] else ""

            entry = measurements.get(xref)
            if entry is None:
                entry = ImageMeasurement(
                    xref=xref,
                    width=width,
                    height=height,
                    bpc=bpc,
                    colorspace=colorspace,
                    smask=smask,
                )
                measurements[xref] = entry
            else:
                if width > 0 and entry.width == 0:
                    entry.width = width
                if height > 0 and entry.height == 0:
                    entry.height = height
                if bpc > 0 and entry.bpc == 0:
                    entry.bpc = bpc
                if colorspace and not entry.colorspace:
                    entry.colorspace = colorspace
                if smask > 0 and entry.smask == 0:
                    entry.smask = smask

            if smask > 0:
                smask_owners.setdefault(smask, set()).add(xref)

        # 2. Medir el tamaño físico real (en puntos PDF) de cada aparición dibujada.
        seen_on_page: set[int] = set()
        for info in page.get_image_info(xrefs=True):
            xref = int(info.get("xref") or 0)
            if xref <= 0:
                continue
            seen_on_page.add(xref)
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
            bpc = int(info.get("bpc") or 0)
            colorspace = str(info.get("cs-name") or "")

            entry = measurements.get(xref)
            if entry is None:
                entry = ImageMeasurement(
                    xref=xref,
                    width=width,
                    height=height,
                    bpc=bpc,
                    colorspace=colorspace,
                )
                measurements[xref] = entry
            else:
                if width > 0 and entry.width == 0:
                    entry.width = width
                if height > 0 and entry.height == 0:
                    entry.height = height
                if bpc > 0 and entry.bpc == 0:
                    entry.bpc = bpc
                if colorspace and not entry.colorspace:
                    entry.colorspace = colorspace

            entry.occurrences += 1

            bbox = info.get("bbox")
            if bbox is not None and len(bbox) == 4 and entry.width > 0 and entry.height > 0:
                w_pt = abs(float(bbox[2]) - float(bbox[0]))
                h_pt = abs(float(bbox[3]) - float(bbox[1]))
                if w_pt > 0.01 and h_pt > 0.01:
                    ppi_x = entry.width / (w_pt / 72.0)
                    ppi_y = entry.height / (h_pt / 72.0)
                    use_ppi = min(ppi_x, ppi_y)
                    if entry.effective_ppi is None or use_ppi < entry.effective_ppi:
                        entry.effective_ppi = use_ppi
                else:
                    entry.unmeasured_uses = True
            else:
                entry.unmeasured_uses = True

        # Imágenes declaradas en la página pero no reportadas con bbox (p. ej. Form XObjects complejos).
        for item in page.get_images(full=True):
            xref = int(item[0])
            if xref > 0 and xref not in seen_on_page and xref in measurements:
                measurements[xref].unmeasured_uses = True

    smask_ref_counts = {smask_xref: len(owners) for smask_xref, owners in smask_owners.items()}
    return measurements, smask_ref_counts
