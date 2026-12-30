#!/usr/bin/env bash
# ============================================================
#  智能办公室 Agent —— Linux 构建脚本（自用验证/服务器部署用）
#  产物：dist/MultiLineAgent/MultiLineAgent（onedir，Linux 可执行文件）
#  注意：PyInstaller 不能跨平台交叉编译——此脚本产出的是 Linux 版，
#        不能当 Windows exe 分发；Windows 包请在 Windows 上跑
#        packaging/build_windows.bat。
# ============================================================
set -euo pipefail

# 切到项目根目录（本脚本在 packaging/ 下）
cd "$(dirname "$0")/.."

VENV=".venv-build"
PY="$VENV/bin/python"

die() { echo "[错误] $*" >&2; exit 1; }

# ---- 1. 检查 Python ----
command -v python3 >/dev/null 2>&1 || die "未找到 python3，请先安装 Python 3.12。"
python3 --version

# ---- 2. 检查必需文件（缺失即中止，不打残缺包）----
for f in run.py static docs/API.md vendor/deer-flow/LICENSE THIRD_PARTY_NOTICES.md packaging/app.spec; do
  [ -e "$f" ] || die "缺少必需文件：$f —— 构建中止，不允许降级打包。"
done

# ---- 3. 建 venv 并装 PyInstaller ----
if [ ! -x "$PY" ]; then
  echo "[信息] 创建构建 venv：$VENV"
  python3 -m venv "$VENV" || die "venv 创建失败（Debian/Ubuntu 可能需先装 python3-venv）。"
fi
"$PY" -m pip install --upgrade pip
"$PY" -m pip install "pyinstaller>=6,<7"
# 若项目将来引入运行时依赖（requirements.txt），一并安装
if [ -f requirements.txt ]; then
  "$PY" -m pip install -r requirements.txt
fi

# ---- 4. PyInstaller 打包（onedir）----
echo "[信息] 开始 PyInstaller 打包……"
"$PY" -m PyInstaller packaging/app.spec --noconfirm --clean

[ -x "dist/MultiLineAgent/MultiLineAgent" ] \
  || die "打包未产出 dist/MultiLineAgent/MultiLineAgent"

echo "[完成] onedir 产物：$(pwd)/dist/MultiLineAgent/MultiLineAgent"
echo "提醒：Docker 与模型 API Key 无法内置，首次启动设置向导会检测并引导补齐；"
echo "      未就绪时任务执行接口返回 409，不会以模拟结果冒充真实执行。"
