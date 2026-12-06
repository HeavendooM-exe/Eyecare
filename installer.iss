; EyeCare installer script. Build it with Inno Setup 6.3 or newer (free: jrsoftware.org).
; build.bat runs it for you when Inno Setup is installed.

#ifndef MyAppVersion
  #define MyAppVersion "2.2.0"
#endif

[Setup]
AppId={{6F2B8D14-3C7A-4E59-9A1D-5B0E7C42A9F3}
AppName=EyeCare
AppVersion={#MyAppVersion}
AppPublisher=HeavendooM-exe
AppPublisherURL=https://github.com/HeavendooM-exe/Eyecare
AppSupportURL=https://github.com/HeavendooM-exe/Eyecare/issues
AppUpdatesURL=https://github.com/HeavendooM-exe/Eyecare/releases
DefaultDirName={autopf}\EyeCare
DefaultGroupName=EyeCare
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\EyeCare.exe
SetupIconFile=eyecare.ico
OutputDir=installer
OutputBaseFilename=EyeCare-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Installs just for you, so no administrator prompt. The wizard offers "all users" as a choice.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "autostart"; Description: "Start EyeCare when &Windows starts"; GroupDescription: "Options:"; Flags: unchecked

[Files]
Source: "dist\EyeCare.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\EyeCare"; Filename: "{app}\EyeCare.exe"; AppUserModelID: "HeavendooM.EyeCare"
Name: "{autodesktop}\EyeCare"; Filename: "{app}\EyeCare.exe"; Tasks: desktopicon; AppUserModelID: "HeavendooM.EyeCare"

[Registry]
; Same entry the app's own "Start with Windows" checkbox uses.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "EyeCare"; ValueData: """{app}\EyeCare.exe"" --minimized"; Tasks: autostart

[Run]
Filename: "{app}\EyeCare.exe"; Description: "Start EyeCare"; Flags: nowait postinstall skipifsilent

[Code]
// Ask a running copy to quit cleanly (this also resets the screen colors),
// then make sure nothing is left holding the file.
procedure QuitRunningApp();
var
  ResultCode: Integer;
begin
  if FileExists(ExpandConstant('{app}\EyeCare.exe')) then
  begin
    Exec(ExpandConstant('{app}\EyeCare.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(2000);
  end;
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM EyeCare.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  QuitRunningApp();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    QuitRunningApp();
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'EyeCare');
end;
