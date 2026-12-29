# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Búsqueda literal tolerante para datos personalizados de YOLTECH."""

from .matcher import CustomMatch, find_custom_matches, find_custom_entities

__all__ = ["CustomMatch", "find_custom_matches", "find_custom_entities"]
