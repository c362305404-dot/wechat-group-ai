; 微信群 AI 助手 - Windows 标准安装包脚本 (Inno Setup 6)
#define MyAppName "微信群 AI 助手"
#ifndef MyAppVersion
  #define MyAppVersion "2.4.1"
#endif
#define MyAppPublisher "WeChat Group AI"
#define MyAppExeName "WeChatGroupAI.exe"

[Setup]
AppId={{9A3E5D12-4F8B-4A6C-B1E7-284C6F190D52}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\WeChatGroupAI
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=lowest
OutputDir=release
OutputBaseFilename=WeChatGroupAI-Setup-v{#MyAppVersion}
SetupIconFile=app.ico
UninstallDisplayIcon={app}\app.ico
ChangesAssociations=yes
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
CloseApplications=yes

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupWindowTitle=%1 安装向导
ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=立即安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonFinish=完成(&F)
WelcomeLabel1=欢迎安装 [name]
WelcomeLabel2=即将把 [name/ver] 安装到您的电脑（无需安装 Python，无需管理员权限）。%n%n安装完成后，您可以直接绑定微信群、填入自己的 AI 密钥并提问汇总。
ClickNext=点击「下一步」继续，或点击「取消」退出安装。
WizardSelectDir=选择安装位置
SelectDirDesc=您希望将 [name] 安装到哪个文件夹？
SelectDirLabel3=安装程序将把 [name] 安装到以下文件夹。
SelectDirBrowseLabel=点击「下一步」继续，或点击「浏览」选择其他文件夹。
ButtonBrowse=浏览(&R)...
WizardSelectTasks=选择附加任务
SelectTasksDesc=您希望安装程序同时执行哪些附加操作？
SelectTasksLabel2=勾选您需要的选项，然后点击「下一步」：
WizardReady=准备就绪
ReadyLabel1=现在可以开始将 [name] 安装到您的电脑了。
ReadyLabel2a=点击「立即安装」开始安装，或点击「上一步」修改设置。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候…
FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=安装程序已将 [name] 成功安装到您的电脑。
FinishedLabel=安装程序已将 [name] 成功安装到您的电脑，您可以直接点击桌面图标启动。
ClickFinish=点击「完成」退出安装向导。
ExitSetupTitle=退出安装
ExitSetupMessage=安装尚未完成，确定要退出安装程序吗？
ConfirmUninstall=确定要彻底卸载 %1 吗？（您的本地聊天缓存与密钥配置保留在用户数据目录中）
UninstalledAll=%1 已从您的电脑中移除。

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加选项:"

[Files]
Source: "dist\WeChatGroupAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "app.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "小白3分钟操作手册.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon
Name: "{autoprograms}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
procedure SHChangeNotify(wEventId: Longint; uFlags: Cardinal; dwItem1, dwItem2: Longint);
  external 'SHChangeNotify@shell32.dll stdcall';

function InitializeSetup(): Boolean;
var
  ResultCode: Integer;
begin
  // Quietly stop any running instance before upgrading
  Exec('taskkill.exe', '/F /IM {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    // Flush Windows Shell & Desktop icon cache so updated app.ico appears immediately
    SHChangeNotify($08000000, $0000, 0, 0);
    Exec('ie4uinit.exe', '-show', '', SW_HIDE, ewNoWait, ResultCode);
  end;
end;

function InitializeUninstall(): Boolean;
var
  ResultCode: Integer;
begin
  Exec('taskkill.exe', '/F /IM {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := True;
end;

