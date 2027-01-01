[Setup]
AppId=com.phone-harness.BetterMirroring
AppName=BetterMirroring
AppPublisher=Phone Harness
AppVersion={#Version}
AppPublisherURL=https://github.com/phone-harness/phone-harness
DefaultDirName={localappdata}\Programs\BetterMirroring
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
SetupIconFile={#Stage}\icon.ico
UninstallDisplayIcon={app}\BetterMirroring.exe
OutputBaseFilename=BetterMirroring-Setup
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#Stage}\app\BetterMirroring\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\BetterMirroring"; Filename: "{app}\BetterMirroring.exe"

[Run]
Filename: "{app}\BetterMirroring.exe"; Description: "Open BetterMirroring"; Flags: postinstall nowait skipifsilent
