; The installer, made by installer.py with Inno Setup 6. One setup file, for this Windows user only,
; so that it needs no administrator. Everything for AMD and NVIDIA is inside: the app itself takes what fits,
; at every start, so that it still fits after a new graphics card.
#ifndef Version
  #define Version "1.0"
#endif
#ifndef Source
  #define Source "..\..\dist\FXEditor"
#endif

[Setup]
AppId={{6B0B6B0E-5D0C-4C39-9C55-2F1B7A9E3D41}
AppName=FX Editor
AppVersion={#Version}
AppVerName=FX Editor {#Version}
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\FX Editor
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=no
CloseApplications=yes
RestartApplications=no
ChangesAssociations=yes
WizardStyle=modern
WizardSmallImageFile=..\..\assets\logo.png
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\FXEditor.exe
UninstallDisplayName=FX Editor
OutputDir=..\..\dist
OutputBaseFilename=FXEditor-Setup-{#Version}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=6

[Messages]
WizardReady=Install FX Editor
ReadyLabel1=Click Install. Everything is set up for this computer by itself.
ReadyLabel2a=FX Editor uses the fastest graphics card by itself.
ReadyLabel2b=FX Editor uses the fastest graphics card by itself.
FinishedLabel=FX Editor is ready. You find it on the desktop and in the Start menu.
ClickFinish=

[InstallDelete]
; What an earlier version had and this one hasn't
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\FX Editor"; Filename: "{app}\FXEditor.exe"
Name: "{userdesktop}\FX Editor"; Filename: "{app}\FXEditor.exe"; Check: WantsIcon

[Registry]
; PCs with two graphics cards, such as laptops: the fast one. Who has chosen something else keeps it.
Root: HKCU; Subkey: "Software\Microsoft\DirectX\UserGpuPreferences"; ValueType: string; ValueName: "{app}\FXEditor.exe"; ValueData: "GpuPreference=2;"; Flags: createvalueifdoesntexist uninsdeletevalue
; Project files open with a double click
Root: HKCU; Subkey: "Software\Classes\.vfxproj"; ValueType: string; ValueData: "FXEditor.Project"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKCU; Subkey: "Software\Classes\FXEditor.Project"; ValueType: string; ValueData: "FX Editor project"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\FXEditor.Project\DefaultIcon"; ValueType: string; ValueData: """{app}\FXEditor.exe"",0"
Root: HKCU; Subkey: "Software\Classes\FXEditor.Project\shell\open\command"; ValueType: string; ValueData: """{app}\FXEditor.exe"" ""%1"""

[Run]
Filename: "{app}\FXEditor.exe"; Description: "Open FX Editor"; Flags: nowait postinstall skipifsilent

[Code]
const
  NvidiaNeeded = 57000;  { 570.00: what the encoder in our FFmpeg asks for }

var
  Found: String;

function WantsIcon: Boolean;
begin
  Result := ExpandConstant('{param:noicon|0}') = '0';
end;

{ Windows says 32.0.15.7270, NVIDIA calls it 572.70: the last five digits. }
function NvidiaDriver(Version: String): Integer;
begin
  StringChangeEx(Version, '.', '', True);
  Result := StrToIntDef(Copy(Version, Length(Version) - 4, 5), 0);
end;

function About(Name, Id, Driver: String): String;
var
  Number: Integer;
begin
  Result := '';
  if Pos('VEN_10DE', Id) > 0 then begin
    Number := NvidiaDriver(Driver);
    Result := Name + #13#10 + '      NVIDIA: exports with NVENC, AI on the graphics card';
    if (Number > 0) and (Number < NvidiaNeeded) then
      Result := Result + #13#10 + Format('      Its driver (%d.%.2d) is too old for fast exports.', [Number div 100, Number mod 100]) + #13#10 +
        '      Please update it to 570 or newer from nvidia.com.';
  end else if (Pos('VEN_1002', Id) > 0) or (Pos('VEN_1022', Id) > 0) then
    Result := Name + #13#10 + '      AMD: exports with AMF, AI on the graphics card'
  else if Pos('PCI\', Id) = 1 then
    Result := Name + #13#10 + '      AI on the graphics card, exports with the processor';
end;

procedure LookAtHardware;
var
  Locator, Service, Cards, Card, Systems, System: Variant;
  I, Gigabytes: Integer;
  Text: String;
begin
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\cimv2');
#ifdef Pretend
    Found := About({#Pretend});
    if Found <> '' then
      Found := '   ' + Found + #13#10;
#else
    Cards := Service.ExecQuery('SELECT Name, PNPDeviceID, DriverVersion FROM Win32_VideoController');
    for I := 0 to Cards.Count - 1 do begin
      Card := Cards.ItemIndex(I);
      if not VarIsNull(Card.Name) and not VarIsNull(Card.PNPDeviceID) and not VarIsNull(Card.DriverVersion) then begin
        Text := About(Card.Name, Card.PNPDeviceID, Card.DriverVersion);
        if Text <> '' then
          Found := Found + '   ' + Text + #13#10 + #13#10;
      end;
    end;
#endif
    if Found = '' then
      Found := '   No AMD or NVIDIA graphics card. Previews and exports can be slow.' + #13#10;
    Systems := Service.ExecQuery('SELECT TotalVisibleMemorySize FROM Win32_OperatingSystem');
    System := Systems.ItemIndex(0);
    Gigabytes := (StrToInt64(System.TotalVisibleMemorySize) + 524288) div 1048576;
    if Gigabytes < 15 then
      Found := Found + #13#10 + Format('Memory: %d GB. It works, but 16 GB or more is better.', [Gigabytes]) + #13#10;
  except
    Log('Could not look at the hardware: ' + GetExceptionMessage);
  end;
end;

procedure InitializeWizard;
begin
  LookAtHardware;
  Log('Hardware:' + #13#10 + Found);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := 'Found in this computer:' + NewLine + NewLine + Found;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Folder: String;
begin
  Folder := ExpandConstant('{localappdata}\VideoPlayer\Cache');
  if (Step = usPostUninstall) and not UninstallSilent and DirExists(Folder) then
    if MsgBox('Delete the cache of FX Editor as well? It can be many gigabytes.' + #13#10#13#10 +
              'Your projects, settings and presets are kept either way.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Folder, True, True, True);
end;
