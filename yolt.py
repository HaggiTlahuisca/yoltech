# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Lanzador local de yolt: permite ejecutar `python yolt.py` sin instalar el paquete.

Requiere que las dependencias estén instaladas en el entorno activo
(ver requisitos.txt).
"""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from yoltech.cli.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
