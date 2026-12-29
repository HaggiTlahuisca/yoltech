<!-- SPDX-FileCopyrightText: 2026 Haggi Tlahuisca -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Avisos de terceros

## Yoltech

El código propio de Yoltech se distribuye bajo la licencia `AGPL-3.0-only`.
Consulte [`LICENSE`](LICENSE) para el texto oficial de la licencia y
[`ADDITIONAL_TERMS.md`](ADDITIONAL_TERMS.md) para los términos adicionales
aplicables.

La licencia AGPL de Yoltech no convierte automáticamente los componentes de
terceros en AGPL. Los paquetes, modelos, ejecutables, datos de idioma,
bibliotecas nativas y demás materiales conservan sus propias licencias y
avisos.

## Distribución local

La distribución final debe incluir únicamente los componentes que realmente
formen parte del instalador o del paquete Python. Antes de publicar una
versión, se debe:

1. regenerar `licencias/LICENCIAS_TERCEROS.md` y `licencias/SBOM.cdx.json`
   desde el entorno de construcción;
2. revisar manualmente los componentes no Python registrados en
   `licencias/inventario_licencias.json`;
3. copiar a `licencias/` los textos oficiales de cada licencia de terceros que
   corresponda;
4. verificar las DLLs, ejecutables y modelos incluidos;
5. conservar los avisos de copyright exigidos por cada proveedor.

## Componentes con revisión especial

- **PyMuPDF/MuPDF:** confirmar que el artefacto distribuido utiliza la variante
  AGPL y no una licencia comercial distinta.
- **Modelo GLiNER multi PII en ONNX (`model_w4_e4.onnx`, Apache-2.0):** conservar la licencia y los avisos de su origen (`hansa-institute/gliner_multi_pii-v1-onnx-w4`, basado en GLiNER de Urchade Zaratiana et al.).
- **Codificador base `microsoft/mdeberta-v3-base` (MIT):** declarado en `gliner_config.json` y distribuido con el modelo GLiNER. Licencia MIT, Copyright (c) Microsoft Corporation, verificada en el `LICENSE` del repositorio `microsoft/DeBERTa` y en la ficha del modelo en Hugging Face. Conservar el aviso de copyright y el texto de permiso MIT en la distribución.
- **Bibliotecas nativas:** revisar cada DLL, `.so` o `.dylib` por separado.

Este documento es un aviso técnico de distribución y no sustituye asesoría
legal sobre una versión concreta del instalador.
## Identidad visual y fuentes

- **Logo e íconos** (`material-visual/`, `static/brand/`): CC-BY-SA-4.0, © 2026 Haggi Tlahuisca. No conceden derechos de marca sobre «Yoltech».
- **Fuentes** Playfair Display, Cinzel, Source Sans 3 y Lora: SIL Open Font License 1.1, auto-alojadas en `static/fonts/` con su `OFL.txt`.
- **Herramientas de construcción:** PyInstaller (GPL-2.0 con excepción de bootloader), Inno Setup (licencia libre). No forman parte del código de Yoltech.
- **Binarios:** cada release incluye LICENSE, ADDITIONAL_TERMS.md, NOTICE, este archivo, `licencias/` y el SBOM; el código fuente de la misma etiqueta se publica en el release.

