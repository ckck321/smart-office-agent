#!/usr/bin/env python3
"""一键打包 Windows 便携版 + 源码包（文件名带版本号，写入 ~/workspace/your_files/）。

流程：
1. 从 app/version.py（版本单一来源）同步桌面壳 version.go 与
   versioninfo.json（exe 文件属性：产品名 + 文件/产品版本）。
2. goversioninfo 生成图标+版本资源 syso，交叉编译 WebView2 桌面壳
   智能办公室Agent.exe（Windows amd64 GUI，无黑框）。
3. 组装便携包：根目录只有 exe + 使用说明.txt + _internal/
   （runtime 为 python.org 官方 embeddable Python 固定版本，
   下载后核对 SHA256 才入包，绝不从旧包提取；随包 vendored
   pip wheel 使包内 `python -m pip` 可用；vendor 只带 DeerFlow
   后端白名单文件，docs 只带 md，目标 zip ≤32MB）。
4. 组装源码包；两包做安全扫描、zip 完整性校验；
5. 解压便携包按包内结构启动服务实测 /、/api/version、
   /api/setup/status、主题切换接口，打印大小与 SHA256。

用法：python3 packaging/build_portable.py [--skip-verify]
前置：Go 工具链（PATH 或 ~/workspace/.scratch/go/bin/go）、
goversioninfo（PATH 或 ~/go/bin，缺失时尝试 go install）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.version import APP_NAME, VERSION, VERSION_LABEL  # noqa: E402

YOUR_FILES = Path.home() / "workspace" / "your_files"
PORTABLE_ZIP = YOUR_FILES / f"智能办公室Agent-Windows便携版-{VERSION_LABEL}.zip"
SOURCE_ZIP = YOUR_FILES / f"智能办公室Agent-源码-{VERSION_LABEL}.zip"
PORTABLE_ROOT = "智能办公室Agent-Windows便携版"
SOURCE_ROOT = "智能办公室Agent-源码"
EXE_NAME = "智能办公室Agent.exe"
LAUNCHER = ROOT / "packaging" / "launcher"

# ---- 固定版本 + 官方来源 + SHA256（升级须同步改三处并重新验证） ----
PYTHON_VERSION = "3.12.10"
PYTHON_EMBED_FILE = f"python-{PYTHON_VERSION}-embed-amd64.zip"
PYTHON_EMBED_URL = (f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
                    f"{PYTHON_EMBED_FILE}")
# 官方发布页 MD5 fe8ef205f2e9c3ba44d0cf9954e1abd3 已核对一致，
# 下为同文件 SHA256（2026-12-29 从 python.org 下载实测固定）。
PYTHON_EMBED_SHA256 = ("4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584"
                       "c8099a63025a3c3")
PIP_VERSION = "26.3.1"
PIP_WHEEL_FILE = f"pip-{PIP_VERSION}-py3-none-any.whl"
PIP_WHEEL_URL = ("https://files.pythonhosted.org/packages/81/58/"
                 "267b69da183283de67d6f1567dca30b7725f556a5a96451a096e"
                 f"426097e4/{PIP_WHEEL_FILE}")
PIP_WHEEL_SHA256 = ("5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa"
                    "4accc0d22afb")
# DeerFlow 后端依赖一键准备脚本用（pip --require-hashes 固定）
UV_VERSION = "0.14.0"
UV_WHEEL_SHA256 = ("bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587"
                   "a934f42ecb3")
GOVERSIONINFO_VERSION = "v1.7.0"
# v1.7.0 随包内置纯 Python 轮子（官方 PyPI 固定版本+SHA256 核实）：
# pypdf（BSD-3-Clause）PDF 文本提取不再靠脆弱正则兜底；
# openpyxl+et_xmlfile（MIT）发票台账 XLSX 真产出。
# python-pptx 依赖 lxml/Pillow 二进制轮子体积大，走能力包隔离安装。
BUNDLED_WHEELS = (
    ("pypdf-7.4.2-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/22/9e/"
     "d1dfa9f3fe72390050fff365c34137aab93f9d46771046fdd33ba0281ada/"
     "pypdf-7.4.2-py3-none-any.whl",
     "50c057d2928b337757944aff50d9da4f72666381f9f94f3684f490f1380bd3f7"),
    ("openpyxl-3.1.5-py2.py3-none-any.whl",
     "https://files.pythonhosted.org/packages/c0/da/"
     "977ded879c29cbd04de313843e76868e6e13408a94ed6b987245dc7c8506/"
     "openpyxl-3.1.5-py2.py3-none-any.whl",
     "5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2"),
    ("et_xmlfile-2.0.0-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/c1/8b/"
     "5fe2cc11fee489817272089c4203e679c63b570a5aaeb18d852ae3cbba6a/"
     "et_xmlfile-2.0.0-py3-none-any.whl",
     "7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa"),
)
CACHE_DIR = Path(os.environ.get(
    "MLA_RUNTIME_CACHE",
    str(Path.home() / "workspace" / ".scratch" / "runtime-cache")))
PORTABLE_MAX_BYTES = 32 * 1024 * 1024
MAX_ARCNAME_LEN = 180


def find_tool(name, *fallbacks):
    found = shutil.which(name)
    if found:
        return found
    for fb in fallbacks:
        if Path(fb).expanduser().is_file():
            return str(Path(fb).expanduser())
    return None


def sync_launcher_version():
    """版本源 -> version.go + versioninfo.json（勿手改这两文件）。"""
    (LAUNCHER / "version.go").write_text(
        "package main\n\n"
        "// 由 packaging/build_portable.py 从 app/version.py（版本单一来源）\n"
        "// 同步生成，请勿手改；改版本只改 app/version.py 后重新打包。\n"
        f'const appVersion = "{VERSION}"\n', encoding="utf-8")
    major, minor, patch = (int(p) for p in VERSION.split("."))
    ver = {"Major": major, "Minor": minor, "Patch": patch, "Build": 0}
    info = {
        "FixedFileInfo": {
            "FileVersion": ver, "ProductVersion": dict(ver),
            "FileFlagsMask": "3f", "FileFlags": "00",
            "FileOS": "040004", "FileType": "01", "FileSubType": "00",
        },
        "StringFileInfo": {
            "Comments": "智能办公室 Agent Windows 桌面壳（WebView2 独立窗口）",
            "CompanyName": APP_NAME,
            "FileDescription": APP_NAME,
            "FileVersion": VERSION,
            "InternalName": "智能办公室Agent",
            "LegalCopyright": "",
            "OriginalFilename": EXE_NAME,
            "ProductName": APP_NAME,
            "ProductVersion": VERSION,
        },
        "VarFileInfo": {"Translation": {"LangID": 2052, "CharsetID": 1200}},
        "IconPath": "app.ico",
        "ManifestPath": "",
    }
    (LAUNCHER / "versioninfo.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    print(f"版本同步：{APP_NAME} {VERSION_LABEL} -> version.go/versioninfo.json")


def build_exe(dest: Path):
    go = find_tool("go", "~/workspace/.scratch/go/bin/go")
    if not go:
        raise SystemExit("未找到 Go 工具链，无法编译桌面壳")
    goversioninfo = find_tool("goversioninfo", "~/go/bin/goversioninfo")
    if goversioninfo:
        # 锁版本：已装版本与固定版本不一致则重装固定版，防工具链漂移
        probe = subprocess.run([go, "version", "-m", goversioninfo],
                               capture_output=True, text=True)
        if f"goversioninfo\t{GOVERSIONINFO_VERSION}" not in probe.stdout:
            print(f"goversioninfo 版本非 {GOVERSIONINFO_VERSION}，重装固定版 …")
            goversioninfo = None
    env = dict(os.environ)
    env.setdefault("GOPATH", str(Path.home() / "go"))
    scratch_cache = Path.home() / "workspace" / ".scratch" / "gocache"
    if scratch_cache.is_dir():
        env.setdefault("GOCACHE", str(scratch_cache))
    if not goversioninfo:
        print("未找到 goversioninfo，尝试 go install …")
        subprocess.run(
            [go, "install",
             "github.com/josephspurrier/goversioninfo/cmd/goversioninfo@"
             + GOVERSIONINFO_VERSION],
            check=True, env=env)
        goversioninfo = find_tool("goversioninfo", "~/go/bin/goversioninfo")
        if not goversioninfo:
            raise SystemExit("goversioninfo 安装失败，无法嵌入版本信息")
    subprocess.run([goversioninfo, "-o", "resource_windows_amd64.syso",
                    "versioninfo.json"], cwd=LAUNCHER, check=True, env=env)
    build_env = dict(env, GOOS="windows", GOARCH="amd64", CGO_ENABLED="0")
    subprocess.run([go, "build", "-trimpath",
                    "-ldflags", "-H windowsgui -s -w",
                    "-o", str(dest), "."],
                   cwd=LAUNCHER, check=True, env=build_env)
    data = dest.read_bytes()
    for needle in (APP_NAME, "ProductName", VERSION):
        if needle.encode("utf-16le") not in data:
            raise SystemExit(f"exe 版本资源缺少 {needle}，打包中止")
    print(f"桌面壳编译完成：{dest.name} {len(data)} 字节"
          "（图标+产品名/版本资源已嵌入）")


def ignore_common(_dirpath, names):
    return [n for n in names
            if n in ("__pycache__", ".git") or n.endswith(".pyc")]


# DeerFlow 瘦身白名单：只带后端必需与许可证。前端源码/demo/
# changelog/helm(deploy)/docs/截图/多语言 README/tests 一律不入包
# （旧包 vendor 压缩后约 27MB，瘦身后约 5.3MB）。
VENDOR_KEEP_FILES = (
    "LICENSE", "config.example.yaml", "Makefile", "README.md",
    "extensions_config.example.json",
    "backend/pyproject.toml", "backend/uv.lock",
    "backend/langgraph.json", "backend/Makefile",
    "backend/Dockerfile", "backend/README.md",
)
VENDOR_KEEP_DIRS = ("backend/app", "backend/packages",
                    "skills/public", "scripts", "docker")
VENDOR_SKIP_DIRS = {"__pycache__", "tests", "test", "demo", "examples",
                    "docs", "node_modules", ".git", ".venv"}


def copy_vendor_slim(dest: Path):
    src = ROOT / "vendor" / "deer-flow"
    if not src.is_dir():
        raise SystemExit(f"缺少 DeerFlow vendor 目录：{src}")
    count = 0
    for rel in VENDOR_KEEP_FILES:
        f = src / rel
        if not f.is_file():
            raise SystemExit(f"DeerFlow 必需文件缺失：{rel}，打包中止")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, target)
        count += 1
    for rel_dir in VENDOR_KEEP_DIRS:
        base = src / rel_dir
        if not base.is_dir():
            raise SystemExit(f"DeerFlow 必需目录缺失：{rel_dir}，打包中止")
        for f in sorted(base.rglob("*")):
            if not f.is_file() or f.suffix == ".pyc":
                continue
            if set(f.relative_to(src).parts) & VENDOR_SKIP_DIRS:
                continue
            target = dest / f.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            count += 1
    print(f"DeerFlow 瘦身复制完成：{count} 文件（仅后端+许可证）")
    return count


def copy_docs_md(dest: Path):
    """docs 只带 md 文档，ui-screenshots 等图片不入包（瘦身）。"""
    dest.mkdir(parents=True, exist_ok=True)
    for f in sorted((ROOT / "docs").glob("*.md")):
        shutil.copy2(f, dest / f.name)


def fetch_pinned(url: str, filename: str, sha256: str) -> Path:
    """官方来源固定版本下载 + SHA256 校验（缓存命中也复核哈希）。

    哈希不一致立即中止打包，绝不把未核对的运行时打进包。
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / filename
    if cached.is_file():
        digest = hashlib.sha256(cached.read_bytes()).hexdigest()
        if digest == sha256:
            print(f"运行时缓存命中且 SHA256 校验通过：{filename}")
            return cached
        print(f"运行时缓存哈希不一致，删除并重新下载：{filename}")
        cached.unlink()
    print(f"下载官方固定版本：{url}")
    tmp = CACHE_DIR / (filename + ".tmp")
    with urllib.request.urlopen(url, timeout=180) as resp, \
            open(tmp, "wb") as fh:
        shutil.copyfileobj(resp, fh)
    digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if digest != sha256:
        tmp.unlink(missing_ok=True)
        raise SystemExit(
            f"{filename} SHA256 校验失败：期望 {sha256}，实际 {digest}，"
            "打包中止（来源可能被篡改或版本已变更）")
    tmp.replace(cached)
    print(f"下载完成且 SHA256 校验通过：{filename}")
    return cached


def stage_runtime(internal: Path):
    """官方 embeddable Python + 随包 pip wheel 组装 runtime/。

    embeddable 本身无 pip/ensurepip：把官方 pip wheel 原样放进
    runtime 并写入 python312._pth 的 sys.path，包内
    `python -m pip`（能力包/集成一键安装）即可用，无需改业务代码。
    """
    embed_zip = fetch_pinned(PYTHON_EMBED_URL, PYTHON_EMBED_FILE,
                             PYTHON_EMBED_SHA256)
    pip_wheel = fetch_pinned(PIP_WHEEL_URL, PIP_WHEEL_FILE,
                             PIP_WHEEL_SHA256)
    runtime = internal / "runtime"
    runtime.mkdir(parents=True)
    with zipfile.ZipFile(embed_zip) as z:
        bad = [n for n in z.namelist()
               if n.startswith("/") or ".." in Path(n).parts]
        if bad:
            raise SystemExit(f"embeddable 包内含异常路径：{bad}")
        z.extractall(runtime)
    license_src = runtime / "LICENSE.txt"
    if license_src.is_file():
        license_src.replace(runtime / "Python-LICENSE.txt")
    shutil.copy2(pip_wheel, runtime / PIP_WHEEL_FILE)
    # _pth 决定 embeddable 的 sys.path：标准库 zip + runtime 目录
    # + pip wheel（zipimport）+ Lib/site-packages（预留）。
    # 不启用 import site，保持与用户系统 Python 隔离。
    (runtime / "python312._pth").write_text(
        "python312.zip\n.\n"
        f"{PIP_WHEEL_FILE}\n"
        "Lib\\site-packages\n"
        "\n# Uncomment to run site.main() automatically\n"
        "#import site\n", encoding="utf-8")
    for name in ("python.exe", "pythonw.exe", "python312.dll",
                 "python312.zip", PIP_WHEEL_FILE, "Python-LICENSE.txt"):
        if not (runtime / name).is_file():
            raise SystemExit(f"runtime 组装缺失 {name}，打包中止")
    with zipfile.ZipFile(runtime / PIP_WHEEL_FILE) as z:
        assert "pip/__main__.py" in z.namelist(), "pip wheel 结构异常"
    # 随包内置轮子解压到 Lib/site-packages（_pth 已含该路径）
    site_packages = runtime / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    for filename, url, sha in BUNDLED_WHEELS:
        wheel = fetch_pinned(url, filename, sha)
        with zipfile.ZipFile(wheel) as z:
            bad = [n for n in z.namelist()
                   if n.startswith("/") or ".." in Path(n).parts]
            if bad:
                raise SystemExit(f"{filename} 含异常路径：{bad}")
            z.extractall(site_packages)
    for pkg in ("pypdf", "openpyxl", "et_xmlfile"):
        if not (site_packages / pkg / "__init__.py").is_file():
            raise SystemExit(f"随包内置 {pkg} 组装缺失，打包中止")
    print(f"runtime 组装完成：Python {PYTHON_VERSION} embeddable + "
          f"pip {PIP_VERSION} wheel + 内置 pypdf/openpyxl"
          "（_pth 已注入）")


def usage_text():
    return f"""{APP_NAME} {VERSION_LABEL} — Windows 便携版使用说明
========================================

【升级：小更新不关窗口热升级；知识库不用重新吸收】
软件会自动检查并下载新版，顶部横幅说明更新方式：只改代码/界面
的小更新点「不关窗口热升级」即可（界面自动刷新，失败自动回滚）；
含桌面程序变更的大更新需重开一次，点「立即重启更新」自动完成。
注意：从 v1.6.7 升到 v1.7.0 含桌面程序变更，需重启一次，
之后的小更新可热升级。手动覆盖时按下面顺序，知识库不用重吸收。
程序与数据分离：升级包只含程序，不含你的 data/knowledge 数据库，
覆盖程序不会覆盖已吸收资料。按顺序操作：
1. 先关闭正在运行的软件窗口（或运行 {EXE_NAME} --stop），
   确认窗口已完全关闭——不要在软件运行时覆盖/解压新版。
2. 方式一（覆盖旧文件夹）：把新版完整解压覆盖旧文件夹。
   便携模式的 data/、knowledge/、便携模式.txt 不在升级包内，
   会原样保留；不要手动删除这三项。
   方式二（新文件夹）：把新版解压到与旧版同级的新文件夹后直接
   启动；当前为空时软件会自动检测同级旧便携文件夹并接管旧
   data/knowledge。也可以手动把旧 data/、knowledge/、
   便携模式.txt 拷进新版文件夹，漏拷标记也能自动识别。
   AppData 模式数据在 %APPDATA%\\MultiLineAgent，与程序文件夹
   分离，换新版文件夹直接沿用。
3. 双击新版「{EXE_NAME}」启动。软件先识别旧版本，迁移前自动
   备份 global/各线/知识库数据库与 Key 配置到数据目录
   backups\\pre-migration-*（保留最近 3 份），再增量迁移并校验；
   失败自动回滚并报错。知识库旧索引直接沿用，索引需修复时
   也只用已有分段/库内副本重建，绝不重新扫描吸收源文件。
4. 界面顶部会显示升级迁移进度与结果；确认版本号为
   {VERSION_LABEL}、业务线和知识库数量正常后再使用。

【版本】{APP_NAME} {VERSION_LABEL}。
软件内侧栏底部、设置向导「关于」区、窗口标题均显示版本号；
右键「{EXE_NAME}」→ 属性 → 详细信息可看产品名与文件版本。

【启动】先完整解压到一个文件夹（不要在压缩包里直接双击），
双击「{EXE_NAME}」，会直接弹出独立桌面窗口
（标题「{APP_NAME} {VERSION_LABEL}」，带专属图标），
不打开浏览器、没有黑框。窗口先显示加载页，几秒后自动进入界面。
重复双击只会聚焦已有窗口，不会重复启动。
根目录只有启动程序和本说明，软件文件都在 _internal 文件夹里，
不要改动或删除 _internal 里的文件。

【关闭】直接关掉窗口即可，软件服务会随窗口一起停止。
也可以在命令行运行：{EXE_NAME} --stop

【界面主题】页面右上角有「主题」下拉（在「3D 场景 / 动效」旁，
所有页面都能看到）：点开可选墨夜（默认）/云白/森系/落日/跟随系统，
点选立刻切换并保存，下次打开自动应用。设置向导里的主题卡
与右上角下拉是同一设置，两处状态同步。

【第一次使用：只需完成 2 步】
打开后进入「首次设置向导」，页面顶部有两步引导：
第 1 步 确认本地沙箱：在「沙箱模式」区勾选
  「我已阅读并理解上述风险，确认使用本地沙箱」，点「保存沙箱模式」。
  （本地沙箱无需安装 Docker。）
第 2 步 填写模型 API Key：在「模型配置」区选服务商预设
  （默认 AMD Radeon Cloud，已有账号填 rc- Key 即可；也可换
  DeepSeek 等），填 API Key 和模型名，点「检测并保存到线」。
  Key 只填在软件里，不要发到聊天或别处；检测通过才保存。
两步完成后检测表全部变绿，即可建业务线、自动生成岗位、派任务。

【示例线开关】进「线管理」，顶部有三条示例线（发票台账/电商内容包/
研究报告），每条最右侧有开关：打开即生成示例线，岗位和示例任务
真实落库，线列表与 3D 办公室立刻能看到效果（示例/人工状态如实
标注）；关闭即停用并移除示例线（里面有你加的内容时会先让你确认）。
自建的线在「线列表」右侧也有启停开关，打开运行、关闭停用。
新建线点右上角「＋ 新建线」，走七步向导（目标→输入→流程→护栏→
验收→岗位预览→试运行），每步有好/坏例子与实时质量评分，线建得好
才不跑偏。白话输入可用「白话优化」自动补成专业宪章，优化前后逐项
对照、你确认后才生效。示例线旁有「用此模板建线」，改几个字段即可。

【怎么派活】在 3D 办公室页点右上角「＋ 派活」，或点某个岗位卡上的
「＋ 给该岗位派活」。对话框里：① 选业务线和岗位（或打开「总控自动
拆分」开关由总控拆子任务）；② 写任务目的——可打字，也可点麦克风
语音转文字（窗口支持语音识别时；不支持会如实提示，可用输入法语音）；
把资料拖进对话框上传（文档/表格/图片等，单文件 ≤20MB，存入该线
materials 目录并与任务关联）；可用常用模板一键填充，再选交付物格式、
优先级、截止时间、预算上限、参考链接；③ 点「派活」，任务进入该岗位
队列，3D 气泡与任务时间线立即更新。未填模型 Key 时任务先排队并
如实提示，就绪后在任务列表点「运行」执行。草稿自动保存，关掉重开
还在。任务列表里可取消、转派、打回重做。

【模型池：免费优先】首次设置向导下半部有「模型池」：先填主力 API
（建议 DeepSeek 官方），再按免费额度清单注册各平台官方免费额度
（清单每项有注册网址、步骤、额度与数据政策，含 AMD Radeon Cloud；
点「去注册/登录」打开官网，拿到 Key 后点「填入表单」粘贴即可）。
调用先走免费，额度耗尽/限速自动切换下一家，最后兜底主力；
敏感任务只走主力。免费 Key 必须你自己注册，软件不搜集任何人的 Key。

【技能/MCP 自动安装】默认开启（集成设置里可关）：建线确认能力包后，
工具型技能自动后台安装到隔离目录并样品测试，低风险 MCP 自动安装
连通测试并赋予岗位，你不用手动装；进度在「能力包库/MCP 市场」顶部
与岗位详情查看。中/高权限 MCP（文件系统/Git/GitHub/浏览器）停在
「待确认」，你点「确认权限并安装」才装；重型软件给官方下载引导；
失败会如实报错并给手动命令，可一键卸载。任务执行前技能未就绪
会被拦下说明，不假装可用。

【自学习】线详情有「自学习」页：任务被打回/取消/改派会自动记样本，
你的纠正会沉淀成长期规则；小调整自动应用、大调整等你确认。

【知识库与数据存放】侧栏「知识库」：拖拽/选择文件或文件夹导入
（PDF/Word/Excel/PPT/txt/md/图片），或授权电脑文件夹增量吸收
（默认手动，打开自动开关后才自动搜集）；岗位执行时自动检索并
标注引用，敏感资料标记后不外发免费模型。数据默认随软件走：
不用点任何迁移，数据自动存软件文件夹 data/、知识库存
knowledge/，旧本机数据首次启动自动复制进来（原数据保留）。
放移动硬盘换电脑直接用；升级保留这两个文件夹即可无缝衔接，
不用二次重新吸收。不想随软件走，在知识库页关掉
「数据随软件走（移动硬盘）」开关即可。移动硬盘建议加密。

【软件更新（GitHub）】全自动：启动与每 6 小时后台检查
ckck321/smart-office-agent，有新版自动下载校验，顶部横幅提示。
小更新点「不关窗口热升级」界面自动刷新；含桌面程序变更的点
「立即重启更新」重开一次完成。data/knowledge 保留、不用重吸收。
设置页「关于」可看历史更新成功率。

【快捷键】Ctrl/Cmd+K 全局搜索、D 派活、N 新建线、1/2/3/4 切视图；
顶栏有搜索与通知中心（待审批/打回/超预算汇总）。

【跨线交互开关】进「跨线交互」，每对线一行、右侧有开关，默认
全部关闭（隔离）。需要哪两条线交互就打开那一行：打开后该方向的
任务转交与共享素材直接生效，不再走审批单；关闭即恢复隔离。
发布、付款、对外发送、删除仍走「审批中心」。开关动作会记入
两条线的审计日志，状态重启后保持。

【故障排查】双击没反应/重启电脑后打不开：先再双击一次（已有窗口
会自动唤醒；后台进程无窗口时会弹窗确认结束并重开）。仍不行双击
_internal 里的「一键修复.vbs」（清理残留锁、恢复程序、重建窗口
缓存，不动 data/knowledge）。启动失败弹窗会显示日志路径，日志在
软件文件夹 data\\logs\\launcher.log。反馈时截图弹窗和软件文件夹
（确认 exe、_internal、data、knowledge 是否齐全、盘符是否变化）。
「故障排查-显示日志.bat」会显示日志黑框，平时不要用这个入口。

【数据】默认随软件走：业务线、任务、设置存软件文件夹 data/，
知识库存 knowledge/。关掉开关才存本机 %APPDATA%\\MultiLineAgent。
升级只替换程序，数据无缝衔接；迁移前备份保留最近 3 份。
【卸载】删掉解压出来的整个文件夹即删数据，删除前请确认已备份；
本机模式另删 %APPDATA%\\MultiLineAgent。

【常见问题】
- 双击没反应：确认已完整解压；再双击一次唤醒已有窗口；仍无反应
  用 _internal\\一键修复.vbs，或截图弹窗与软件文件夹反馈。移动硬盘
  盘符变化时快捷方式会失效，直接进软件文件夹双击 exe。
- 端口占用：软件默认用 8765 端口，被其他程序占用时会自动
  换用 8766 起的空闲端口，无需手动处理；若仍启动失败，
  先关掉旧版软件窗口后重试，并查看日志。
- 杀毒/SmartScreen 拦截：本包未做代码签名，Windows 可能
  提示「未知发布者」，确认来源后点「更多信息 → 仍要运行」；
  软件只监听本机 127.0.0.1，不对外开端口。
- 窗口打不开/提示缺 WebView2：独立窗口基于微软 WebView2，
  Windows 11 内置、Windows 10 多随 Edge 安装。若缺失，软件会
  自动改用 Edge 独立窗口打开；也可到微软官网安装
  「Microsoft Edge WebView2 运行时」后重试。
- 填了 Key 检测不通过：核对服务商、模型名、Key 是否复制
  完整、账户余额与网络。

【DeerFlow 执行环境一键准备（如实说明）】
本包已内置 DeerFlow 后端源码（_internal/vendor/deer-flow，
仅后端，前端源码/demo/文档截图已精简出包以控制体积），
向导「DeerFlow 内置代码」应通过。DeerFlow 后端依赖
（FastAPI/LangGraph 等数百 MB）未预装进包——预装会使包
体积远超可接受范围。需要准备后端依赖时，双击
_internal 里的「准备DeerFlow执行环境.bat」：它用包内 pip
按固定版本+哈希安装 uv，再按 vendor 内 uv.lock 把后端依赖
同步到 %APPDATA%\\MultiLineAgent\\deerflow-venv（需联网，
约数百 MB，耗时数分钟）。注意：这只准备后端依赖；
DeerFlow 全栈真实执行还依赖 make/Node.js/pnpm/nginx 与
前端构建（或 Docker 模式），本包未包含前端，Windows 实机
真实执行尚未验证。缺任何前提时软件会明确报错，不假装成功。

【已知限制（如实说明）】
- {EXE_NAME} 为 Go + WebView2 桌面壳，未做代码签名，
  SmartScreen/杀毒可能拦截（见常见问题）；Windows 实机
  窗口效果尚未验证。
- 能力包/集成的一键安装使用包内 pip（已随包内置，
  python -m pip 可用），安装需联网访问 PyPI。

【内置运行时来源】Python {PYTHON_VERSION} Windows embeddable (64-bit)
官方：{PYTHON_EMBED_URL}
SHA256 {PYTHON_EMBED_SHA256}
（打包时从 python.org 下载并核对哈希后入包）
pip {PIP_VERSION} 官方 wheel 随包内置（_internal/runtime/{PIP_WHEEL_FILE}，
SHA256 {PIP_WHEEL_SHA256}），使包内 python -m pip 可用。
Python 许可证见 _internal/runtime/Python-LICENSE.txt；
pip 为 MIT，许可证在 wheel 内，声明见 THIRD_PARTY_NOTICES.md 第 11 节；
pypdf 7.4.2（BSD-3-Clause）与 openpyxl 3.1.5/et_xmlfile 2.0.0（MIT）
随包内置于 runtime/Lib/site-packages，声明见 THIRD_PARTY_NOTICES.md 第 12 节；
DeerFlow 为 MIT，见 _internal/vendor/deer-flow/LICENSE；
桌面壳 go-webview2 为 MIT，见 _internal/THIRD_PARTY_NOTICES.md。
"""


def license_text():
    return f"""{APP_NAME} 桌面软件 — 自有源码版权说明

本包中自有代码（app/、static/ 中除 vendor 子目录外、tests/、
packaging/、run.py 及自有文档）的权利归软件所有者（用户）所有，
未经所有者许可不得复制、分发或商用。

第三方组件适用其自身许可证，见 THIRD_PARTY_NOTICES.md：
- DeerFlow（vendor/deer-flow，便携版内置后端精简版）：MIT License，
  Copyright (c) 2025 Bytedance Ltd. and/or its affiliates；
  Copyright (c) 2025-2026 DeerFlow Authors。全文见
  THIRD_PARTY_NOTICES.md 第 1 节与 vendor/deer-flow/LICENSE。
- Three.js（static/vendor/three.module.min.js）：MIT License，
  许可证全文见 static/vendor/LICENSE-three.txt。
- Python {PYTHON_VERSION} / pip {PIP_VERSION}：见 THIRD_PARTY_NOTICES.md
  第 2、11 节与 runtime/Python-LICENSE.txt。
"""


def vendor_text(portable=True):
    if portable:
        return """# DeerFlow 内置代码说明（后端精简版）

本包内置 DeerFlow 后端源码于 `vendor/deer-flow/`
（上游 https://github.com/bytedance/deer-flow ，
commit `bb78b6d65010565d93c09bc05d86e3e5fdd68116`，MIT 许可证，
全文见 vendor/deer-flow/LICENSE），设置向导「DeerFlow 内置代码」
检测应直接通过。为控制包体积，只保留后端必需文件
（backend/app、backend/packages、skills/public、scripts、docker
配置、config.example.yaml、Makefile、uv.lock 与 LICENSE）；
前端源码、demo、changelog、helm、docs 与截图已精简出包。

已知限制：DeerFlow 后端依赖未预装（数百 MB），可用
`准备DeerFlow执行环境.bat` 一键按 uv.lock 同步到数据目录；
全栈真实执行还依赖 make/Node/pnpm/nginx 与前端构建（或 Docker），
Windows 实机真实执行尚未验证；缺依赖时软件明确报错，不假装成功。
"""
    return """# Vendor 说明

源码包不含 DeerFlow 本体。上游 https://github.com/bytedance/deer-flow ，
所用 commit `bb78b6d65010565d93c09bc05d86e3e5fdd68116`，MIT 许可证。
重新获取：git clone https://github.com/bytedance/deer-flow vendor/deer-flow
后切到上述 commit。Windows 便携版已内置后端精简版（前端/demo/docs
截图精简出包，清单见 packaging/build_portable.py 的 VENDOR_KEEP_*）。
"""


def deerflow_prepare_bat():
    return (
        "@echo off\r\nchcp 65001 >nul\r\n"
        f"title {APP_NAME} {VERSION_LABEL} 准备 DeerFlow 执行环境\r\n"
        'cd /d "%~dp0"\r\n'
        "echo 本脚本只准备 DeerFlow 后端依赖（需联网，约数百 MB，"
        "耗时数分钟）。\r\n"
        "echo 全栈真实执行还依赖 make/Node/pnpm/nginx 与前端构建"
        "（或 Docker），本包未包含前端。\r\n"
        'set "TOOLS=%APPDATA%\\MultiLineAgent\\deerflow-tools"\r\n'
        'set "UV_PROJECT_ENVIRONMENT=%APPDATA%\\MultiLineAgent'
        '\\deerflow-venv"\r\n'
        "echo [1/2] 用包内 pip 按固定版本+哈希安装 uv ...\r\n"
        '"%~dp0runtime\\python.exe" -m pip install --target "%TOOLS%" '
        "--require-hashes "
        f"--hash=sha256:{UV_WHEEL_SHA256} uv=={UV_VERSION} "
        "--disable-pip-version-check --no-input\r\n"
        "if errorlevel 1 (echo uv 安装失败，请检查网络后重试。& pause& exit /b 1)\r\n"
        "echo [2/2] 按 uv.lock 同步 DeerFlow 后端依赖到 "
        "%UV_PROJECT_ENVIRONMENT% ...\r\n"
        'set "PYTHONPATH=%TOOLS%"\r\n'
        'cd /d "%~dp0vendor\\deer-flow\\backend"\r\n'
        '"%~dp0runtime\\python.exe" -m uv sync --locked --no-dev '
        "--python 3.12\r\n"
        "if errorlevel 1 (echo 后端依赖同步失败，把上面的报错截图反馈。"
        "& pause& exit /b 1)\r\n"
        "echo 后端依赖准备完成。回到软件执行任务时，缺其他前提仍会"
        "如实报错。\r\npause\r\n"
    ).encode("utf-8")


def knowledge_readme():
    return ("知识库文件夹\n\n"
            "软件知识库的资料与索引存放在这里，数据默认随软件走。\n"
            "在软件「知识库」页拖拽导入文件，或授权电脑文件夹自动吸收；\n"
            "不用点迁移：数据默认随软件走，整文件夹拷到移动硬盘，\n"
            "换电脑、盘符变化都能继续用。\n"
            "升级新版时保留 data/ 与 knowledge/ 即可无缝衔接，\n"
            "知识库索引直接沿用，不用二次重新吸收。\n"
            "注意：移动硬盘丢了，已保存的 Key 也会一起丢，建议加密。\n")


def stage_portable(stage: Path):
    internal = stage / "_internal"
    internal.mkdir(parents=True)
    stage_runtime(internal)
    (internal / "LICENSE").write_text(license_text(), encoding="utf-8")
    (internal / "VENDOR说明.md").write_text(
        vendor_text(portable=True), encoding="utf-8")
    for name in ("app", "static"):
        shutil.copytree(ROOT / name, internal / name, ignore=ignore_common)
    copy_docs_md(internal / "docs")
    copy_vendor_slim(internal / "vendor" / "deer-flow")
    (internal / "准备DeerFlow执行环境.bat").write_bytes(
        deerflow_prepare_bat())
    for name in ("run.py", "README.md", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, internal / name)
    for name in ("app.ico", "icon-256.png"):
        shutil.copy2(LAUNCHER / name, internal / name)
    # VBS 编码修复（v1.7.0）：旧版 UTF-8 无 BOM 且含中文 exe 名
    # 字面量，WScript 按系统 ANSI(GBK) 解码必然乱码找不到 exe。
    # 改纯 ASCII 脚本（枚举父目录 .exe，不写中文名）+ UTF-16LE BOM。
    def _vbs_bytes(arg):
        script = (
            'Set sh = CreateObject("WScript.Shell")\r\n'
            'Set fso = CreateObject("Scripting.FileSystemObject")\r\n'
            'root = fso.GetParentFolderName('
            'fso.GetParentFolderName(WScript.ScriptFullName))\r\n'
            'exe = ""\r\n'
            'For Each f In fso.GetFolder(root).Files\r\n'
            '  If LCase(fso.GetExtensionName(f.Name)) = "exe" Then '
            'exe = f.Path\r\n'
            'Next\r\n'
            'If exe <> "" Then sh.Run Chr(34) & exe & Chr(34) & '
            f'" {arg}", 0, False\r\n')
        return b"\xff\xfe" + script.encode("utf-16-le")
    (internal / "停止软件.vbs").write_bytes(_vbs_bytes("--stop"))
    (internal / "一键修复.vbs").write_bytes(_vbs_bytes("--repair"))
    (internal / "故障排查-显示日志.bat").write_bytes((
        "@echo off\r\nchcp 65001 >nul\r\n"
        f"title {APP_NAME} {VERSION_LABEL} 故障排查（显示日志）\r\n"
        'cd /d "%~dp0"\r\nset MLA_HTTP_LOG=stderr\r\n'
        f"echo 这是故障排查入口，会显示日志黑框，平时请双击根目录「{EXE_NAME}」。\r\n"
        "echo 浏览器打开 http://127.0.0.1:8765 ，关闭此窗口即停止。\r\n"
        "echo 注意：此入口无启动器秘密（开发模式），仅供排查，"
        "用完立即关闭，不要转发端口。\r\n"
        '"%~dp0runtime\\python.exe" "%~dp0run.py" --port 8765\r\n'
        "echo.\r\necho 软件已停止。把上面的报错截图保存下来反馈。\r\npause\r\n"
    ).encode("utf-8"))
    build_exe(stage / EXE_NAME)
    (stage / "knowledge").mkdir()
    (stage / "knowledge" / "知识库说明.txt").write_text(
        knowledge_readme(), encoding="utf-8")
    (stage / "使用说明.txt").write_text(usage_text(), encoding="utf-8")


def stage_source(stage: Path):
    stage.mkdir(parents=True)
    (stage / "LICENSE").write_text(license_text(), encoding="utf-8")
    (stage / "VENDOR说明.md").write_text(
        vendor_text(portable=False), encoding="utf-8")
    (stage / "运行说明.md").write_text(
        f"# 运行说明\n\n{APP_NAME} {VERSION_LABEL} 源码运行需 "
        "Python 3.12+：`python3 run.py --port 8765`，浏览器打开 "
        "http://127.0.0.1:8765 。\nWindows 用户请用便携版：完整解压后"
        f"双击「{EXE_NAME}」，无需装 Python/Docker；升级时先关旧版"
        "窗口再覆盖/换包。\n首次使用完成向导两步：确认本地沙箱、"
        "填写模型 API Key。\n打包：`python3 packaging/build_portable.py`"
        "（官方运行时固定版本+SHA256 校验、vendor 瘦身、随包 pip）。\n",
        encoding="utf-8")
    for name in ("app", "static", "packaging", "tests"):
        shutil.copytree(ROOT / name, stage / name, ignore=ignore_common)
    copy_docs_md(stage / "docs")
    for name in ("run.py", "README.md", "THIRD_PARTY_NOTICES.md",
                 "progress.md"):
        shutil.copy2(ROOT / name, stage / name)
    (stage / "knowledge").mkdir(exist_ok=True)
    (stage / "knowledge" / "知识库说明.txt").write_text(
        knowledge_readme(), encoding="utf-8")


SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{20,}")


def security_scan(stage: Path, label: str):
    problems = []
    for p in stage.rglob("*"):
        rel = p.relative_to(stage).as_posix()
        if p.is_dir():
            if p.name in ("__pycache__", "data") and "vendor" not in rel:
                problems.append(f"不应打包的目录：{rel}")
            continue
        if p.suffix in (".db", ".sqlite", ".sqlite3", ".log", ".pyc"):
            problems.append(f"不应打包的文件：{rel}")
        if p.name == ".env":
            problems.append(f"不应打包的 .env：{rel}")
        if p.name == "config.yaml" and "vendor" not in rel:
            problems.append(f"不应打包的 config.yaml：{rel}")
        # 瘦身红线：vendor 前端/demo/changelog/helm/docs、截图、
        # node_modules/.venv 不得回潮入包
        parts = set(Path(rel).parts)
        if "ui-screenshots" in parts or "node_modules" in parts \
                or ".venv" in parts:
            problems.append(f"瘦身违规路径：{rel}")
        if "vendor/deer-flow/" in rel and parts & {
                "frontend", "demo", "deploy", "helm"}:
            problems.append(f"vendor 瘦身违规路径：{rel}")
        if Path(rel).name.startswith("CHANGELOG"):
            problems.append(f"changelog 不应入包：{rel}")
        # 自有代码/文档密钥形态扫描（vendor/runtime 为上游文件，不扫）
        if "vendor/" not in rel and "runtime/" not in rel \
                and p.suffix in (".py", ".js", ".html", ".md", ".txt",
                                 ".json", ".go", ".iss", ".spec"):
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in SECRET_RE.finditer(text):
                # 测试夹具假 Key（sk-test-… 等）不是真密钥，放行
                if re.search(r"test|fake|example|dummy|invalid",
                             m.group(0), re.I):
                    continue
                problems.append(f"疑似密钥形态文本：{rel}")
                break
    if problems:
        raise SystemExit(f"{label} 安全扫描未通过：\n" + "\n".join(problems))
    print(f"{label} 安全扫描通过（无 data/数据库/.env/config.yaml/Key/日志）")


def make_zip(stage: Path, out: Path, arc_root: str):
    tmp_out = out.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=9) as z:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                arc = (Path(arc_root) / p.relative_to(stage)).as_posix()
                if len(arc) > MAX_ARCNAME_LEN:
                    raise SystemExit(
                        f"包内路径过长（{len(arc)}>{MAX_ARCNAME_LEN}，"
                        f"Windows 解压易失败）：{arc}")
                z.write(p, arc)
    with zipfile.ZipFile(tmp_out) as z:
        bad = z.testzip()
        count = len(z.namelist())
    if bad:
        tmp_out.unlink(missing_ok=True)
        raise SystemExit(f"{out.name} zip 完整性校验失败：{bad}")
    tmp_out.replace(out)
    data = out.read_bytes()
    print(f"{out.name}：{len(data)} 字节，{count} 文件，"
          f"SHA256 {hashlib.sha256(data).hexdigest()}")
    return len(data), count


def verify_portable():
    """解压便携包按包内结构启动服务，实测版本/主题接口。"""
    with tempfile.TemporaryDirectory(prefix="mla-verify-") as td:
        with zipfile.ZipFile(PORTABLE_ZIP) as z:
            z.extractall(td)
        root = Path(td) / PORTABLE_ROOT
        listing = sorted(p.name for p in root.iterdir())
        assert listing == sorted([EXE_NAME, "使用说明.txt", "_internal", "knowledge"]), \
            f"根目录不干净：{listing}"
        usage = (root / "使用说明.txt").read_text(encoding="utf-8")
        assert VERSION_LABEL in usage and "右上角" in usage
        assert "不关窗口热升级" in usage and "需重启一次" in usage, \
            "使用说明缺热升级/重启一次如实文案"
        assert "先关闭正在运行的软件窗口" in usage, \
            "使用说明缺手动覆盖硬步骤"
        assert "准备DeerFlow执行环境.bat" in usage
        internal = root / "_internal"
        # 瘦身断言：vendor 仅后端、docs 无截图、许可证保留
        names = [str(q.relative_to(root)) for q in root.rglob("*")]
        joined = "\n".join(names)
        for banned in ("vendor/deer-flow/frontend", "ui-screenshots",
                       "CHANGELOG", "vendor/deer-flow/deploy"):
            assert banned not in joined, f"瘦身违规：{banned} 仍在包内"
        assert (internal / "vendor/deer-flow/LICENSE").is_file()
        assert (internal / "vendor/deer-flow/backend/packages").is_dir()
        assert (internal / "准备DeerFlow执行环境.bat").is_file()
        # 随包 pip 断言：wheel 哈希固定、_pth 注入、zipimport 可运行
        runtime = internal / "runtime"
        wheel = runtime / PIP_WHEEL_FILE
        assert wheel.is_file(), "包内缺 pip wheel"
        assert hashlib.sha256(wheel.read_bytes()).hexdigest() \
            == PIP_WHEEL_SHA256, "包内 pip wheel 哈希与固定值不一致"
        pth = (runtime / "python312._pth").read_text(encoding="utf-8")
        assert PIP_WHEEL_FILE in pth, "python312._pth 未注入 pip wheel"
        env = dict(os.environ, PYTHONPATH=str(wheel))
        probe = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True, text=True, env=env, timeout=60)
        assert probe.returncode == 0 and f"pip {PIP_VERSION}" in \
            probe.stdout, f"包内 pip 不可用：{probe.stdout} {probe.stderr}"
        print(f"随包 pip 验证通过：python -m pip --version -> "
              f"{probe.stdout.strip()}")
        data_dir = Path(td) / "data"
        boot_env = dict(os.environ,
                        MLA_BOOT_SECRET="verify-secret-0123456789",
                        MLA_BOOTSTRAP_CODE="verify-code-0123456789")
        proc = subprocess.Popen(
            [sys.executable, "run.py", "--port", "8899",
             "--data-dir", str(data_dir)],
            cwd=internal, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, env=boot_env)
        try:
            base = "http://127.0.0.1:8899"
            version = None
            for _ in range(60):
                try:
                    with urllib.request.urlopen(base + "/api/version",
                                                timeout=2) as r:
                        version = json.loads(r.read().decode())
                    break
                except Exception:
                    time.sleep(0.3)
            assert version and version["version"] == VERSION, version

            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            opener = urllib.request.build_opener(NoRedirect)
            # 未认证首页不得注入令牌（启动器秘密模式）
            with urllib.request.urlopen(base + "/", timeout=5) as r:
                anon_html = r.read().decode()
            assert not re.search(
                r'name="mla-token" content="[^"]+"', anon_html), \
                "未认证首页泄露了本地令牌"
            # 一次性引导码换会话 cookie，复用必须 403
            try:
                opener.open(base + "/api/auth/bootstrap"
                            "?code=verify-code-0123456789", timeout=5)
                raise AssertionError("引导码应返回 302")
            except urllib.error.HTTPError as e:
                assert e.code == 302, e.code
                cookie = e.headers.get("Set-Cookie", "")
                assert "mla_session=" in cookie and "HttpOnly" in cookie
                session = cookie.split(";")[0]
            try:
                opener.open(base + "/api/auth/bootstrap"
                            "?code=verify-code-0123456789", timeout=5)
                raise AssertionError("引导码复用应被拒绝")
            except urllib.error.HTTPError as e:
                assert e.code == 403, e.code
            # 带会话 cookie 的首页注入令牌
            req = urllib.request.Request(base + "/",
                                         headers={"Cookie": session})
            with urllib.request.urlopen(req, timeout=5) as r:
                html = r.read().decode()
                assert "no-store" in (r.headers.get("Cache-Control") or "")
            assert 'id="theme-switcher-btn"' in html
            assert f"data-app-version>{VERSION_LABEL}<" in html
            token = re.search(r'name="mla-token" content="([^"]+)"',
                              html).group(1)
            # 静态资源 ETag + gzip + 304 再验证
            req = urllib.request.Request(
                base + "/static/app.js",
                headers={"Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=5) as r:
                etag = r.headers.get("ETag")
                assert etag, "静态资源缺 ETag"
                assert r.headers.get("Content-Encoding") == "gzip"
                import gzip as gzip_mod
                assert gzip_mod.decompress(r.read())
            req = urllib.request.Request(
                base + "/static/app.js",
                headers={"If-None-Match": etag})
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("ETag 命中应返回 304")
            except urllib.error.HTTPError as e:
                assert e.code == 304, e.code
            print("秘密/引导码/静态缓存验证通过：未认证无令牌、"
                  "引导码单次换会话、ETag+gzip+304")
            req = urllib.request.Request(
                base + "/api/setup/theme",
                data=json.dumps({"theme": "forest"}).encode(),
                method="PUT",
                headers={"Content-Type": "application/json",
                         "X-MLA-Token": token})
            with urllib.request.urlopen(req, timeout=5) as r:
                assert json.loads(r.read().decode())["theme"] == "forest"
            req = urllib.request.Request(
                base + "/api/setup/status",
                headers={"X-MLA-Token": token})
            with urllib.request.urlopen(req, timeout=5) as r:
                status = json.loads(r.read().decode())
            assert status["version"] == VERSION_LABEL
            assert status["theme"]["theme"] == "forest"
            vendor_check = next(c for c in status["checks"]
                                if c["id"] == "deerflow_vendor")
            assert vendor_check["ok"], vendor_check
            print("包结构启动验证通过：/ 200、/api/version "
                  f"{VERSION_LABEL}、主题切换落库、setup/status 同步")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-verify", action="store_true",
                        help="跳过解压启动验证")
    args = parser.parse_args()
    YOUR_FILES.mkdir(parents=True, exist_ok=True)
    sync_launcher_version()
    with tempfile.TemporaryDirectory(prefix="mla-stage-") as td:
        portable_stage = Path(td) / PORTABLE_ROOT
        stage_portable(portable_stage)
        security_scan(portable_stage, "便携包")
        print("便携包根目录：",
              sorted(p.name for p in portable_stage.iterdir()))
        size, _count = make_zip(portable_stage, PORTABLE_ZIP,
                                PORTABLE_ROOT)
        if size > PORTABLE_MAX_BYTES:
            raise SystemExit(
                f"便携包 {size} 字节超过瘦身目标 "
                f"{PORTABLE_MAX_BYTES}（32MB），打包中止")
        source_stage = Path(td) / SOURCE_ROOT
        stage_source(source_stage)
        security_scan(source_stage, "源码包")
        make_zip(source_stage, SOURCE_ZIP, SOURCE_ROOT)
    if not args.skip_verify:
        verify_portable()
    print(f"打包完成：{APP_NAME} {VERSION_LABEL}")


if __name__ == "__main__":
    main()
