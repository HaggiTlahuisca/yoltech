# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Punto de entrada del ejecutable (PyInstaller). Sin lógica propia de negocio."""

from __future__ import annotations

import multiprocessing
import os
import sys


def _is_store_build() -> bool:
    """Detecta la ejecución desde un paquete MSIX (la Store actualiza la aplicación)."""
    exe = os.path.normcase(sys.executable)
    return "\\windowsapps\\" in exe


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if _is_store_build():
        os.environ.setdefault("YOLTECH_NO_UPDATE_CHECK", "1")

    from yoltech.cli.__main__ import main

    raise SystemExit(main())
