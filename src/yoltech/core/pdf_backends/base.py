# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Shared PDF backend protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from yoltech.core.models import Warning_


class PdfBackend(Protocol):
    """Interfaz utilizada por la rama PDF de canalización."""

    name: str

    # Si el escritor de este backend puede recortar una redacción en una ejecución PARCIAL sin
    # anchos de avance por carácter. PyMuPDF interpola proporcionalmente y puede; el
    # pikepdf write necesita `Run.char_widths` y vuelve a ejecutar TODA la ejecución sin
    # ellos, que las ejecuciones creadas por OCR nunca llevan. Una máscara manual sobre parte de una carrera es
    # solo se ofrece donde el backend activo puede respetarlo.
    clips_partial_runs_without_char_widths: bool

    def create_parser(self) -> Any: ...

    def create_writer(self) -> Any: ...

    def scan_coverage(self, path: Path) -> list[Warning_]: ...
