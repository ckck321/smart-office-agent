# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包规格 —— 智能办公室 Agent 桌面软件

入口：项目根目录 run.py（本地 Web UI 服务，只监听 127.0.0.1:8765）
构建：在项目根目录执行  pyinstaller packaging/app.spec --noconfirm --clean
      （或用 packaging/build_windows.bat / build_linux.sh）

onefile 与 onedir 取舍（结论：推荐 onedir + Inno Setup 安装包）
----------------------------------------------------------------
onefile：
  + 只有一个 exe，分发看起来简单。
  - 每次启动要把整个包解压到临时目录，启动慢；杀毒软件/SmartScreen 更容易误报；
  - 本软件要带 static/、docs/、vendor/deer-flow/ 等大量数据文件，onefile 下
    路径在临时目录、退出即删，DeerFlow 适配层按真实路径启动子进程/读配置时
    极易踩坑；升级只能整包替换，无法增量。
onedir（本规格采用）：
  + 启动快、文件布局与源码一致（_internal/ 下即 static、docs、vendor），
    适配层用真实路径即可；配合 Inno Setup 做成单个安装包，用户体验同样是
    “双击一个安装程序”，卸载也干净。
  - 产物是文件夹，不能只拷一个 exe 给别人——用安装包分发即可，不要裸发文件夹。

无降级原则：关键文件缺失时构建直接失败（见下方检查），绝不产出“缺 DeerFlow
也能装”的残缺包。前提缺失（Docker、模型 API Key）无法内置，由安装程序说明页
+ 首次启动设置向导检测并引导补齐，未就绪禁止执行（见 docs/API.md 门禁）。
"""
import os
import sys

# SPECPATH 是 PyInstaller 注入的 spec 所在目录（packaging/），项目根在其上一级。
ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821
APP_NAME = "MultiLineAgent"

# ---------------------------------------------------------------- 前置检查
# 缺任何一项都中止构建，避免打出残缺包冒充完整版。
_required = [
    os.path.join(ROOT, "run.py"),
    os.path.join(ROOT, "static"),
    os.path.join(ROOT, "docs", "API.md"),
    os.path.join(ROOT, "vendor", "deer-flow", "LICENSE"),
    os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"),
]
_missing = [p for p in _required if not os.path.exists(p)]
if _missing:
    raise SystemExit(
        "构建中止：缺少必需文件（不允许降级打包）：\n  " + "\n  ".join(_missing)
    )

# ---------------------------------------------------------------- 数据文件
datas = [
    # 前端静态资源与文档：整目录带入，运行时路径与源码一致
    (os.path.join(ROOT, "static"), "static"),
    (os.path.join(ROOT, "docs"), "docs"),
    (os.path.join(ROOT, "THIRD_PARTY_NOTICES.md"), "."),
    (os.path.join(ROOT, "progress.md"), "."),
]

# vendor/deer-flow 必要文件清单说明：
#   必须带：LICENSE（MIT 声明，法律必需）、DeerFlow 源码与配置模板
#           （适配层按真实路径启动/生成配置）、README 等说明。
#   不带：  .git/（版本库）、node_modules/、.venv/、__pycache__/、
#           构建缓存与测试产物——体积大且运行时不需要；
#           DeerFlow 的 Python 依赖由其自身环境/Docker 沙箱承载，不塞进本包。
#   做法：遍历 vendor/deer-flow，按下方排除表过滤后逐文件加入 datas，
#         保持相对路径 vendor/deer-flow/... 不变。
_VENDOR_EXCLUDE_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".next", ".turbo", "dist", "build", ".pytest_cache", ".mypy_cache",
    # 运行时数据与密钥目录：开发机本地运行产生的任何数据绝不进安装包
    ".deer-flow", "data", "logs", "outputs", "uploads",
}
# 密钥/本地配置/数据库文件：无论出现在 vendor 哪一层都不打包，
# 防止开发机真实 API Key 随安装包外泄（审核 I8）。
_VENDOR_EXCLUDE_FILES = {
    ".env", "config.yaml", "config.json", "extensions_config.json",
}
_VENDOR_EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".log", ".key", ".pem")
_vendor_root = os.path.join(ROOT, "vendor", "deer-flow")
for _dirpath, _dirnames, _filenames in os.walk(_vendor_root):
    _dirnames[:] = [d for d in _dirnames if d not in _VENDOR_EXCLUDE_DIRS]
    for _fn in _filenames:
        if _fn in _VENDOR_EXCLUDE_FILES or _fn.startswith(".env."):
            continue
        if _fn.endswith(_VENDOR_EXCLUDE_SUFFIXES):
            continue
        _src = os.path.join(_dirpath, _fn)
        _rel_dir = os.path.relpath(_dirpath, ROOT)  # vendor/deer-flow[/子目录]
        datas.append((_src, _rel_dir))

# 可选图标：packaging/app.ico 存在才用，不存在不报错（Windows 构建时放正式图标）。
_icon = os.path.join(SPECPATH, "app.ico")  # noqa: F821
icon = _icon if os.path.isfile(_icon) else None

# 控制台窗口：自用/排障期默认保留控制台（能看到启动日志与报错，不假装无声失败）；
# 正式对外版可在构建前设环境变量 MLA_CONSOLE=0 关闭。
_console = os.environ.get("MLA_CONSOLE", "1") != "0"

a = Analysis(
    [os.path.join(ROOT, "run.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    # 后端为 Python 标准库实现（http.server + sqlite3），零第三方运行时依赖；
    # 以下为标准库动态加载项，显式声明防漏打包。若将来引入 openpyxl 等
    # 第三方库（见 docs/COMPONENTS.md），在此补 hiddenimports 并更新许可声明。
    hiddenimports=["sqlite3", "_sqlite3", "http.server", "json", "zipfile"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 明确排除重型可选组件：它们走“可选外接/首次启动下载”路线，
        # 不进主包（理由见 docs/COMPONENTS.md）。
        "tkinter", "test", "unittest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # onedir：二进制与数据由 COLLECT 统一收集
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX 关闭：压缩易触发杀毒误报，且与代码签名/增量更新相冲突；体积收益不值得。
    upx=False,
    console=_console,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,   # 签名在构建后用 signtool 单独做，见打包说明
    entitlements_file=None,
    icon=icon,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,  # 产物：dist/MultiLineAgent/（Windows 下含 MultiLineAgent.exe）
)
