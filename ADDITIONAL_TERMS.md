<!-- SPDX-FileCopyrightText: 2026 Haggi Tlahuisca -->
<!-- SPDX-License-Identifier: AGPL-3.0-only -->

# Additional terms and licensing scope

Copyright (c) 2026 Haggi Tlahuisca.

The original code and project files of Yoltech authored by Haggi Tlahuisca (including `.py`, `.po`, `.css`, `.js`, and `.html` files, as well as original `.yaml`, `.json`, and `.toml` configuration and data files) are licensed under the **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)**. No later version of the GNU Affero General Public License applies. The unmodified verbatim license text from the Free Software Foundation is provided in [LICENSE](LICENSE).

Yoltech is distributed as source files and, starting with version 1.0.0, as Windows binaries (`.exe` built with PyInstaller, ZIP, Inno Setup installer and MSIX). Every binary release ships with `LICENSE`, this file, `NOTICE`, `AVISOS.md`, the third-party licenses and SBOM in `licencias/`, and the Corresponding Source (tag and tarball of the same version) is published in the same release at <https://github.com/HaggiTlahuisca/yoltech>.

Third-party components, libraries, neural-network models, and generated third-party inventory artifacts (such as `model_w4_e4.onnx`, `tokenizer.json`, `gliner_config.json`, `licencias/LICENCIAS_TERCEROS.md`, `licencias/SBOM.cdx.json`, and `requisitos-bloqueados.txt`) remain governed by their respective licenses and notices, as documented in [AVISOS.md](AVISOS.md) and [`licencias/inventario_licencias.json`](licencias/inventario_licencias.json), with official third-party notices and inventories stored in `licencias/`.

## Additional terms under Section 7 of AGPL-3.0

Solely with respect to the portions of the work for which Haggi Tlahuisca holds copyright, the following terms supplement the AGPL-3.0 pursuant to Section 7:

1. **Preservation of notices and attribution (Section 7(b)):**
   You must preserve all copyright notices, license notices, disclaimers of warranty, and applicable author attribution or origin notices included in the program and in any Appropriate Legal Notices displayed by interactive interfaces.

2. **Modification notice requirement (Sections 5(a), 7(b), and 7(c)):**
   Modified versions conveyed or distributed under this license must carry prominent notices stating that they have been modified, including the relevant date(s) of modification, and clearly indicating that the modifications are based on the original Yoltech software developed by Haggi Tlahuisca, so that modified versions are not misrepresented as the original release.

3. **No trademark license (Section 7(e)):**
   This license does not grant any right to use the trademarks, service marks, trade names, logos, or brand identity elements of the licensor, except for minimal factual, nominative references solely to the extent required to satisfy the attribution and origin notice requirements in items 1 and 2 above.

Failure to comply with these additional terms with respect to covered material authored by Haggi Tlahuisca constitutes a violation of the license and may result in termination of rights under Section 8 of the AGPL-3.0.

## Non-code content licensing (separate scope)

The following non-code files created exclusively for Yoltech by Haggi Tlahuisca are licensed separately under the **Creative Commons Attribution-ShareAlike 4.0 International License (`CC-BY-SA-4.0`)**, as recorded in `REUSE.toml` and referenced in [AVISOS.md](AVISOS.md):

### Documentation and brand specification (3 files)
- `README.md`
- `AVISOS.md`
- `material-visual/ficha-tecnica.md` *(excluding embedded code snippets such as CSS variables when incorporated into the program, which are governed by `AGPL-3.0-only`)*

### Original visual assets (1 file)
- `material-visual/logo.png`

This separate license applies solely to the files listed above, grants no trademark rights, and neither modifies nor replaces the `AGPL-3.0-only` license governing the program's source code (nor the separate licenses governing third-party libraries, models, or generated inventories). Full text: <https://creativecommons.org/licenses/by-sa/4.0/legalcode>.