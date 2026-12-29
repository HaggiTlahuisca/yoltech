# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Idiomas de línea base: siempre activos.

Yoltech solo procesa español de México, así que la línea base contiene
únicamente ``es``. Este módulo es la fuente única de esa lista; no importa
registros de paquetes, para evitar ciclos de importación.
"""

from __future__ import annotations

BASELINE_LANGUAGES: frozenset[str] = frozenset({"es"})
