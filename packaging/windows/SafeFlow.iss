[Setup]
AppId={{150E2D25-17F7-47BA-A5B8-C65EB1E86E01}
AppName=SafeFlow
AppPublisher=mendozie
AppVersion={#Release}
VersionInfoVersion={#FileVersion}
VersionInfoTextVersion={#Release}
VersionInfoProductTextVersion={#Release}
VersionInfoCompany=mendozie
AppPublisherURL=https://github.com/mendozie/SafeFlow-Public
DefaultDirName={localappdata}\Programs\SafeFlow
DefaultGroupName=SafeFlow
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
SetupArchitecture=x64
MinVersion=10.0.22000
AppMutex=Local\SafeFlowDesktopBeta
CloseApplications=no
RestartApplications=no
SetupIconFile=SafeFlow.ico
UninstallDisplayIcon={app}\SafeFlow.exe
OutputBaseFilename=SafeFlow-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
LicenseFile={#Stage}\licenses\Windows-distribution.txt

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SafeFlow"; Filename: "{app}\SafeFlow.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\SafeFlow.exe"; Description: "{cm:LaunchProgram,SafeFlow}"; Flags: postinstall nowait skipifsilent
