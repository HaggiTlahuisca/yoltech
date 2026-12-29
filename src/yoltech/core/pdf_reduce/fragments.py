# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Unión conservadora de imágenes fragmentadas en tiras horizontales contiguas."""

from __future__ import annotations

import re
import zlib
from collections import Counter
from dataclasses import dataclass

import pymupdf
from PIL import Image

from yoltech.core.pdf_reduce.images import MAX_PIXELS

_MIN_STRIP_COUNT = 4
_X_TOLERANCE_PT = 0.75
_Y_TOLERANCE_PT = 1.0

# Patrón conservador para bloques aislados: q a b c d e f cm /Nombre Do Q
_STRIP_CMD_RE = re.compile(
    rb"q\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+"
    rb"([+-]?(?:\d+\.?\d*|\.\d+))\s+cm\s+"
    rb"/([^\s/<>\[\]()]+)\s+Do\s+Q"
)


@dataclass
class _StripCall:
    start: int
    end: int
    name: str
    xref: int
    a: float
    d: float
    e: float
    f: float
    width: int
    height: int
    mode: str


def merge_image_fragments(doc: pymupdf.Document) -> int:
    """Detecta y une secuencias contiguas de >= 4 tiras de imagen por página.

    Es estrictamente conservador: solo une tiras consecutivas en el stream de contenido
    sin operadores gráficos intermedios (protegiendo siempre los cuadros negros vectoriales
    de testado), sin rotación, sin SMask y con ``xref`` de uso único en el documento.
    """
    xref_usage = _count_image_xref_uses(doc)
    merged_groups = 0

    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        merged_groups += _merge_page_fragments(doc, page, xref_usage)

    return merged_groups


def _count_image_xref_uses(doc: pymupdf.Document) -> Counter[int]:
    counts: Counter[int] = Counter()
    for page_index in range(doc.page_count):
        page = doc.load_page(page_index)
        for info in page.get_image_info(xrefs=True):
            xref = int(info.get("xref") or 0)
            if xref > 0:
                counts[xref] += 1
    return counts


def _merge_page_fragments(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    xref_usage: Counter[int],
) -> int:
    content_xrefs = page.get_contents()
    if len(content_xrefs) != 1:
        # Si hay múltiples streams de contenido (p. ej. overlay de redacción separado),
        # solo inspeccionamos el primer stream si no es ambiguo; si hay más de uno, omitimos.
        return 0

    content_xref = content_xrefs[0]
    try:
        stream = doc.xref_stream(content_xref)
    except Exception:
        return 0
    if not stream:
        return 0

    name_to_meta = _page_image_name_map(doc, page, xref_usage)
    if len(name_to_meta) < _MIN_STRIP_COUNT:
        return 0

    calls: list[_StripCall] = []
    for match in _STRIP_CMD_RE.finditer(stream):
        try:
            a = float(match.group(1))
            b = float(match.group(2))
            c = float(match.group(3))
            d = float(match.group(4))
            e = float(match.group(5))
            f = float(match.group(6))
            name = match.group(7).decode("ascii")
        except (UnicodeDecodeError, ValueError):
            continue

        # Solo transformaciones ortogonales positivas sin rotación ni sesgo.
        if abs(b) > 1e-4 or abs(c) > 1e-4 or a <= 0 or d <= 0:
            continue

        meta = name_to_meta.get(name)
        if meta is None:
            continue

        xref, width, height, mode = meta
        calls.append(
            _StripCall(
                start=match.start(),
                end=match.end(),
                name=name,
                xref=xref,
                a=a,
                d=d,
                e=e,
                f=f,
                width=width,
                height=height,
                mode=mode,
            )
        )

    if len(calls) < _MIN_STRIP_COUNT:
        return 0

    # Agrupar llamadas estrictamente contiguas en el stream (solo espacios en blanco entre ellas)
    # y geométricamente contiguas borde con borde en sentido vertical.
    groups: list[list[_StripCall]] = []
    current: list[_StripCall] = [calls[0]]
    for nxt in calls[1:]:
        prev = current[-1]
        between = stream[prev.end : nxt.start]
        if between.strip() == b"" and _are_adjacent_strips(prev, nxt):
            current.append(nxt)
        else:
            if len(current) >= _MIN_STRIP_COUNT:
                groups.append(current)
            current = [nxt]
    if len(current) >= _MIN_STRIP_COUNT:
        groups.append(current)

    if not groups:
        return 0

    # Ensamblar de atrás hacia adelante para conservar índices del stream.
    merged_count = 0
    new_stream = bytearray(stream)
    new_xobjects: dict[str, int] = {}

    for group_idx, group in enumerate(reversed(groups)):
        total_w = group[0].width
        total_h = sum(item.height for item in group)
        if total_w <= 0 or total_h <= 0 or (total_w * total_h) > MAX_PIXELS:
            continue

        # Ordenar de arriba hacia abajo en coordenadas PDF (mayor f + d está más arriba).
        ordered = sorted(group, key=lambda item: -(item.f + item.d))
        assembled = _assemble_strips(doc, ordered, total_w, total_h, group[0].mode)
        if assembled is None:
            continue

        flate_bytes = zlib.compress(assembled.tobytes(), level=9)
        cs_pdf = "/DeviceGray" if group[0].mode == "L" else "/DeviceRGB"
        merged_xref = doc.get_new_xref()
        obj_def = (
            f"<< /Type /XObject /Subtype /Image /Width {total_w} /Height {total_h} "
            f"/BitsPerComponent 8 /ColorSpace {cs_pdf} /Filter /FlateDecode "
            f"/Length {len(flate_bytes)} >>"
        )
        doc.update_object(merged_xref, obj_def)
        doc.update_stream(merged_xref, flate_bytes, compress=False)

        res_name = f"YoltMrg{page.number}_{group_idx}"
        while res_name in name_to_meta or res_name in new_xobjects:
            res_name += "x"
        new_xobjects[res_name] = merged_xref

        x0 = min(item.e for item in group)
        y0 = min(item.f for item in group)
        w_pt = group[0].a
        h_pt = max(item.f + item.d for item in group) - y0

        replacement = (
            f"q {w_pt:.4f} 0 0 {h_pt:.4f} {x0:.4f} {y0:.4f} cm /{res_name} Do Q"
        ).encode("ascii")

        span_start = group[0].start
        span_end = group[-1].end
        new_stream[span_start:span_end] = replacement
        merged_count += 1

    if merged_count > 0:
        for res_name, merged_xref in new_xobjects.items():
            doc.xref_set_key(page.xref, f"Resources/XObject/{res_name}", f"{merged_xref} 0 R")
        doc.update_stream(content_xref, bytes(new_stream), compress=True)

    return merged_count


def _page_image_name_map(
    doc: pymupdf.Document,
    page: pymupdf.Page,
    xref_usage: Counter[int],
) -> dict[str, tuple[int, int, int, str]]:
    """Mapea nombre de recurso XObject -> ``(xref, width, height, pil_mode)`` para tiras elegibles."""
    result: dict[str, tuple[int, int, int, str]] = {}
    for item in page.get_images(full=True):
        xref = int(item[0])
        smask = int(item[1]) if len(item) > 1 and item[1] else 0
        width = int(item[2]) if len(item) > 2 else 0
        height = int(item[3]) if len(item) > 3 else 0
        bpc = int(item[4]) if len(item) > 4 else 0
        colorspace = str(item[5]) if len(item) > 5 and item[5] else ""
        name = str(item[7]) if len(item) > 7 and item[7] else ""

        if not name or xref <= 0 or smask != 0 or bpc != 8:
            continue
        if xref_usage.get(xref, 0) != 1:
            continue
        if width <= 0 or height <= 0:
            continue
        if colorspace == "DeviceRGB":
            mode = "RGB"
        elif colorspace == "DeviceGray":
            mode = "L"
        else:
            continue

        try:
            obj_def = doc.xref_object(xref, compressed=False)
        except Exception:
            continue
        if "/ImageMask true" in obj_def or "/Mask " in obj_def or "/Decode " in obj_def:
            continue

        result[name] = (xref, width, height, mode)
    return result


def _are_adjacent_strips(prev: _StripCall, nxt: _StripCall) -> bool:
    if prev.mode != nxt.mode or prev.width != nxt.width:
        return False
    if abs(prev.e - nxt.e) > _X_TOLERANCE_PT or abs(prev.a - nxt.a) > _X_TOLERANCE_PT:
        return False
    # Contiguas verticalmente en cualquiera de las dos direcciones (arriba->abajo o abajo->arriba).
    touch_down = abs(prev.f - (nxt.f + nxt.d)) <= _Y_TOLERANCE_PT
    touch_up = abs((prev.f + prev.d) - nxt.f) <= _Y_TOLERANCE_PT
    return touch_down or touch_up


def _assemble_strips(
    doc: pymupdf.Document,
    ordered_top_to_bottom: list[_StripCall],
    total_w: int,
    total_h: int,
    mode: str,
) -> Image.Image | None:
    canvas = Image.new(mode, (total_w, total_h))
    y_cursor = 0
    expected_channels = 1 if mode == "L" else 3
    for strip in ordered_top_to_bottom:
        try:
            pix = pymupdf.Pixmap(doc, strip.xref)
        except Exception:
            return None
        if pix.alpha or pix.n != expected_channels or pix.width != strip.width or pix.height != strip.height:
            return None
        try:
            tile = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
        except Exception:
            return None
        canvas.paste(tile, (0, y_cursor))
        y_cursor += strip.height
    return canvas
