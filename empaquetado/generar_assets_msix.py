# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
"""Genera los iconos de la Store (y un .ico multitamaño) desde material-visual/.

Uso: python empaquetado/generar_assets_msix.py <carpeta_salida>
Los iconos llevan margen de respeto del 20 % sobre #1A1A1A.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BG = (26, 26, 26, 255)
ICONS = {
    "StoreLogo.png": (50, 50),
    "Square44x44Logo.png": (44, 44),
    "Square150x150Logo.png": (150, 150),
    "Wide310x150Logo.png": (310, 150),
}


def _compose(src: Image.Image, size: tuple[int, int]) -> Image.Image:
    canvas = Image.new("RGBA", size, BG)
    inner = int(min(size) * 0.6)
    icon = src.copy()
    icon.thumbnail((inner, inner), Image.LANCZOS)
    canvas.paste(icon, ((size[0] - icon.width) // 2, (size[1] - icon.height) // 2), icon)
    return canvas


def main(argv: list[str]) -> int:
    out = Path(argv[1]) if len(argv) > 1 else ROOT / "dist" / "msix_assets"
    out.mkdir(parents=True, exist_ok=True)
    src = Image.open(ROOT / "material-visual" / "favicon-192x192.png").convert("RGBA")
    for name, size in ICONS.items():
        _compose(src, size).save(out / name)
    big = Image.open(ROOT / "material-visual" / "logo.png").convert("RGBA")
    big.save(out / "yoltech-multi.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
