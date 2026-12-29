# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Metadata cleaner protocol — see tech-spec §8."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable


@runtime_checkable
class MetadataCleaner(Protocol):
    """Elimina los metadatos de identificación de un documento escrito, en su lugar."""

    def clean(self, path: Path) -> None: ...
