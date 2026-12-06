; 气象卫星产品解码器 — Inno Setup 安装脚本
; 用法: ISCC /DAPPVER=4.0.0 installer.iss  (先运行 build_exe.bat 产出 dist\fy_app\)

#ifndef APPVER
#define APPVER "4.0.0"
#endif

#define APPNAME "气象卫星产品解码器"
#define PUBLISHER "BD1APP"

[Setup]
AppId={{7E1F0A62-9C34-4BD8-9D2E-2F0B46A5D311}
AppName={#APPNAME}
AppVersion={#APPVER}
AppVerName={#APPNAME} v{#APPVER}
AppPublisher={#PUBLISHER}
DefaultDirName={autopf}\WeatherToolkit
DefaultGroupName={#APPNAME}
UninstallDisplayName={#APPNAME}
OutputDir=installer
OutputBaseFilename=WeatherToolkit-Setup-{#APPVER}-x64
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
WizardStyle=modern
MinVersion=10.0

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务:"

[Files]
Source: "dist\fy_app\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#APPNAME}"; Filename: "{app}\fy_app.exe"
Name: "{group}\卸载 {#APPNAME}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#APPNAME}"; Filename: "{app}\fy_app.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\fy_app.exe"; Description: "立即运行 {#APPNAME}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
