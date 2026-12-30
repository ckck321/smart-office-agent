@echo off
chcp 65001 >nul
setlocal EnableExtensions
rem ============================================================
rem  智能办公室 Agent —— Windows 构建脚本
rem  产物：dist\MultiLineAgent\MultiLineAgent.exe（onedir）
rem        若本机装有 Inno Setup 6，继续产出 dist\installer\*-Setup-*.exe
rem  前置：Python 3.12（64 位，勾选 Add to PATH）；可选 Inno Setup 6
rem  注意：PyInstaller 不能跨平台交叉编译，Windows 包必须在 Windows 上构建。
rem ============================================================

rem 切到项目根目录（本脚本在 packaging\ 下）
cd /d "%~dp0.."
if errorlevel 1 goto :fail_cd

set "VENV=.venv-build"
set "PY=%VENV%\Scripts\python.exe"

rem ---- 1. 检查 Python ----
where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 未找到 python。请先安装 Python 3.12 64 位并勾选 Add to PATH。
  exit /b 1
)
python --version
if errorlevel 1 goto :fail

rem ---- 2. 检查必需文件（缺失即中止，不打残缺包）----
for %%F in (run.py static docs\API.md vendor\deer-flow\LICENSE THIRD_PARTY_NOTICES.md packaging\app.spec) do (
  if not exist "%%F" (
    echo [错误] 缺少必需文件：%%F —— 构建中止，不允许降级打包。
    exit /b 1
  )
)

rem ---- 3. 建 venv 并装 PyInstaller ----
if not exist "%PY%" (
  echo [信息] 创建构建 venv：%VENV%
  python -m venv "%VENV%"
  if errorlevel 1 goto :fail
)
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%PY%" -m pip install "pyinstaller>=6,<7"
if errorlevel 1 goto :fail
rem 若项目将来引入运行时依赖（requirements.txt），一并安装
if exist requirements.txt (
  "%PY%" -m pip install -r requirements.txt
  if errorlevel 1 goto :fail
)

rem ---- 4. PyInstaller 打包（onedir）----
echo [信息] 开始 PyInstaller 打包……
"%PY%" -m PyInstaller packaging\app.spec --noconfirm --clean
if errorlevel 1 goto :fail

if not exist "dist\MultiLineAgent\MultiLineAgent.exe" (
  echo [错误] 打包未产出 dist\MultiLineAgent\MultiLineAgent.exe
  exit /b 1
)
echo [完成] onedir 产物：%CD%\dist\MultiLineAgent\MultiLineAgent.exe

rem ---- 5. 可选：Inno Setup 安装包 ----
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
where ISCC >nul 2>nul && set "ISCC=ISCC"
if defined ISCC (
  echo [信息] 检测到 Inno Setup，编译安装包……
  "%ISCC%" packaging\installer.iss
  if errorlevel 1 goto :fail
  echo [完成] 安装包在 dist\installer\ 下。
) else (
  echo [提示] 未检测到 Inno Setup 6，跳过安装包编译。
  echo        安装 Inno Setup 6 后执行：ISCC.exe packaging\installer.iss
  echo        中文界面需 ChineseSimplified.isl 语言文件，见 packaging\README-打包说明.md
)

echo.
echo 构建结束。提醒：Docker 与模型 API Key 无法内置，首次启动设置向导会检测并引导补齐。
exit /b 0

:fail_cd
echo [错误] 无法切换到项目根目录。
exit /b 1

:fail
echo [错误] 构建失败，退出码 %errorlevel%。请看上方输出定位原因，不要跳过失败步骤继续分发。
exit /b 1
