#define Version "0.1.10"
[Setup]
SetupArchitecture=x64
AppId={{A3D90C3F-281E-40B8-B534-D57026836AE5}
AppName=AKI
AppVersion={#Version}
VersionInfoVersion={#Version}.0
VersionInfoProductName=AKI
VersionInfoProductVersion={#Version}.0
AppPublisher=AKI
DefaultDirName={localappdata}\Programs\AKI
DefaultGroupName=AKI
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
UninstallDisplayIcon={app}\AKI.exe
OutputDir=..\dist
OutputBaseFilename=AKI-Setup
SetupIconFile=aki.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
[Files]
Source: "..\dist\AKI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\CHANGELOG.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\PROGRESS.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\HANDOFF.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\PROMPT-RU.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\examples\*.json"; DestDir: "{app}\examples"; Flags: onlyifdoesntexist
[Icons]
Name: "{group}\AKI"; Filename: "{app}\AKI.exe"
Name: "{autodesktop}\AKI"; Filename: "{app}\AKI.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\AKI.exe"; Description: "Запустить AKI"; Flags: nowait postinstall skipifsilent
[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "AKI"; Flags: dontcreatekey uninsdeletevalue
