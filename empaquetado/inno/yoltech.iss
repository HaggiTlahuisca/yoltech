; SPDX-FileCopyrightText: 2026 Haggi Tlahuisca
; SPDX-License-Identifier: AGPL-3.0-only
; Additional terms apply under Section 7; see ADDITIONAL_TERMS.md.
; Compilar con: iscc empaquetado\inno\yoltech.iss   (desde la raíz de herramienta/)
#define AppVersion "1.0.0"

[Setup]
AppId={{6E1B7C52-3A0D-4F57-9C1B-0A1B2C3D4E5F}
AppName=Yoltech
AppVersion={#AppVersion}
AppPublisher=Haggy Tlahuisca
AppPublisherURL=https://github.com/HaggiTlahuisca/yoltech
AppSupportURL=https://github.com/HaggiTlahuisca/yoltech/issues
DefaultDirName={autopf}\Yoltech
DefaultGroupName=Yoltech
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\material-visual\favicon.ico
UninstallDisplayIcon={app}\yolt.exe
OutputDir=..\..\dist
OutputBaseFilename=yoltech-{#AppVersion}-setup-x64
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
ChangesEnvironment=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "addpath"; Description: "Agregar «yolt» al PATH"; Flags: checkedonce

[Files]
Source: "..\..\dist\yoltech\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
; El acceso directo abre la interfaz web local (equivale a `yolt` sin argumentos)
Name: "{group}\Yoltech"; Filename: "{app}\yolt.exe"; IconFilename: "{app}\yolt.exe"
Name: "{group}\Desinstalar Yoltech"; Filename: "{uninstallexe}"

[Registry]
Root: HKA; Subkey: "{code:EnvKey}"; ValueType: expandsz; ValueName: "Path"; \
  ValueData: "{olddata};{app}"; Tasks: addpath; Check: NeedsAddPath(ExpandConstant('{app}'))

[Code]
function EnvKey(Param: String): String;
begin
  if IsAdminInstallMode then
    Result := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
  else
    Result := 'Environment';
end;

function NeedsAddPath(Param: String): Boolean;
var
  OrigPath: String;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', OrigPath) then
    OrigPath := '';
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;
