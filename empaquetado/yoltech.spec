# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
# -*- mode: python ; coding: utf-8 -*-
"""Especificación de PyInstaller (modo onedir, con consola).

Uso (desde la raíz de `herramienta/`, solo en CI o por la persona responsable):
    pyinstaller empaquetado/yoltech.spec --noconfirm
Variante ligera (sin modelo GLiNER): definir YOLTECH_LIGHT=1.
"""
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src" / "yoltech"
LIGHT = os.environ.get("YOLTECH_LIGHT") == "1"

datas, binaries, hiddenimports = [], [], []

# Recursos propios (se conserva la ruta relativa dentro del paquete `yoltech`)
for sub in ("webapp/templates", "webapp/static", "webapp/locales"):
    datas.append((str(SRC / sub), f"yoltech/{sub}"))
pack = SRC / "core" / "language" / "packs" / "spanish"
datas.append((str(pack / "*.json"), "yoltech/core/language/packs/spanish"))
if not LIGHT and (pack / "models" / "model_w4_e4.onnx").exists():
    datas.append((str(pack / "models"), "yoltech/core/language/packs/spanish/models"))
elif not LIGHT:
    print("AVISO: modelo GLiNER ausente; se construye la variante ligera.")

# Documentos legales junto al ejecutable (AGPL §4-§6)
for name in ("LICENSE", "ADDITIONAL_TERMS.md", "NOTICE", "AVISOS.md"):
    datas.append((str(ROOT / name), "."))
datas.append((str(ROOT / "licencias"), "licencias"))

# Dependencias con datos, binarios o importaciones dinámicas
for pkg in (
    "onnxruntime", "rapidocr_onnxruntime", "pymupdf", "tokenizers",
    "lingua", "phonenumbers", "pyrxing", "babel", "dateparser",
):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h

hiddenimports += [
    "uvicorn.loops.auto", "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto", "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on",
    "multipart", "sse_starlette",
]

a = Analysis(
    [str(ROOT / "empaquetado" / "yolt_launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=[
        "tkinter", "pytest", "huggingface_hub", "hf_xet", "fsspec", "tqdm",
        "filelock", "networkx", "psutil", "opentelemetry", "tabulate",
        "uvloop", "watchfiles", "unittest", "setuptools",
    ],
)
pyz = PYZ(a.pure)
_multi_ico = ROOT / "staging" / "Assets" / "yoltech-multi.ico"
_icon_path = _multi_ico if _multi_ico.exists() else (ROOT / "material-visual" / "favicon.ico")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="yolt",
    console=True,
    icon=str(_icon_path),
    version=str(ROOT / "empaquetado" / "version_info.txt"),
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name="yoltech",
)
