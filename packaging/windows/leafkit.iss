; Inno Setup script for LeafKit (Windows installer).
;
; Builds dist\LeafKit-Setup-<version>.exe from the PyInstaller one-folder
; output at dist\LeafKit\. Using a one-folder build plus an installer avoids
; the antivirus false positives that single-file PyInstaller exes trigger
; (see AGENT.md section 5).
;
; Usage, from the repository root (after PyInstaller has run):
;   iscc packaging\windows\leafkit.iss
;
; Override the version from CI if needed:
;   iscc /DAppVersion=0.1.0 packaging\windows\leafkit.iss

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

#define AppName "LeafKit"
#define AppPublisher "LeafKit"
#define AppURL "https://github.com/shahariarpo/LeafKit"
#define AppExeName "LeafKit.exe"
#define RepoRoot "..\.."

[Setup]
AppId={{8F9B3C4E-6B5A-4E2A-9D71-3F4E5A6B7C8D}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
AllowNoIcons=yes
LicenseFile={#RepoRoot}\LICENSES
OutputDir={#RepoRoot}\dist
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
SetupIconFile={#RepoRoot}\packaging\leafkit.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#RepoRoot}\dist\LeafKit\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\LICENSES"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
