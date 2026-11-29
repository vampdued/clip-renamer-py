; Video Clip Renamer Pro — Windows Installer (Inno Setup 6)
; Built via: uv run --extra dev python packaging/build_exe.py --installer

#ifndef MyAppVersion
  #define MyAppVersion "0.11.0"
#endif

#define MyAppName "Video Clip Renamer Pro"
#define MyAppPublisher "Video Clip Renamer Pro Contributors"
#define MyAppURL "https://github.com/vampdued/clip-renamer-py"
#define MyAppExeName "ClipRenamer.exe"
#define MyCliExeName "clip-renamer.exe"

[Setup]
; NOTE: The value of AppId uniquely identifies this application for in-place upgrades.
AppId={{B7D9F3C4-6E2A-4D8B-9F14-3C8A7E5D1209}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\ClipRenamer
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=ClipRenamer-{#MyAppVersion}-setup
SetupIconFile=..\assets\icons\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ChangesEnvironment=yes
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll
DisableProgramGroupPage=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "addtopath"; Description: "Add clip-renamer CLI to User PATH"; GroupDescription: "Command-line integration:"; Flags: checkablealone
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Exclude any Portable Mode marker so installed copies always use %APPDATA%\ClipRenamer.
Source: "..\dist\ClipRenamer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "portable.txt,*.portable"

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  EnvSubKey = 'Environment';
  PathValueName = 'Path';

function NormalizePathEntry(const Value: string): string;
begin
  Result := RemoveBackslashUnlessRoot(Trim(Value));
end;

function PathContainsEntry(const Paths, Target: string): Boolean;
var
  Remaining, Segment, NormTarget: string;
  SepPos: Integer;
begin
  Result := False;
  NormTarget := NormalizePathEntry(Target);
  if NormTarget = '' then
    Exit;

  Remaining := Paths;
  while Remaining <> '' do
  begin
    SepPos := Pos(';', Remaining);
    if SepPos > 0 then
    begin
      Segment := Copy(Remaining, 1, SepPos - 1);
      Remaining := Copy(Remaining, SepPos + 1, Length(Remaining) - SepPos);
    end
    else
    begin
      Segment := Remaining;
      Remaining := '';
    end;

    if CompareText(NormalizePathEntry(Segment), NormTarget) = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

procedure AddAppToUserPath(const AppDir: string);
var
  Paths, NormApp: string;
begin
  NormApp := NormalizePathEntry(AppDir);
  if NormApp = '' then
    Exit;

  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvSubKey, PathValueName, Paths) then
    Paths := '';

  if PathContainsEntry(Paths, NormApp) then
    Exit;

  if (Paths <> '') and (Paths[Length(Paths)] <> ';') then
    Paths := Paths + ';';
  Paths := Paths + NormApp;

  if not RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvSubKey, PathValueName, Paths) then
    Log('Failed to update HKCU\Environment\Path with ' + NormApp);
end;

procedure RemoveAppFromUserPath(const AppDir: string);
var
  Paths, Remaining, Segment, NormTarget, NewPaths: string;
  SepPos: Integer;
  Changed: Boolean;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvSubKey, PathValueName, Paths) then
    Exit;

  NormTarget := NormalizePathEntry(AppDir);
  Remaining := Paths;
  NewPaths := '';
  Changed := False;

  while Remaining <> '' do
  begin
    SepPos := Pos(';', Remaining);
    if SepPos > 0 then
    begin
      Segment := Copy(Remaining, 1, SepPos - 1);
      Remaining := Copy(Remaining, SepPos + 1, Length(Remaining) - SepPos);
    end
    else
    begin
      Segment := Remaining;
      Remaining := '';
    end;

    if NormalizePathEntry(Segment) = '' then
      Continue;

    if CompareText(NormalizePathEntry(Segment), NormTarget) = 0 then
    begin
      Changed := True;
      Continue;
    end;

    if NewPaths <> '' then
      NewPaths := NewPaths + ';';
    NewPaths := NewPaths + Trim(Segment);
  end;

  if not Changed then
    Exit;

  if NewPaths = '' then
    RegDeleteValue(HKEY_CURRENT_USER, EnvSubKey, PathValueName)
  else
    RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvSubKey, PathValueName, NewPaths);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddAppToUserPath(ExpandConstant('{app}'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveAppFromUserPath(ExpandConstant('{app}'));
end;
