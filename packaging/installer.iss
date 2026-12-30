; Inno Setup 安装脚本 —— 智能办公室 Agent 桌面软件（onedir 产物打包为单个安装程序）
; 前置：先用 packaging/build_windows.bat 产出 dist\MultiLineAgent\，
;       再用 Inno Setup 6 编译本脚本：  ISCC.exe packaging\installer.iss
; 产物：dist\installer\MultiLineAgent-Setup-<版本>.exe
;
; 中文界面：需要简体中文语言文件 ChineseSimplified.isl 放在 Inno Setup 的
; Languages 目录（官方翻译库 jrsoftware/issrc 仓库 Files/Languages 或
; inno-setup 语言包下载）。若编译机没有该文件，编译会直接报错——这是故意的，
; 不静默退回英文界面冒充中文版；补齐语言文件后重编即可。
;
; 无降级原则：Docker 本体与模型账号无法内置进安装包。安装程序做两件事：
;   1) 说明页明确告知这两项前提与补齐路径；
;   2) 检测本机 Docker 命令是否存在并如实显示结果（不假装已就绪）。
; 真正的就绪门禁在首次启动的设置向导（/api/setup/status）：未补齐禁止执行。

#define MyAppName "智能办公室 Agent"
#define MyAppNameEn "MultiLineAgent"
; 版本与 app/version.py（单一来源）保持一致，tests/test_theme_version.py 校验
#define MyAppVersion "1.7.2"
#define MyAppPublisher "智能办公室 Agent"
#define MyAppExeName "智能办公室Agent.exe"
; 构建产物目录（相对本脚本所在 packaging/ 的上一级项目根）
#define DistDir "..\dist\MultiLineAgent"

[Setup]
; AppId 为本产品固定标识，发布后不要改（改了会导致新旧版并存、卸载错乱）。
AppId={{8F3A2C41-6B7D-4E19-9A52-1D4C7E90B2F6}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppNameEn}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; 当前用户安装，不强制管理员权限；Docker Desktop 的安装仍需管理员（其自身要求）。
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist\installer
OutputBaseFilename={#MyAppNameEn}-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; 许可/声明页：第三方许可汇总，含 DeerFlow MIT 声明（见项目根 THIRD_PARTY_NOTICES.md）
LicenseFile=..\THIRD_PARTY_NOTICES.md
UninstallDisplayIcon={app}\{#MyAppExeName}
; 正式对外发布时启用签名（需先备好代码签名证书，见 README-打包说明.md）：
; SignTool=signtool
; SignedUninstaller=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
; onedir 全部产物（含 _internal\static、docs、vendor\deer-flow 与其 LICENSE）
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 第三方许可声明单独再放一份到安装根目录，便于用户与法务查阅
Source: "..\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
; 安装后首次启动：程序会打开本地界面并进入设置向导做真实检测
; （Docker 沙箱运行时、模型 API 连通性），未补齐前禁止执行任务，不会假装跑通。
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}（首次启动将进入设置向导检测 Docker 与模型配置）"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清理程序自身日志；用户数据（各线目录/数据库/配置）默认保留，避免误删。
; 如需彻底清除，用户可手动删除数据目录（位置见首次启动向导与打包说明）。
Type: filesandordirs; Name: "{app}\logs"

[Code]
var
  PrereqPage: TOutputMsgWizardPage;

{ 检测 Docker 命令是否存在（只检测，不安装、不假装就绪）。
  Docker 本体无法内置：其安装涉及 WSL2/虚拟化与管理员权限，
  且 Docker Desktop 有其自身许可条款，须由用户从官方渠道安装。 }
function DockerInstalled: Boolean;
var
  ResultCode: Integer;
begin
  Result := Exec('cmd.exe', '/c where docker >nul 2>nul', '', SW_HIDE,
                 ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

procedure InitializeWizard;
var
  DockerText: String;
begin
  if DockerInstalled then
    DockerText := '已检测到 Docker 命令。首次启动时设置向导还会检测 Docker 服务是否真正运行（docker info），未运行请先启动 Docker Desktop。'
  else
    DockerText := '未检测到 Docker。沙箱执行依赖 Docker，请先从官方渠道安装 Docker Desktop（https://www.docker.com/products/docker-desktop/，Windows 版需启用 WSL2），安装并启动后再打开本软件。未安装前，设置向导会停在检测环节，不会执行任务。';

  PrereqPage := CreateOutputMsgPage(wpWelcome,
    '运行前提说明（安装前请确认）',
    '以下两项无法内置进安装包，需在本机补齐；软件首次启动会逐项真实检测',
    '1. Docker 沙箱运行时' + #13#10 +
    '   ' + DockerText + #13#10 + #13#10 +
    '2. 模型 API 账号与 Key' + #13#10 +
    '   本软件不内置任何模型账号。首次启动的设置向导中，为至少一条线填写' +
    '模型服务的 Base URL、API Key 与模型名，向导会真实请求模型服务做连通性检测；' +
    '检测通过后才能执行任务。Key 只保存在本机配置中，不回显明文、不写日志。' + #13#10 + #13#10 +
    '两项都补齐并通过检测后，软件才进入完整功能；任一未就绪，界面会停留在' +
    '设置向导并给出补齐路径，不会以模拟结果冒充真实执行。');
end;
