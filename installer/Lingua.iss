; Build with: iscc /DVersion=0.1.0 installer\Lingua.iss
[Setup]
AppId={{59196C31-77DB-4863-B5FF-A9D19A22F0C2}
AppName=Lingua
AppVersion={#Version}
AppPublisher=Lingua
AppPublisherURL=https://github.com/maroc-dev/lingua
DefaultDirName={autopf}\Lingua
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
MinVersion=10.0.20348
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
; Stopping between removing the old files and copying the new ones would leave a Lingua that cannot start.
AllowCancelDuringInstall=no
SetupIconFile=..\lingua\assets\lingua.ico
UninstallDisplayIcon={app}\Lingua.exe
; Lingua has no file types. This makes Windows drop its stored copy of the icon, which can stay the old one after an update.
ChangesAssociations=yes
OutputDir=..\dist
OutputBaseFilename=Lingua-Setup

[Messages]
WinVersionTooLowError=Lingua needs Windows 11, because older versions cannot record a single app's sound.

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"

[InstallDelete]
; Old library files must not mix with the new version.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Lingua\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Lingua"; Filename: "{app}\Lingua.exe"
Name: "{autodesktop}\Lingua"; Filename: "{app}\Lingua.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Lingua.exe"; Description: "Start Lingua"; Flags: nowait postinstall skipifsilent
; Lingua's own update runs silently and opens Lingua again.
Filename: "{app}\Lingua.exe"; Flags: nowait; Check: Updating

[Code]
function Updating: Boolean;
begin
  Result := ExpandConstant('{param:update|no}') = 'yes';
end;

[UninstallRun]
Filename: "{app}\Lingua.exe"; Parameters: "--quit"; RunOnceId: "Quit"

[UninstallDelete]
; The large language models go. The small settings file stays for a later reinstall.
Type: filesandordirs; Name: "{localappdata}\Lingua\models"
Type: filesandordirs; Name: "{localappdata}\Lingua\update"
