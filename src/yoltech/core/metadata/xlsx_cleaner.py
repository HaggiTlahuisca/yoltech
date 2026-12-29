# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Xlsx metadata cleaner — see tech-spec §8."""

from __future__ import annotations

from pathlib import Path

from yoltech.core.metadata._ooxml import clean_ooxml_metadata


class XlsxMetadataCleaner:
    """Elimina los metadatos de identificación del paquete OOXML de un archivo xlsx."""

    def clean(self, path: Path) -> None:
        clean_ooxml_metadata(path)
