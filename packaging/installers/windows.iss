; Compile with build_windows.py beside this file.
[Setup]
AppId=LibraryWorkbench.Windows.x64
AppName=Library Workbench
AppVersion={#ReleaseVersion}
VersionInfoVersion={#NumericVersion}
DefaultDirName={localappdata}\Programs\Library Workbench
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
AppMutex=Local\LibraryWorkbenchInstaller
CloseApplications=no
RestartApplications=no
UninstallDisplayIcon={app}\versions\{#ReleaseVersion}\Library Workbench.exe
OutputBaseFilename={#SetupName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
InfoBeforeFile=windows-welcome.txt

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}\versions\{#ReleaseVersion}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Library Workbench"; Filename: "{app}\versions\{#ReleaseVersion}\Library Workbench.exe"

[Run]
Filename: "{app}\versions\{#ReleaseVersion}\Library Workbench.exe"; Description: "Open Library Workbench"; Flags: nowait postinstall skipifsilent
