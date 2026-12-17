; ALICE Windows installer (Inno Setup 6), built by .github/workflows/windows.yml:
;   iscc /DAppVersion=X.Y.Z[-beta.N] /DNumericVersion=X.Y.Z /DSourceDir=..\dist\app installer\alice.iss
;   (SourceDir is made by installer\bundle.ps1: the source, its own Python and every package, pinned by uv.lock)
; No admin rights: installs to %LOCALAPPDATA%\ALICE. Nothing is downloaded or installed on the PC: install.ps1 only
; points the venv at the bundled Python and makes the shortcut. Updates come as release packages
; (alice/pkgupdate.py); when the packages change, ALICE runs a new ALICE-Setup.exe silently (/VERYSILENT).
; Voice ships with local Whisper; its models are downloaded in the app's setup wizard when Voice is picked (#1189).
; The big optional local voice engine (Chatterbox) is added later in the app.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\app"
#endif

[Setup]
AppId={{8F1C5E2A-6B7D-4A3E-9C21-5A1CE0000001}
AppName=ALICE
AppVersion={#AppVersion}
VersionInfoVersion={#NumericVersion}
AppPublisher=Viox Development
DefaultDirName={localappdata}\ALICE
DefaultGroupName=ALICE
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ALICE-Setup
SetupIconFile=..\alice\app\static\alice.ico
UninstallDisplayIcon={app}\alice\app\static\alice.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; A silent update from ALICE closes the running ALICE (its Python holds the package DLLs) and reopens it after.
CloseApplications=force
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[InstallDelete]
; The old source goes, so modules removed in the new version don't linger; the git history of a pre-package
; install too (updates no longer use git). The venv stays unless it is from the old setup (system Python).
Type: filesandordirs; Name: "{app}\alice"
Type: filesandordirs; Name: "{app}\.git"
Type: filesandordirs; Name: "{app}\.update-old"
Type: filesandordirs; Name: "{app}\.update-new"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
; ALICE's AppUserModelID (#1198): toasts and Settings > Notifications show "ALICE" with its icon. install.ps1's
; `alice shortcut` puts the same ID on the Start menu and desktop shortcuts; uninstall removes the key.
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\Viox.ALICE"; ValueType: string; ValueName: "DisplayName"; \
  ValueData: "ALICE"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\Viox.ALICE"; ValueType: string; ValueName: "IconUri"; \
  ValueData: "{app}\alice\app\static\alice.png"
Root: HKCU; Subkey: "Software\Classes\AppUserModelId\Viox.ALICE"; ValueType: string; \
  ValueName: "IconBackgroundColor"; ValueData: "0"

[Run]
; Points the bundled venv at this folder's Python and makes the shortcut (a few seconds, offline).
Filename: "powershell.exe"; \
  Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install.ps1"" -FromInstaller"; \
  WorkingDir: "{app}"; StatusMsg: "Setting up ALICE..."; Flags: waituntilterminated runhidden
; Then ALICE opens on its setup wizard: language, a model, and the optional features to install.
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m alice app"; WorkingDir: "{app}"; \
  Description: "Open ALICE and finish setup"; Flags: postinstall nowait skipifsilent skipifdoesntexist
; A silent update started by ALICE itself: open it again.
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: "-m alice app"; WorkingDir: "{app}"; \
  Flags: nowait skipifdoesntexist; Check: WizardSilent

[UninstallRun]
; Stop the core so the files can be deleted, and remove its autostart entry; user data (~\.alice) is kept.
Filename: "{app}\.venv\Scripts\python.exe"; Parameters: "-c ""from alice.app.system import stop_core; stop_core()"""; Flags: runhidden skipifdoesntexist; RunOnceId: "StopCore"
Filename: "{app}\.venv\Scripts\python.exe"; Parameters: "-m alice core uninstall"; Flags: runhidden skipifdoesntexist; RunOnceId: "Autostart"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}"

[Code]
// Before files are replaced: stop ALICE's background core (its Python holds DLLs in the venv), and drop a venv made
// by the old setup on the system Python; the bundled one replaces it.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Cfg: AnsiString;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe')) then
    Exec(ExpandConstant('{app}\.venv\Scripts\python.exe'),
      '-c "from alice.app.system import stop_core; stop_core()"', ExpandConstant('{app}'), SW_HIDE,
      ewWaitUntilTerminated, Code);
  if LoadStringFromFile(ExpandConstant('{app}\.venv\pyvenv.cfg'), Cfg) and (Pos('relocatable = true', Cfg) = 0) then
    DelTree(ExpandConstant('{app}\.venv'), True, True, True);
end;
