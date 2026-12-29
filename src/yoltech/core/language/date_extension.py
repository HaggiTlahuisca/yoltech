# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Protocolo de extensión de fechas por idioma.

Cada paquete de idioma puede exponer un ``date_extension`` con patrones de
fecha propios. :class:`yoltech.core.detection.regex_detectors.date_detector.DateDetector`
los recoge del registro de paquetes, los agrega a su alternancia y llama a
``suppress`` en cada coincidencia.
"""

from __future__ import annotations

from typing import Protocol


class DateLanguageExtension(Protocol):
    """Patrones y reglas de fecha específicos de un idioma."""

    extra_date_patterns: tuple[str, ...]
    hint_scoped_date_patterns: tuple[str, ...]
    parse_languages: tuple[str, ...]
    range_connectors: tuple[str, ...]
    range_blocking_prefixes: tuple[str, ...]

    def suppress(self, raw: str, text: str, start: int, end: int) -> bool:
        """Devuelve ``True`` si la coincidencia no es una fecha (p. ej. una calle)."""
        ...
