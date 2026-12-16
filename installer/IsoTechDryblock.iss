; Inno Setup script for the IsoTech Dry Block Controller installer.
; Build the folder app first:  pyinstaller --distpath dist/app IsoTechDryblock-installer.spec
; then:                         iscc /DMyAppVersion=0.2.0 installer\IsoTechDryblock.iss
; (build_installer.bat does both.)  Output: dist\IsoTechDryblock-Setup-<version>.exe

#define MyAppName "IsoTech Dry Block Controller"
#define MyAppExe "IsoTechDryblock.exe"
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif

[Setup]
; AppId must never change: it is how Windows knows a new version replaces the old one.
AppId={{4E1691A8-CF42-409A-BD26-50F4E1317398}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
DefaultDirName={autopf}\IsoTech Dryblock
DefaultGroupName=IsoTech Dryblock
DisableProgramGroupPage=yes
; Installs for the current user without admin rights; the first page offers
; "install for all users" (needs admin) as well.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=IsoTechDryblock-Setup-{#MyAppVersion}
SetupIconFile=..\assets\IsoTechDryblock.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; clear out the previous version's libraries before copying the new ones
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\app\IsoTechDryblock\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\examples\*"; DestDir: "{app}\examples"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"
Name: "{group}\{#MyAppName} (simulator)"; Filename: "{app}\{#MyAppExe}"; Parameters: "--sim"; Comment: "Try the app with simulated dry blocks"
Name: "{group}\Read me"; Filename: "{app}\README.md"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
