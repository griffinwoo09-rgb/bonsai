; Bonsai installer (Inno Setup 6). Built by build.ps1, which passes the version.
#ifndef AppVersion
  #error Run build.ps1, or pass /DAppVersion=x.y.z
#endif

[Setup]
; Never change AppId: Windows uses it to recognise updates.
AppId={{6B0E5C1B-6B0A-4C0B-9C55-3D3B2C7F5A11}
AppName=Bonsai
AppVersion={#AppVersion}
AppPublisher=Bonsai
AppPublisherURL=https://github.com/griffinwoo09-rgb/bonsai
AppSupportURL=https://github.com/griffinwoo09-rgb/bonsai/issues
DefaultDirName={autopf}\Bonsai
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=LICENSE
SetupIconFile=bonsai\data\bonsai.ico
UninstallDisplayIcon={app}\Bonsai.exe
OutputDir=dist
OutputBaseFilename=Bonsai-{#AppVersion}-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
; Files of an older version that the new one no longer has.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\Bonsai\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Bonsai"; Filename: "{app}\Bonsai.exe"
Name: "{autodesktop}\Bonsai"; Filename: "{app}\Bonsai.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Bonsai.exe"; Description: "Start Bonsai"; Flags: nowait postinstall skipifsilent
; Backups in Documents are never touched by the uninstaller.
