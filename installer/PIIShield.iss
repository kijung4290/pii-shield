#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppName "PII 쉴드"
#define AppExe "PIIShield.exe"

[Setup]
AppId={{8C4D3B2A-91E0-4F55-A76C-31B2E90D1F44}
AppMutex=PIIShieldDesktopAppMutex
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} 개인정보 비식별화 프로그램 설치
DefaultDirName={localappdata}\Programs\PIIShield
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir=..\dist
OutputBaseFilename=PIIShield-Setup-{#AppVersion}-x64
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
CloseApplicationsFilter=PIIShield.exe

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Files]
Source: "..\dist\PIIShield\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "바탕화면에 바로가기 만들기"; Flags: checkedonce

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{#AppName} 실행"; Flags: postinstall nowait skipifsilent
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: IsPIIShieldUpdate

[Code]
function IsPIIShieldUpdate: Boolean;
begin
  Result := ExpandConstant('{param:PIISHIELDUPDATE|0}') = '1';
end;
