# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Materializar ManualOverride en instancias de Entidad para la canalización (§4, §20)."""
from __future__ import annotations

from typing import TypeVar

from yoltech.core.manual_mask.overrides import ManualOverride
from yoltech.core.models import Entity, TextSpan

AnchorT = TypeVar("AnchorT")


def materialize(overrides: list[ManualOverride]) -> list[Entity]:
    """Turn user assertions into first-class pipeline entities."""

    out: list[Entity] = []
    for override in overrides:
        block_id = _block_id_for(override)
        if override.format == "docx":
            anchor = _require_anchor(override.docx_anchor, "docx_anchor")
            out.append(
                Entity(
                    type=override.token_type,
                    text=override.selected_text,
                    span=TextSpan(
                        block_id=block_id,
                        start=anchor.char_offset_start,
                        end=anchor.char_offset_end,
                    ),
                    detector="manual_override",
                    confidence=1.0,
                )
            )
        elif override.format == "xlsx":
            anchor = _require_anchor(override.xlsx_anchor, "xlsx_anchor")
            out.append(
                Entity(
                    type=override.token_type,
                    text=override.selected_text,
                    span=TextSpan(
                        block_id=block_id,
                        start=anchor.char_offset_start,
                        end=anchor.char_offset_end,
                    ),
                    detector="manual_override",
                    confidence=1.0,
                )
            )
        elif override.format == "pdf":
            anchor = _require_anchor(override.pdf_anchor, "pdf_anchor")
            has_offsets = (
                anchor.char_offset_start is not None and anchor.char_offset_end is not None
            )
            start = anchor.char_offset_start if anchor.char_offset_start is not None else 0
            end = (
                anchor.char_offset_end
                if anchor.char_offset_end is not None
                else len(override.selected_text)
            )
            out.append(
                Entity(
                    type=override.token_type,
                    text=override.selected_text,
                    span=TextSpan(
                        block_id=block_id,
                        start=start,
                        end=end,
                        # El bbox del ancla es la UNIÓN de cada ejecución de la selección.
                        # toques, y una ejecución de PDF es habitualmente una línea completa con estilo: una
                        # selección de tres caracteres medida en un
                        # cuadro de ejecución de ochenta y cinco caracteres, que abarca todo el ancho del texto.
                        # Ambos escritores hacen un cortocircuito en un `span.bbox` explícito y omiten
                        # el recorte que ya aplican a las entidades detectoras
                        # (`_clip_run_to_entity` / `_bbox_for_entity_overlap`), so a
                        # La máscara manual fue lo único que se borró durante la carrera.
                        #
                        # Con las compensaciones de caracteres conocidas, deje el bbox desactivado y deje que
                        # clip de maquinaria compartida por ejecución: el mismo tratamiento que cualquier detectado
                        # entidad, incluyendo un rectángulo por línea para una selección que
                        # abarca dos. El bbox se conserva sólo cuando la persona que llama no proporcionó ningún
                        # compensaciones en absoluto.
                        bbox=None if has_offsets else anchor.bbox,
                        page=anchor.page,
                    ),
                    detector="manual_override",
                    confidence=1.0,
                )
            )
        elif override.format in {"txt", "md", "csv", "html", "rtf"}:
            anchor = _require_anchor(override.text_anchor, "text_anchor")
            out.append(
                Entity(
                    type=override.token_type,
                    text=override.selected_text,
                    span=TextSpan(
                        block_id=block_id,
                        start=anchor.char_offset_start,
                        end=anchor.char_offset_end,
                    ),
                    detector="manual_override",
                    confidence=1.0,
                )
            )
    return out


def _block_id_for(override: ManualOverride) -> str:
    if override.format == "docx":
        anchor = _require_anchor(override.docx_anchor, "docx_anchor")
        return anchor.block_id or f"body/p_{anchor.paragraph_id}"
    if override.format == "xlsx":
        anchor = _require_anchor(override.xlsx_anchor, "xlsx_anchor")
        return f"xlsx/{anchor.sheet}/{anchor.row}/{anchor.col}"
    if override.format == "pdf":
        anchor = _require_anchor(override.pdf_anchor, "pdf_anchor")
        return anchor.block_id or f"pdf/page_{anchor.page}/manual"
    if override.format in {"txt", "md", "csv", "html", "rtf"}:
        anchor = _require_anchor(override.text_anchor, "text_anchor")
        return anchor.block_id
    raise ValueError(f"formato no compatible {override.format!r}")


def _require_anchor(anchor: AnchorT | None, field_name: str) -> AnchorT:
    if anchor is None:
        raise ValueError(f"{field_name} is required for manual override")
    return anchor
