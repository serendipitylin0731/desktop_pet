#define Product "宠映工坊"
#define Version "1.2.10"
#define Exe "YingPetStudio.exe"
#ifndef BundleDir
  #define BundleDir "..\dist\YingPetStudio"
#endif

[Setup]
AppId={{BD16B271-E7A8-4950-A9E0-0E11BE3F71AD}
AppName={#Product}
AppVersion={#Version}
AppVerName={#Product} {#Version}
AppPublisher={#Product}
DefaultDirName={localappdata}\Programs\YingPetStudio
DefaultGroupName={#Product}
PrivilegesRequired=lowest
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=YingPetStudio-Setup-{#Version}-x64
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#Exe}
UninstallDisplayName={#Product}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
DisableDirPage=no
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
chinesesimplified.StartupOptions=启动设置
english.StartupOptions=Startup
chinesesimplified.AutoStart=开机自动启动（登录 Windows 后）
english.AutoStart=Start the desktop pet when I sign in to Windows

[Tasks]
Name: "autostart"; Description: "{cm:AutoStart}"; GroupDescription: "{cm:StartupOptions}"; Flags: unchecked
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{autoprograms}\映宠工坊.lnk"; Check: IsStudioShortcut('{autoprograms}\映宠工坊.lnk')
Type: files; Name: "{autodesktop}\映宠工坊.lnk"; Check: IsStudioShortcut('{autodesktop}\映宠工坊.lnk')

[Icons]
Name: "{autoprograms}\{#Product}"; Filename: "{app}\{#Exe}"; IconFilename: "{app}\{#Exe}"; IconIndex: 0; AppUserModelID: "YingPetStudio.App"
Name: "{autodesktop}\{#Product}"; Filename: "{app}\{#Exe}"; IconFilename: "{app}\{#Exe}"; IconIndex: 0; AppUserModelID: "YingPetStudio.App"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "YingPetStudio"; ValueData: """{app}\{#Exe}"" --startup"; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "YingPetStudio"; Flags: deletevalue; Tasks: not autostart

[Run]
Filename: "{app}\{#Exe}"; Description: "{cm:LaunchProgram,{#Product}}"; Flags: nowait postinstall skipifsilent

[Code]
function IsStudioShortcut(const Path: String): Boolean;
var
  LinkPath: String;
  Shell, Link: Variant;
begin
  Result := False;
  LinkPath := ExpandConstant(Path);
  if not FileExists(LinkPath) then Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(LinkPath);
    Result := CompareText(Link.TargetPath, ExpandConstant('{app}\{#Exe}')) = 0;
  except
    Log('Could not read shortcut target: ' + LinkPath);
  end;
end;
