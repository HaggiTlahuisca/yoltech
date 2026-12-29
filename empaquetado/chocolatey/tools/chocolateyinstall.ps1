# SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
$ErrorActionPreference = 'Stop'
$toolsDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$packageArgs = @{
  packageName    = 'yoltech'
  unzipLocation  = $toolsDir
  url64bit       = 'https://github.com/HaggiTlahuisca/yoltech/releases/download/v1.0.0/yoltech-1.0.0-win-x64.zip'
  checksum64     = 'REEMPLAZAR_CON_SHA256_DEL_RELEASE'
  checksumType64 = 'sha256'
}
Install-ChocolateyZipPackage @packageArgs
# Shim: expone `yolt` en el PATH (Chocolatey crea shims para .exe dentro de tools\)
