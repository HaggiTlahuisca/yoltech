#!/usr/bin/env sh
# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
# Instalador de Yoltech para macOS y Linux.
# Crea un entorno virtual local en .venv e instala las dependencias de requisitos.txt.
# No publica ni instala el paquete en el sistema.

set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-python3}"
VENV_DIR="$ROOT/.venv"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "No se encontró Python 3. Instálalo (versión 3.11 o 3.12) y vuelve a ejecutar este instalador." >&2
  exit 1
fi

if ! "$PYTHON" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 13) else 1)'; then
  echo "Yoltech requiere Python 3.11 o 3.12. Versión detectada: $("$PYTHON" -V)." >&2
  exit 1
fi

echo "Creando entorno virtual en .venv..." >&2
if [ ! -d "$VENV_DIR" ]; then
  "$PYTHON" -m venv "$VENV_DIR"
fi
VENV_PY="$VENV_DIR/bin/python"

echo "Instalando dependencias de requisitos.txt. Puede tardar varios minutos..." >&2
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$VENV_PY" -r requisitos.txt
else
  "$VENV_PY" -m pip install --upgrade pip
  "$VENV_PY" -m pip install -r requisitos.txt
fi

echo "Comprobando el modelo de español (model_w4_e4.onnx, tokenizer.json y gliner_config.json)..." >&2
MODEL_DIR="$ROOT/src/yoltech/core/language/packs/spanish/models"
"$VENV_PY" - "$MODEL_DIR" <<'EOF'
import hashlib
import http.client
import sys
import urllib.error
import urllib.request
from pathlib import Path

model_dir = Path(sys.argv[1])
model_dir.mkdir(parents=True, exist_ok=True)

BASE_URL = "https://huggingface.co/hansa-institute/gliner_multi_pii-v1-onnx-w4/resolve/main/"
# (nombre, tamaño en bytes, SHA-256): mismos valores que usa la aplicación (webapp/language_models.py).
files = [
    (
        "gliner_config.json",
        732,
        "69e141f7fe1864e0d81ab0e542c68387d588db62393bcd93b471d54dcf0f5c16",
    ),
    (
        "tokenizer.json",
        16331948,
        "914bd3c8fb7b525af9e23b60d0ec7b1248ddb2b99014efd9c02ebeb022f8cab7",
    ),
    (
        "model_w4_e4.onnx",
        245661754,
        "d156092bc39badb9a4a7b01bb11585f2f6069c76c3a9c8ab5bf69ad3294f1453",
    ),
]

chunk_size = 1024 * 1024


def sha256_of(path):
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


for filename, expected_size, expected_sha in files:
    dest = model_dir / filename
    if dest.is_file() and dest.stat().st_size == expected_size and sha256_of(dest) == expected_sha:
        print(f"  Ya existe {filename} (tamaño y SHA-256 correctos).", file=sys.stderr, flush=True)
        continue
    if dest.is_file():
        print(
            f"  Aviso: {filename} no coincide con el tamaño o el SHA-256 esperados "
            f"({dest.stat().st_size} bytes). Se descargará de nuevo.",
            file=sys.stderr,
            flush=True,
        )

    part = model_dir / f"{filename}.part"
    size_label = (
        f"{expected_size / (1024 * 1024):.1f} MiB"
        if expected_size >= 1024 * 1024
        else f"{expected_size} bytes"
    )
    print(f"  Descargando {filename} ({size_label})...", file=sys.stderr, flush=True)
    req = urllib.request.Request(BASE_URL + filename, headers={"User-Agent": "yoltech-installer/0.1.0"})
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(req, timeout=60) as resp:
            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in content_type:
                raise RuntimeError(
                    f"La respuesta para {filename} fue HTML ({content_type}), no el archivo esperado."
                )
            downloaded = 0
            next_report = 10
            with part.open("wb") as out:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    out.write(chunk)
                    digest.update(chunk)
                    downloaded += len(chunk)
                    if expected_size >= 10 * 1024 * 1024:
                        pct = int(downloaded * 100 / expected_size)
                        if pct >= next_report:
                            print(
                                f"    {filename}: {min(pct, 100)}% ({downloaded / (1024 * 1024):.1f} MiB)",
                                file=sys.stderr,
                                flush=True,
                            )
                            next_report = (pct // 10 + 1) * 10
        if downloaded != expected_size:
            raise RuntimeError(
                f"Tamaño inesperado para {filename}: se descargaron {downloaded} bytes "
                f"(se esperaban {expected_size} bytes)."
            )
        if digest.hexdigest() != expected_sha:
            raise RuntimeError(
                f"El SHA-256 de {filename} no coincide con el esperado; el archivo descargado "
                "no se guardó."
            )
        part.replace(dest)
        print(f"  Listo: {filename} ({downloaded} bytes, SHA-256 verificado).", file=sys.stderr, flush=True)
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, RuntimeError) as exc:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
        print(
            f"Error al descargar {filename}: {exc}\n"
            "Puedes volver a intentar este instalador con conexión a internet o "
            "descargar el modelo desde Ajustes > Idiomas > Descargar en Yoltech.",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
EOF

echo "Instalación completa." >&2
echo "Para iniciar Yoltech ejecuta: .venv/bin/python yolt.py" >&2
echo "Verifica el entorno con:      .venv/bin/python yolt.py doctor --no-network" >&2
