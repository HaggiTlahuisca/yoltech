<!-- SPDX-FileCopyrightText: 2026 Haggi Tlahuisca -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

<p align="center">
  <img src="material-visual/logo.png" width="220" alt="Isologo de Yoltech">
</p>

<h1 align="center">YOLTECH</h1>

<p align="center">
  Anonimizador local de documentos enfocado en documentos legales de México:<br>
  escrito en <b>Python (3.11 / 3.12)</b> con interfaz web local en <b>FastAPI</b>, redacción de PDF mediante <b>PyMuPDF</b>,<br>
  detección de entidades con <b>GLiNER (ONNX)</b> y OCR embebido con <b>RapidOCR (ONNX Runtime)</b>.
</p>

<p align="center">
  <a href="https://github.com/HaggiTlahuisca/yoltech/actions/workflows/compatibilidad.yml"><img src="https://github.com/HaggiTlahuisca/yoltech/actions/workflows/compatibilidad.yml/badge.svg?branch=main" alt="Compatibilidad"></a>
  <img src="https://img.shields.io/badge/versi%C3%B3n-1.0.0-c9a227" alt="Versión 1.0.0">
  <img src="https://img.shields.io/badge/estado-en%20desarrollo-960018" alt="Estado: en desarrollo">
  <img src="https://img.shields.io/badge/Python-3.11%20%7C%203.12-00a86b" alt="Python 3.11 | 3.12">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licencia-AGPL--3.0--only-blue.svg" alt="Licencia: AGPL-3.0-only"></a>
</p>

<p align="center">
  <a href="#características-principales">Características</a> &middot;
  <a href="#guía-de-usuario-e-instalación"><b>Instalación</b></a> &middot;
  <a href="#uso"><b>Uso</b></a> &middot;
  <a href="https://github.com/HaggiTlahuisca/yoltech/issues">Problemas</a> &middot;
  <a href="#modelo-de-idioma-y-ocr">Modelo y OCR</a> &middot;
  <a href="#guía-para-desarrolladores">Desarrolladores</a> &middot;
  <a href="#licencias-código-fuente-y-avisos">Licencias</a> &middot;
  <a href="AVISOS.md">Avisos</a>
</p>

---

## Características principales

- **Procesamiento local:** oculta datos personales (PII) sin enviar archivos a internet; el servidor web escucha únicamente en `127.0.0.1` y todo ocurre en tu computadora. El archivo original nunca se modifica y la copia resultante lleva el sufijo `_yoltech_testado`.
- **Formatos compatibles:** procesa `docx`, `xlsx` y `pdf`, además de los formatos adicionales `txt`, `md`, `csv`, `html` y `rtf` (el formato RTF se entrega como `docx`).
- **Redacción destructiva en PDF y tokens en otros formatos:** en PDF, el modo predeterminado aplica rectángulos negros destructivos mediante redacciones de **PyMuPDF**, de modo que el texto cubierto deja de ser extraíble; en el modo de fidelidad PDF se conservan la metadata y el número de páginas. En los demás formatos la sustitución se realiza por tokens estructurados según el escritor de cada formato.
- **Reducción de tamaño en PDF (post-testado):** activada por defecto con el perfil **Impresión y archivo** (`300 ppi`, conserva gráficos sin pérdida y texto monocromo) y configurable al perfil **Pantalla y correo** (`150 ppi`, JPEG media, CCITT Grupo 4 / Flate 1-bit a `300 ppi` para escaneos B/N) o desactivable desde **Configuración**. Opera *únicamente después* de aplicar la redacción destructiva, sin tocar el archivo original y sin dependencias externas adicionales (usa solo PyMuPDF y Pillow). También está disponible con un clic en la vista previa PDF o desde la terminal. Solo reemplaza la copia testada si el archivo resultante pesa estrictamente menos y supera las comprobaciones de reapertura e integridad de páginas.
- **Reconocimiento neuronal y OCR embebidos:** integra el modelo **GLiNER multi PII en ONNX de 4 bits** (`onnxruntime` y `tokenizers`) para nombres y empresas, así como **RapidOCR** sobre ONNX Runtime (`rapidocr-onnxruntime`) para PDF escaneados. No requiere programas externos como Tesseract, spaCy ni modelos de spaCy.
- **Detección de códigos QR y de barras:** incluye `pyrxing` (`<0.9.0`) para la lectura y el enmascarado de imágenes con códigos QR y de barras.
- **Opciones de control y máscaras por sesión:**
  - **Modo estricto:** las advertencias de riesgo bloquean la descarga.
  - **Montos:** permite enmascarar montos con símbolo de moneda (desactivado por defecto).
  - **Máscaras personalizadas:** términos propios con opciones de mayúsculas, acentos, espacios y palabras completas; permanecen activos solo durante la sesión y se borran al salir.
- **Enfocado en español de México (`es-MX`):** la interfaz funcional está limitada a español de México. No ofrece recuperación ni desanonimización, ni procesamiento por lotes.
- **Distribución en código fuente:** por el momento no se generan ejecutables (`.exe`) ni instaladores compilados; el proyecto se compone de archivos de código y recursos (`.py`, `.po`, `.css`, `.js`, `.html`, `.md`, `.txt`, `.yaml`, `.json` y `.toml`).

---

## Guía de usuario e instalación

### Requisitos del sistema

- **Python 3.11 o 3.12** (`requires-python = ">=3.11,<3.13"` en `pyproject.toml`).
- Dependencias declaradas en `requisitos.txt` (incluyen PyMuPDF, RapidOCR sobre ONNX Runtime, `onnxruntime>=1.32,<2`, `tokenizers==0.23.3`, `pyrxing<0.9.0`, `babel>=2.14`, `numpy<2` y FastAPI).
- No se requiere ningún programa externo (ni Tesseract, ni spaCy, ni modelos de spaCy).

### Clonado del repositorio

```bash
git clone https://github.com/HaggiTlahuisca/yoltech.git
cd yoltech
```

### Opciones de instalación

Yoltech no se publica en PyPI ni cuenta por ahora con ejecutables empaquetados; se ejecuta desde la carpeta del proyecto mediante un entorno virtual local (`.venv`).

1. **Scripts de instalación:**
   ```bash
   ./instaladores/instalar.sh       # macOS / Linux
   ./instaladores/instalar.ps1      # Windows (PowerShell)
   ```
   Los instaladores crean `.venv`, instalan `requisitos.txt`, verifican `gliner_config.json`, `tokenizer.json` y `model_w4_e4.onnx` en `src/yoltech/core/language/packs/spanish/models/` y descargan automáticamente desde Hugging Face cualquier archivo faltante (en especial `model_w4_e4.onnx`, que está excluido de Git por `*.onnx`), comprobando su tamaño en bytes y su SHA-256 antes de guardarlo; si un archivo ya existe pero no coincide, se vuelve a descargar. Si no hay conexión a internet, el instalador se detiene con un error al descargar el modelo, pero el `.venv` y las dependencias ya quedan instalados: vuelve a ejecutarlo cuando tengas conexión, o descarga el modelo después desde **Ajustes > Idiomas > Descargar** o copia los archivos manualmente en esa carpeta. La aplicación hace la misma verificación (tamaño y SHA-256) en su propia descarga.

   Para volver a entrar al entorno virtual en una terminal nueva (por ejemplo, si cerraste la anterior):

   ```powershell
   .\.venv\Scripts\Activate.ps1      # Windows (PowerShell)
   ```

   ```bash
   source .venv/bin/activate         # macOS / Linux
   ```

   Si PowerShell bloquea el script, ejecuta `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` solo en esa ventana.

2. **Instalación manual con `pip` o `uv`:**
   ```bash
   python -m venv .venv
   .venv/bin/pip install -r requisitos.txt      # macOS / Linux
   .venv\Scripts\pip install -r requisitos.txt  # Windows
   ```
   Si utilizas `uv`, también puedes instalar las dependencias con:
   ```bash
   uv pip install -r requisitos.txt
   ```
   *(Con la instalación manual, descarga después `model_w4_e4.onnx` desde **Ajustes > Idiomas > Descargar** dentro de la interfaz).*

### Uso

```bash
python yolt.py                          # abre la interfaz web en el navegador
python yolt.py archivo.pdf              # procesa un archivo desde la terminal
python yolt.py archivo.pdf --strict     # procesa un archivo en modo estricto
python yolt.py archivo.pdf --reduce-pdf # reduce el PDF testado con el perfil print (o screen)
python yolt.py archivo.pdf --reduce-ppi 150 --reduce-quality 65
python yolt.py serve [--port N] [--strict] [--mask-amounts] [--no-update-check]
python yolt.py stop                     # detiene un servidor en ejecución
python yolt.py doctor [--no-network]    # verifica el entorno
```

El servidor escucha solo en `127.0.0.1`. Al iniciar, `python yolt.py` abre el navegador con la URL local. Si instalaste el paquete en modo editable, también queda disponible el comando `yolt` (`yoltech.cli.__main__:main`).

### Cierre de sesión y limpieza

El servidor se apaga cuando se pulsa **Salir**, se cierra la pestaña o la ventana del navegador, se presiona `Ctrl+C` en la terminal, se cierra la terminal o se apaga el equipo. Perder el foco de la ventana o cambiar de pestaña **no** cuenta como salida. Al cerrar la sesión se eliminan los documentos procesados y los archivos temporales.

### Datos que se ocultan

- Nombres, empresas, datos fiscales y financieros, direcciones, correos electrónicos y teléfonos.

---

## Modelo de idioma y OCR

### Modelo de idioma (español)

La detección de nombres y empresas utiliza un modelo **GLiNER multi PII en ONNX de 4 bits**:

| Archivo | Tamaño | SHA-256 |
| --- | ---: | --- |
| `model_w4_e4.onnx` | 245 661 754 bytes | `d156092b…1453` |
| `tokenizer.json` | 16 331 948 bytes | `914bd3c8…cab7` |
| `gliner_config.json` | 732 bytes | `69e141f7…5c16` |

- **Origen:** [`hansa-institute/gliner_multi_pii-v1-onnx-w4`](https://huggingface.co/hansa-institute/gliner_multi_pii-v1-onnx-w4), basado en GLiNER de Urchade Zaratiana et al.
- **Licencia:** Apache-2.0, igual que el original.

`tokenizer.json` y `gliner_config.json` se incluyen en el repositorio dentro de `src/yoltech/core/language/packs/spanish/models/`; `model_w4_e4.onnx` está excluido de Git (regla `*.onnx` en `.gitignore`) por su tamaño (~234 MiB). Los scripts de `instaladores/` descargan automáticamente cualquier archivo que falte o que no coincida (verificando tamaño en bytes y SHA-256). Además, si falta alguno al iniciar la aplicación, la sección **Idiomas** de **Ajustes** ofrece la opción **Descargar**: cada archivo se baja desde Hugging Face a un área temporal, se verifica por tamaño y SHA-256, y solo entonces se coloca en el directorio del modelo. La descarga puede cancelarse a mitad del proceso y el modelo queda activo sin reiniciar.

El codificador base declarado en `gliner_config.json` es `microsoft/mdeberta-v3-base`, con licencia MIT (Copyright (c) Microsoft Corporation; consulta `licencias/inventario_licencias.json`).

### OCR de PDF escaneados

El reconocimiento óptico de caracteres usa **RapidOCR** sobre ONNX Runtime (`rapidocr-onnxruntime`), ya incluido en las dependencias sin instalaciones adicionales.

- Solo se aplica OCR a páginas **escaneadas**: páginas sin texto nativo cubiertas en al menos el 50 % por una imagen. Las páginas con texto nativo no pasan por OCR, evitando volver a analizar logotipos, escudos, encabezados o pies de página impresos como texto.
- Si una imagen grande (al menos el 20 % de la página) con contenido aparece en una página que sí tiene texto, Yoltech no la procesa con OCR y muestra el aviso `PDF_IMAGE_UNCHECKED`. Las marcas de agua y los logotipos pequeños no generan ese aviso.
- Si el OCR no está disponible, el procesamiento de PDF escaneados se rechaza con un mensaje.

### Modo Mac (experimental)

La distribución `mac-app-lab` emplea el backend experimental `pdf_oxide_pikepdf`. Sus dependencias opcionales (`pdf_oxide==0.3.82` y `pikepdf==10.19.0`) están definidas en `requisitos-oxide.txt` y en el extra `oxide` de `pyproject.toml`. En esa variante el modelo de español viaja dentro del paquete y no se descarga desde la aplicación. La prueba de humo está en `src/yoltech/mac_app/smoke.py`.

---

## Guía para desarrolladores

### Instalación editable y backend opcional

El empaquetado local utiliza `hatchling>=1.21` (`pyproject.toml`) y define el comando `yolt` (`yoltech.cli.__main__:main`):

```bash
# Instalación en desarrollo (editable)
pip install -e .
# o con uv:
uv pip install -e .

# Instalar el backend PDF experimental (PDF Oxide + pikepdf)
pip install .[oxide]
```

Para activar el backend experimental, define la variable de entorno `YOLTECH_PDF_BACKEND=pdf_oxide_pikepdf`. El backend predeterminado es PyMuPDF.

### Registros y retroalimentación

Los registros diarios de la aplicación se guardan en `~/.yoltech/logs/`. Las acciones manuales de enmascarar y desenmascarar se almacenan como eventos JSONL sin el texto original en `feedback-AAAA-MM-DD.jsonl`.

### Auditoría de licencias y SBOM

Ejecuta `herramientas/auditar_licencias.py` desde la raíz del repositorio para regenerar el inventario en Markdown, el SBOM en formato CycloneDX 1.6 y el archivo de requisitos bloqueados a partir del entorno Python activo y de `licencias/inventario_licencias.json`:

```bash
python -m pip install --no-deps .
python herramientas/auditar_licencias.py
```

Las rutas predeterminadas son `licencias/LICENCIAS_TERCEROS.md`, `licencias/inventario_licencias.json`, `licencias/SBOM.cdx.json` y `requisitos-bloqueados.txt`.

Antes de publicar una versión, revisa manualmente los componentes nativos, bibliotecas dinámicas y modelos neuronales (en particular PyMuPDF/MuPDF, GLiNER en ONNX y RapidOCR), conforme a la lista de verificación de [AVISOS.md](AVISOS.md).

### Compatibilidad y pruebas

El flujo `.github/workflows/compatibilidad.yml` instala el paquete desde cero y ejecuta importaciones, compilación y verificaciones en `ubuntu-latest`, `windows-latest` y `macos-latest` con Python 3.12. Los resultados en entornos reales de Windows y macOS deben revisarse al ejecutar ese flujo.

### Identidad visual

La paleta de colores, la tipografía y las reglas de uso del isologo están documentadas en [`material-visual/ficha-tecnica.md`](material-visual/ficha-tecnica.md) (en el README se muestra el isologo a 220 px de ancho, por encima del mínimo de 120 px indicado en la ficha).

---

## Estructura del proyecto

```text
Yoltech/
├── LICENSE                              # Texto oficial literal de AGPL-3.0
├── ADDITIONAL_TERMS.md                  # Aviso de derechos de autor, términos adicionales (§7) y alcance CC BY-SA
├── NOTICE                               # Aviso corto de componentes de terceros
├── AVISOS.md                            # Avisos y lista de verificación para distribución
├── README.md                            # Documentación general en español (CC-BY-SA-4.0)
├── pyproject.toml                       # Metadatos del paquete, dependencias, extra oxide y script yolt
├── REUSE.toml                           # Etiquetado SPDX de archivos JSON, logotipo y modelo
├── requisitos.txt                       # Dependencias de ejecución con pip o uv
├── requisitos-oxide.txt                 # Dependencias opcionales para el backend experimental oxide
├── requisitos-bloqueados.txt            # Versiones exactas fijadas por auditar_licencias.py
├── .gitignore                           # Exclusiones de control de versiones
├── yolt.py                              # Punto de entrada directo desde la raíz del proyecto
├── .github/workflows/
│   └── compatibilidad.yml               # Matriz de pruebas de instalación e importaciones (Python 3.12)
├── herramientas/
│   └── auditar_licencias.py             # Generador de inventario, SBOM y requisitos bloqueados
├── instaladores/
│   ├── instalar.sh                      # Instalador local para macOS / Linux
│   └── instalar.ps1                     # Instalador local para Windows (PowerShell)
├── licencias/
│   ├── LICENCIAS_TERCEROS.md            # Inventario detallado de licencias (generado por auditoría)
│   ├── inventario_licencias.json        # Control manual de modelos y componentes no Python
│   └── SBOM.cdx.json                    # Lista de materiales de software en CycloneDX 1.6
├── material-visual/
│   ├── logo.png                         # Isologo original de Yoltech (CC-BY-SA-4.0)
│   └── ficha-tecnica.md                 # Especificación de marca, paleta de colores y tipografía
└── src/
    └── yoltech/
        ├── __init__.py                  # Definición del paquete y versión (0.1.0)
        ├── cli/                         # Interfaz de línea de comandos (yolt)
        ├── webapp/                      # Interfaz web local en FastAPI
        ├── core/pdf_reduce/             # Motor de reducción y optimización post-testado de PDF
        ├── core/language/packs/spanish/models/
        │   ├── model_w4_e4.onnx         # Modelo GLiNER multi PII (ONNX de 4 bits, Apache-2.0; excluido de Git, lo descarga el instalador o la app)
        │   ├── tokenizer.json           # Tokenizador del modelo de español
        │   └── gliner_config.json       # Configuración del modelo de español
        └── mac_app/
            └── smoke.py                 # Prueba de humo del modo Mac experimental
```

---

## Licencias, código fuente y avisos

- **Código fuente original de Yoltech:** [AGPL-3.0-only](LICENSE) (elegida porque el proyecto usa PyMuPDF bajo AGPL), complementada por los términos adicionales de la Sección 7 detallados en [ADDITIONAL_TERMS.md](ADDITIONAL_TERMS.md), incluyendo la cláusula de marca sobre «Yoltech», su isologo e ícono (Sección 7(e)). Cubre los archivos propios `.py`, `.po`, `.css`, `.js`, `.html`, así como los archivos propios `.yaml`, `.json`, `.toml` y los archivos de empaquetado en `empaquetado/`.
- **Documentación y material visual original:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/legalcode), conforme a la lista exacta de archivos en [ADDITIONAL_TERMS.md](ADDITIONAL_TERMS.md) y en `REUSE.toml` (`README.md`, `AVISOS.md`, `material-visual/ficha-tecnica.md`, `material-visual/logo.png`, los íconos de `material-visual/` y sus copias en `src/yoltech/webapp/static/brand/`).
- **Fuentes tipográficas auto-alojadas:** Playfair Display, Cinzel, Source Sans 3 y Lora bajo [SIL Open Font License 1.1](https://openfontlicense.org/) (`src/yoltech/webapp/static/fonts/`), redistribuidas como obras separadas sin conexión a servidores externos.
- **Código fuente correspondiente (Secciones 6 y 13 de AGPL-3.0):** el código fuente completo de cada versión se publica en el repositorio [`https://github.com/HaggiTlahuisca/yoltech`](https://github.com/HaggiTlahuisca/yoltech) (etiqueta y *tarball* en cada *release*), junto con `pyproject.toml`, `requisitos.txt`, `requisitos-bloqueados.txt`, los scripts de `instaladores/`, `herramientas/` y los archivos de `empaquetado/`.
- **Binarios de Windows y SmartScreen:** los paquetes ZIP portables y el instalador de Inno Setup publicados en GitHub Releases salen **sin firma de código** y acompañados de su hash SHA-256 y SBOM. Windows SmartScreen puede mostrar el aviso «Windows protegió su PC» (*Más información* → *Ejecutar de todas formas*). El canal firmado oficialmente por Microsoft es el paquete **MSIX en Microsoft Store** (también disponible vía `winget install --source msstore Yoltech`).
- **Componentes de terceros y modelos con avisos propios:**
  - **PyMuPDF / MuPDF:** confirmar antes de distribuir que el artefacto corresponde a la variante AGPL.
  - **Modelo GLiNER multi PII (ONNX de 4 bits):** Apache-2.0 (`hansa-institute/gliner_multi_pii-v1-onnx-w4`, basado en GLiNER de Urchade Zaratiana et al.); codificador base `microsoft/mdeberta-v3-base` bajo MIT (Microsoft Corporation).
  - **Modelos ONNX de RapidOCR:** Apache-2.0 heredada de PaddleOCR (confirmar el archivo `NOTICE` del *wheel* exacto).
  - **`pikepdf` y `pdf_oxide` (solo en el extra opcional `oxide`):** MPL-2.0 y MIT/Apache-2.0, respectivamente.
- **Trazabilidad y avisos completos:** consulta [NOTICE](NOTICE), [AVISOS.md](AVISOS.md), [`licencias/LICENCIAS_TERCEROS.md`](licencias/LICENCIAS_TERCEROS.md), `licencias/SBOM.cdx.json` y `licencias/inventario_licencias.json`.