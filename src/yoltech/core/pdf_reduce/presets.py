# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Perfiles predefinidos y utilidades de configuración para reducción de PDF."""

from __future__ import annotations

from typing import Literal

from yoltech.core.models import (
    PdfImageReduceSettings,
    PdfMonoReduceSettings,
    PdfReduceConfig,
)

PdfReduceProfile = Literal["screen", "print"]


def preset_screen(*, enabled: bool = True) -> PdfReduceConfig:
    """Perfil 'Pantalla y correo': máxima reducción segura para envío digital."""
    image_cfg = PdfImageReduceSettings(
        downsample=True,
        target_ppi=150.0,
        above_ppi=225.0,
        compression="jpeg",
        jpeg_quality=60,
    )
    mono_cfg = PdfMonoReduceSettings(
        downsample=True,
        target_ppi=300.0,
        above_ppi=450.0,
        compression="ccitt_g4",
    )
    return PdfReduceConfig(
        enabled=enabled,
        profile="screen",
        merge_fragments=True,
        color=image_cfg.model_copy(),
        gray=image_cfg.model_copy(),
        mono=mono_cfg,
        discard_thumbnails=True,
        discard_alternate_images=True,
        discard_tags=False,
        discard_search_index=False,
        discard_print_settings=False,
        discard_form_actions=False,
        discard_metadata=False,
        flate_unencoded=True,
        lzw_to_flate=True,
        remove_invalid_links=True,
        remove_unreferenced_dests=True,
        object_streams=True,
        only_keep_if_smaller=True,
    )


def preset_print(*, enabled: bool = True) -> PdfReduceConfig:
    """Perfil 'Impresión y archivo': conserva gráficos sin pérdida y texto escaneado."""
    image_cfg = PdfImageReduceSettings(
        downsample=True,
        target_ppi=300.0,
        above_ppi=450.0,
        compression="jpeg_only",
        jpeg_quality=85,
    )
    mono_cfg = PdfMonoReduceSettings(
        downsample=False,
        target_ppi=300.0,
        above_ppi=450.0,
        compression="retain",
    )
    return PdfReduceConfig(
        enabled=enabled,
        profile="print",
        merge_fragments=False,
        color=image_cfg.model_copy(),
        gray=image_cfg.model_copy(),
        mono=mono_cfg,
        discard_thumbnails=True,
        discard_alternate_images=False,
        discard_tags=False,
        discard_search_index=False,
        discard_print_settings=False,
        discard_form_actions=False,
        discard_metadata=False,
        flate_unencoded=True,
        lzw_to_flate=True,
        remove_invalid_links=True,
        remove_unreferenced_dests=True,
        object_streams=True,
        only_keep_if_smaller=True,
    )


def config_for_profile(
    profile: PdfReduceProfile | str,
    *,
    enabled: bool = True,
) -> PdfReduceConfig:
    """Devuelve una configuración completa a partir del nombre del perfil."""
    if profile == "print":
        return preset_print(enabled=enabled)
    return preset_screen(enabled=enabled)


def config_from_cli(
    profile: PdfReduceProfile | None = None,
    *,
    ppi: float | None = None,
    quality: int | None = None,
    enabled: bool = True,
) -> PdfReduceConfig:
    """Construye ``PdfReduceConfig`` desde las banderas de la CLI.

    Reglas equivalentes a la interfaz de consola:
    - ``ppi`` en rango [9, 1600]; el umbral automático es ``1.5 * ppi`` (topado en 2400).
    - Las imágenes monocromas conservan al menos ``max(300, ppi)`` ppi para preservar
      la legibilidad del texto jurídico escaneado.
    - ``quality`` en rango [1, 100] controla la calidad JPEG para color y grises.
    """
    base = config_for_profile(profile or "screen", enabled=enabled)
    customized = False

    if ppi is not None:
        if not (9.0 <= ppi <= 1600.0):
            raise ValueError("El valor de --reduce-ppi debe estar entre 9 y 1600.")
        above = min(2400.0, round(ppi * 1.5, 2))
        mono_target = max(300.0, float(ppi))
        mono_above = min(2400.0, round(mono_target * 1.5, 2))
        base.color = base.color.model_copy(
            update={"downsample": True, "target_ppi": float(ppi), "above_ppi": above}
        )
        base.gray = base.gray.model_copy(
            update={"downsample": True, "target_ppi": float(ppi), "above_ppi": above}
        )
        base.mono = base.mono.model_copy(
            update={"downsample": True, "target_ppi": mono_target, "above_ppi": mono_above}
        )
        customized = True

    if quality is not None:
        if not (1 <= quality <= 100):
            raise ValueError("El valor de --reduce-quality debe estar entre 1 y 100.")
        color_comp = base.color.compression if base.color.compression == "jpeg_only" else "jpeg"
        gray_comp = base.gray.compression if base.gray.compression == "jpeg_only" else "jpeg"
        base.color = base.color.model_copy(
            update={"compression": color_comp, "jpeg_quality": int(quality)}
        )
        base.gray = base.gray.model_copy(
            update={"compression": gray_comp, "jpeg_quality": int(quality)}
        )
        customized = True

    if customized:
        base.profile = "custom"

    return base


def format_bytes_es(num_bytes: int) -> str:
    """Formatea un tamaño en bytes de forma legible para interfaz y consola (es-MX)."""
    size = max(0, int(num_bytes))
    if size < 1024:
        return f"{size} B"
    kb = size / 1024.0
    if kb < 1024.0:
        return f"{kb:.1f} KB" if kb < 100.0 else f"{kb:.0f} KB"
    mb = kb / 1024.0
    if mb < 1024.0:
        return f"{mb:.1f} MB"
    gb = mb / 1024.0
    return f"{gb:.2f} GB"
