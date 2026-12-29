# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Remuestreo y recompresión segura por imagen con regla 'solo si es menor'."""

from __future__ import annotations

import io
import math
import re
import zlib
from dataclasses import dataclass

import pymupdf
from PIL import Image

from yoltech.core.models import (
    PdfImageReduceSettings,
    PdfMonoReduceSettings,
    PdfReduceConfig,
)
from yoltech.core.pdf_reduce.measurements import ImageMeasurement

# Presupuestos de seguridad contra bombas de descompresión en memoria.
MAX_PIXELS = 80_000_000
MAX_DOC_PIXELS = 400_000_000
MIN_RECOMPRESS_DIM = 64

_UNSAFE_COLORSPACE_RE = re.compile(
    r"/(?:DeviceCMYK|Separation|DeviceN|Lab|Pattern|Indexed)\b"
)
_ARRAY_MASK_RE = re.compile(r"/Mask\s*\[")


@dataclass
class ImageOptimizationStats:
    """Contadores numéricos (sin PII) de la pasada de optimización de imágenes."""

    inspected: int = 0
    resampled: int = 0
    recompressed: int = 0
    skipped_budget: int = 0


def optimize_document_images(
    doc: pymupdf.Document,
    measurements: dict[int, ImageMeasurement],
    smask_ref_counts: dict[int, int],
    config: PdfReduceConfig,
) -> ImageOptimizationStats:
    """Remuestrea y recomprime imágenes elegibles, reemplazando cada una solo si pesa menos."""
    stats = ImageOptimizationStats()
    doc_pixels_used = 0
    smask_xrefs = set(smask_ref_counts.keys())

    for xref, meas in measurements.items():
        # Las máscaras suaves se procesan junto a su imagen padre, nunca como imagen independiente.
        if xref in smask_xrefs:
            continue
        if meas.width <= 0 or meas.height <= 0:
            continue

        stats.inspected += 1
        pixels = meas.width * meas.height
        if pixels > MAX_PIXELS or (doc_pixels_used + pixels) > MAX_DOC_PIXELS:
            stats.skipped_budget += 1
            continue

        try:
            obj_def = doc.xref_object(xref, compressed=False)
            old_raw = doc.xref_stream_raw(xref)
        except Exception:
            continue

        if not obj_def or not old_raw:
            continue

        if not _is_safe_image_object(obj_def):
            continue

        old_bytes = len(old_raw)
        is_image_mask = "/ImageMask true" in obj_def
        is_jpeg = "/DCTDecode" in obj_def
        is_jpx = "/JPXDecode" in obj_def

        # Omitir imágenes diminutas si no requieren remuestreo.
        effective_ppi = meas.effective_ppi
        needs_any_downsample = _might_need_downsample(meas, effective_ppi, config)
        if not needs_any_downsample and meas.width < MIN_RECOMPRESS_DIM and meas.height < MIN_RECOMPRESS_DIM:
            continue

        # Evitar tocar JPEG2000 salvo que se necesite remuestrear.
        if is_jpx and not needs_any_downsample:
            continue

        # Ruta 1: imágenes de 1 bit o máscaras de imagen.
        if meas.bpc == 1 or is_image_mask:
            if is_image_mask:
                # Las ImageMask puras pueden depender de estado de color de relleno; solo se
                # optimizan si no son ImageMask para evitar invertir trazos vectoriales.
                continue
            doc_pixels_used += pixels
            changed, did_resample = _optimize_mono_image(
                doc=doc,
                xref=xref,
                meas=meas,
                old_bytes=old_bytes,
                mono_cfg=config.mono,
            )
            if changed:
                if did_resample:
                    stats.resampled += 1
                else:
                    stats.recompressed += 1
            continue

        # Solo 8 bits por componente para rutas de color / escala de grises.
        if meas.bpc not in (0, 8):
            continue

        # Decodificar imagen con PyMuPDF Pixmap (respeta filtros PDF nativos).
        try:
            pix = pymupdf.Pixmap(doc, xref)
        except Exception:
            continue

        if pix.width <= 0 or pix.height <= 0:
            continue
        if (pix.width * pix.height) > MAX_PIXELS:
            stats.skipped_budget += 1
            continue

        # Solo 1 componente (gris) o 3 componentes (RGB) sin alfa incrustado en el mismo pixmap.
        if pix.alpha or pix.n not in (1, 3):
            continue

        doc_pixels_used += pix.width * pix.height
        mode = "L" if pix.n == 1 else "RGB"
        try:
            img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
        except Exception:
            continue

        # Detección de páginas escaneadas 8-bit que son puramente blanco y negro (0 y 255).
        if (
            meas.smask == 0
            and config.mono.compression != "retain"
            and _is_pure_bw(img)
        ):
            changed, did_resample = _optimize_mono_from_pil(
                doc=doc,
                xref=xref,
                img_l=img.convert("L") if img.mode != "L" else img,
                effective_ppi=effective_ppi,
                old_bytes=old_bytes,
                mono_cfg=config.mono,
                allow_downsample=not meas.unmeasured_uses,
            )
            if changed:
                if did_resample:
                    stats.resampled += 1
                else:
                    stats.recompressed += 1
            continue

        img_cfg = config.gray if mode == "L" else config.color
        changed, did_resample = _optimize_color_or_gray(
            doc=doc,
            xref=xref,
            img=img,
            mode=mode,
            effective_ppi=effective_ppi,
            old_bytes=old_bytes,
            is_jpeg=is_jpeg,
            smask_xref=meas.smask,
            smask_shared=smask_ref_counts.get(meas.smask, 0) > 1 if meas.smask > 0 else False,
            img_cfg=img_cfg,
            allow_downsample=not meas.unmeasured_uses,
        )
        if changed:
            if did_resample:
                stats.resampled += 1
            else:
                stats.recompressed += 1

    return stats


def _is_safe_image_object(obj_def: str) -> bool:
    """Descarta objetos de imagen con diccionarios o espacios de color no seguros."""
    if "/Subtype /Image" not in obj_def:
        return False
    if _UNSAFE_COLORSPACE_RE.search(obj_def):
        return False
    if _ARRAY_MASK_RE.search(obj_def):
        return False
    if "/Decode " in obj_def or "/Decode[" in obj_def:
        return False
    return True


def _might_need_downsample(
    meas: ImageMeasurement,
    effective_ppi: float | None,
    config: PdfReduceConfig,
) -> bool:
    if effective_ppi is None or meas.unmeasured_uses:
        return False
    if meas.bpc == 1:
        return config.mono.downsample and effective_ppi > config.mono.above_ppi
    if "Gray" in meas.colorspace:
        return config.gray.downsample and effective_ppi > config.gray.above_ppi
    return config.color.downsample and effective_ppi > config.color.above_ppi


def _is_pure_bw(img: Image.Image) -> bool:
    """Devuelve True si la imagen solo contiene píxeles puros negro (0) y blanco (255)."""
    if img.mode == "L":
        hist = img.histogram()
        if len(hist) != 256:
            return False
        return sum(hist[1:255]) == 0
    if img.mode == "RGB":
        hist = img.histogram()
        if len(hist) != 768:
            return False
        if sum(hist[1:255]) != 0 or sum(hist[257:511]) != 0 or sum(hist[513:767]) != 0:
            return False
        r, g, b = img.split()
        rb = r.tobytes()
        return rb == g.tobytes() and rb == b.tobytes()
    return False


def _is_dense_dither(img_l: Image.Image) -> bool:
    """Detecta tramados densos (medios tonos) para evitar degradarlos al remuestrear B/N."""
    w, h = img_l.size
    if w < 16 or h < 16:
        return False
    sample_rows = min(h, 64)
    step_y = max(1, h // sample_rows)
    data = img_l.tobytes()
    transitions = 0
    pairs = 0
    for y in range(0, h, step_y):
        row_start = y * w
        prev = data[row_start] >= 128
        for x in range(1, w):
            cur = data[row_start + x] >= 128
            if cur != prev:
                transitions += 1
            prev = cur
            pairs += 1
    if pairs == 0:
        return False
    return (transitions / pairs) > 0.35


def _downsample_mono_checked(img_l: Image.Image, nw: int, nh: int) -> Image.Image | None:
    """Reduce una imagen B/N protegiendo trazos oscuros y omitiendo medios tonos densos."""
    if _is_dense_dither(img_l):
        return None
    resized = img_l.resize((nw, nh), Image.Resampling.BOX)
    # Umbral 200 conserva trazos delgados oscuros (texto y sellos jurídicos) al bajar de PPI.
    return resized.point(lambda p: 255 if p >= 200 else 0, mode="1")


def _encode_ccitt_g4(img_1bit: Image.Image) -> tuple[bytes, bool] | None:
    """Codifica una imagen 1-bit como stream crudo CCITT Group 4.

    Devuelve ``(bytes_stream, black_is_1)`` o ``None`` si no se pudo extraer un único strip.
    """
    buf = io.BytesIO()
    try:
        img_1bit.save(buf, format="TIFF", compression="group4")
    except Exception:
        return None
    buf.seek(0)
    try:
        with Image.open(buf) as tif:
            tags = tif.tag_v2
            offsets = tags.get(273)  # StripOffsets
            counts = tags.get(279)  # StripByteCounts
            photometric = tags.get(262, 0)  # 0=WhiteIsZero, 1=BlackIsZero
            if offsets is None or counts is None:
                return None
            if isinstance(offsets, tuple):
                if len(offsets) != 1:
                    return None
                offset = int(offsets[0])
            else:
                offset = int(offsets)
            if isinstance(counts, tuple):
                if len(counts) != 1:
                    return None
                count = int(counts[0])
            else:
                count = int(counts)
            raw_tiff = buf.getvalue()
            if offset < 0 or count <= 0 or offset + count > len(raw_tiff):
                return None
            stream = raw_tiff[offset : offset + count]
            black_is_1 = int(photometric) == 1
            return stream, black_is_1
    except Exception:
        return None


def _encode_mono_best(
    img_1bit: Image.Image,
    compression: str,
) -> tuple[bytes, str, str | None] | None:
    """Devuelve ``(stream_bytes, filter_pdf, decode_parms_pdf)`` para 1-bit."""
    w, h = img_1bit.size
    candidates: list[tuple[bytes, str, str | None]] = []

    if compression in ("ccitt_g4", "flate"):
        flate_bytes = zlib.compress(img_1bit.tobytes(), level=9)
        candidates.append((flate_bytes, "/FlateDecode", None))

    if compression == "ccitt_g4":
        g4 = _encode_ccitt_g4(img_1bit)
        if g4 is not None:
            g4_bytes, black_is_1 = g4
            b_flag = "true" if black_is_1 else "false"
            parms = f"<< /K -1 /Columns {w} /Rows {h} /BlackIs1 {b_flag} >>"
            candidates.append((g4_bytes, "/CCITTFaxDecode", parms))

    if not candidates:
        return None
    return min(candidates, key=lambda item: len(item[0]))


def _optimize_mono_image(
    *,
    doc: pymupdf.Document,
    xref: int,
    meas: ImageMeasurement,
    old_bytes: int,
    mono_cfg: PdfMonoReduceSettings,
) -> tuple[bool, bool]:
    if not mono_cfg.downsample and mono_cfg.compression == "retain":
        return False, False
    try:
        pix = pymupdf.Pixmap(doc, xref)
    except Exception:
        return False, False
    if pix.alpha or pix.n != 1:
        return False, False
    try:
        img_l = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    except Exception:
        return False, False
    return _optimize_mono_from_pil(
        doc=doc,
        xref=xref,
        img_l=img_l,
        effective_ppi=meas.effective_ppi,
        old_bytes=old_bytes,
        mono_cfg=mono_cfg,
        allow_downsample=not meas.unmeasured_uses,
    )


def _optimize_mono_from_pil(
    *,
    doc: pymupdf.Document,
    xref: int,
    img_l: Image.Image,
    effective_ppi: float | None,
    old_bytes: int,
    mono_cfg: PdfMonoReduceSettings,
    allow_downsample: bool,
) -> tuple[bool, bool]:
    w, h = img_l.size
    did_resample = False

    if (
        allow_downsample
        and mono_cfg.downsample
        and effective_ppi is not None
        and effective_ppi > mono_cfg.above_ppi
    ):
        scale = min(1.0, mono_cfg.target_ppi / effective_ppi)
        nw = max(1, int(math.floor(w * scale + 0.5)))
        nh = max(1, int(math.floor(h * scale + 0.5)))
        if nw < w or nh < h:
            downsampled = _downsample_mono_checked(img_l, nw, nh)
            if downsampled is not None:
                img_1bit = downsampled
                did_resample = True
            else:
                img_1bit = img_l.point(lambda p: 255 if p >= 128 else 0, mode="1")
        else:
            img_1bit = img_l.point(lambda p: 255 if p >= 128 else 0, mode="1")
    else:
        if mono_cfg.compression == "retain":
            return False, False
        img_1bit = img_l.point(lambda p: 255 if p >= 128 else 0, mode="1")

    compression = mono_cfg.compression if mono_cfg.compression != "retain" else "ccitt_g4"
    encoded = _encode_mono_best(img_1bit, compression)
    if encoded is None:
        return False, False

    new_bytes, filter_pdf, decode_parms = encoded
    if len(new_bytes) >= old_bytes:
        return False, False

    nw, nh = img_1bit.size
    _write_image_xref(
        doc=doc,
        xref=xref,
        raw_bytes=new_bytes,
        width=nw,
        height=nh,
        bpc=1,
        colorspace_pdf="/DeviceGray",
        filter_pdf=filter_pdf,
        decode_parms_pdf=decode_parms,
    )
    return True, did_resample


def _optimize_color_or_gray(
    *,
    doc: pymupdf.Document,
    xref: int,
    img: Image.Image,
    mode: str,
    effective_ppi: float | None,
    old_bytes: int,
    is_jpeg: bool,
    smask_xref: int,
    smask_shared: bool,
    img_cfg: PdfImageReduceSettings,
    allow_downsample: bool,
) -> tuple[bool, bool]:
    w, h = img.size
    did_resample = False

    if img_cfg.compression == "jpeg_only" and (not is_jpeg or smask_xref > 0):
        # En perfil 'Impresión', imágenes sin pérdida o con SMask se conservan sin convertir a JPEG;
        # solo se remuestrean en Flate si superan claramente el umbral de PPI.
        target_compression = "flate"
    else:
        target_compression = img_cfg.compression

    nw, nh = w, h
    if (
        allow_downsample
        and img_cfg.downsample
        and effective_ppi is not None
        and effective_ppi > img_cfg.above_ppi
    ):
        scale = min(1.0, img_cfg.target_ppi / effective_ppi)
        cand_w = max(1, int(math.floor(w * scale + 0.5)))
        cand_h = max(1, int(math.floor(h * scale + 0.5)))
        if cand_w < w or cand_h < h:
            nw, nh = cand_w, cand_h
            img = img.resize((nw, nh), Image.Resampling.BICUBIC)
            did_resample = True

    if not did_resample and target_compression == "retain":
        return False, False
    if not did_resample and img_cfg.compression == "jpeg_only" and (not is_jpeg or smask_xref > 0):
        return False, False

    # Preparar SMask remuestreado si la imagen cambió de dimensiones.
    new_smask_flate: bytes | None = None
    old_smask_bytes = 0
    if smask_xref > 0 and did_resample:
        prepared = _resample_smask(doc, smask_xref, nw, nh)
        if prepared is None:
            # No se pudo remuestrear la máscara de forma segura: abortar esta imagen.
            return False, False
        new_smask_flate, old_smask_bytes = prepared

    # Codificar imagen candidata.
    if target_compression in ("jpeg", "jpeg_only"):
        buf = io.BytesIO()
        try:
            img.save(buf, format="JPEG", quality=img_cfg.jpeg_quality, optimize=True)
        except Exception:
            return False, False
        new_bytes = buf.getvalue()
        filter_pdf = "/DCTDecode"
    elif target_compression == "flate":
        new_bytes = zlib.compress(img.tobytes(), level=9)
        filter_pdf = "/FlateDecode"
    else:
        # retain tras remuestreo: conservar el formato original (JPEG o Flate).
        if is_jpeg:
            buf = io.BytesIO()
            try:
                img.save(buf, format="JPEG", quality=img_cfg.jpeg_quality, optimize=True)
            except Exception:
                return False, False
            new_bytes = buf.getvalue()
            filter_pdf = "/DCTDecode"
        else:
            new_bytes = zlib.compress(img.tobytes(), level=9)
            filter_pdf = "/FlateDecode"

    # Regla estricta por imagen: solo reemplazar si el peso total es estrictamente menor.
    new_total = len(new_bytes) + (len(new_smask_flate) if new_smask_flate is not None else 0)
    old_total = old_bytes + (old_smask_bytes if (new_smask_flate is not None and not smask_shared) else 0)
    if new_total >= old_total:
        return False, False

    updated_smask_xref: int | None = None
    if new_smask_flate is not None:
        if smask_shared:
            updated_smask_xref = _create_smask_xref(doc, new_smask_flate, nw, nh)
        else:
            _write_image_xref(
                doc=doc,
                xref=smask_xref,
                raw_bytes=new_smask_flate,
                width=nw,
                height=nh,
                bpc=8,
                colorspace_pdf="/DeviceGray",
                filter_pdf="/FlateDecode",
                decode_parms_pdf=None,
            )

    colorspace_pdf = "/DeviceGray" if mode == "L" else "/DeviceRGB"
    _write_image_xref(
        doc=doc,
        xref=xref,
        raw_bytes=new_bytes,
        width=nw,
        height=nh,
        bpc=8,
        colorspace_pdf=colorspace_pdf,
        filter_pdf=filter_pdf,
        decode_parms_pdf=None,
        smask_xref=updated_smask_xref,
    )
    return True, did_resample


def _resample_smask(
    doc: pymupdf.Document,
    smask_xref: int,
    nw: int,
    nh: int,
) -> tuple[bytes, int] | None:
    """Remuestrea un SMask de 8 bits a ``(nw, nh)`` en Flate sin pérdida."""
    try:
        old_raw = doc.xref_stream_raw(smask_xref)
        pix = pymupdf.Pixmap(doc, smask_xref)
    except Exception:
        return None
    if pix.alpha or pix.n != 1:
        return None
    try:
        mask_img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        resized = mask_img.resize((nw, nh), Image.Resampling.BICUBIC)
        flate_bytes = zlib.compress(resized.tobytes(), level=9)
        return flate_bytes, len(old_raw or b"")
    except Exception:
        return None


def _create_smask_xref(
    doc: pymupdf.Document,
    flate_bytes: bytes,
    width: int,
    height: int,
) -> int:
    new_xref = doc.get_new_xref()
    obj = (
        f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} "
        f"/BitsPerComponent 8 /ColorSpace /DeviceGray /Filter /FlateDecode "
        f"/Length {len(flate_bytes)} >>"
    )
    doc.update_object(new_xref, obj)
    doc.update_stream(new_xref, flate_bytes, compress=False)
    return new_xref


def _write_image_xref(
    *,
    doc: pymupdf.Document,
    xref: int,
    raw_bytes: bytes,
    width: int,
    height: int,
    bpc: int,
    colorspace_pdf: str,
    filter_pdf: str,
    decode_parms_pdf: str | None,
    smask_xref: int | None = None,
) -> None:
    doc.update_stream(xref, raw_bytes, compress=False)
    doc.xref_set_key(xref, "Width", str(width))
    doc.xref_set_key(xref, "Height", str(height))
    doc.xref_set_key(xref, "BitsPerComponent", str(bpc))
    doc.xref_set_key(xref, "ColorSpace", colorspace_pdf)
    doc.xref_set_key(xref, "Filter", filter_pdf)
    if decode_parms_pdf is not None:
        doc.xref_set_key(xref, "DecodeParms", decode_parms_pdf)
    else:
        doc.xref_set_key(xref, "DecodeParms", "null")
    if smask_xref is not None:
        doc.xref_set_key(xref, "SMask", f"{smask_xref} 0 R")
