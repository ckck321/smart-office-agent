"""开源模块集成（v1.3.0）：SKILL.md 互通 / MCP 市场 / LiteLLM 可选后端 /
Mem0 可选记忆 / OpenHands 可选编码执行器 / 本地模型检测。

原则（与全软件一致）：
- clean-room：只对齐公开格式标准（Agent Skills SKILL.md、MCP Registry
  server.json），不复制任何外部技能/服务器的内容进包。
- 可选模块默认关（Mem0/OpenHands/LiteLLM 后端），检测不到就如实报
  「未安装/不可用」并给官方引导，绝不假装可用、不降级冒充。
- 一切安装动作先明示来源/许可证/权限风险，用户确认后才执行，
  且装到 data/ 下隔离目录，不污染系统环境。
- 模型路由的免费优先/敏感只走主力硬规则不因换后端而改变：
  LiteLLM 只替换单次调用的传输层，候选顺序与敏感过滤仍由
  model_pool 决定。
"""
from __future__ import annotations

import importlib.util
import json
import queue
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import capabilities as cap_mod
from . import security as security_mod
from . import model_pool as pool_mod
from .errors import ValidationError

VERIFIED = "2026-12-29"
REGISTRY_BASE = "https://registry.modelcontextprotocol.io"
_lock = threading.Lock()

DEFAULT_SETTINGS = {
    "skill_md": True,          # SKILL.md 导入/导出
    "mcp_market": True,        # MCP 市场（精选目录 + 官方 Registry）
    "router_backend": "builtin",  # builtin | litellm
    "mem0": False,             # Mem0 记忆后端（默认关）
    "openhands": False,        # OpenHands 编码执行器（默认关）
    "local_models": True,      # Ollama/Jan 本地模型检测
    "auto_install": True,      # 岗位技能/MCP 自动安装（默认开）
}


# ---------- 状态存储 ----------
def _state_path(root):
    return Path(root) / "integrations.json"


def _load(root):
    # 损坏 JSON 隔离备份（.corrupt-*）后按空状态处理，不覆盖原文件
    data = security_mod.load_json_file(_state_path(root), None)
    if not isinstance(data, dict):
        data = {}
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(data.get("settings"), dict):
        settings.update(data["settings"])
    data["settings"] = settings
    data.setdefault("mcp_installed", {})
    data.setdefault("mcp_assignments", {})
    data.setdefault("module_installs", {})
    data.setdefault("mcp_registry_cache", {})
    return data


def _save(root, data):
    security_mod.atomic_write_json(_state_path(root), data)


def settings(root):
    return dict(_load(root)["settings"])


def save_settings(root, body):
    body = body or {}
    with _lock:
        data = _load(root)
        for key in ("skill_md", "mcp_market", "mem0", "openhands",
                    "local_models", "auto_install"):
            if key in body:
                if not isinstance(body[key], bool):
                    raise ValidationError(f"{key} 必须是 true/false")
                data["settings"][key] = body[key]
        if "router_backend" in body:
            backend = str(body["router_backend"])
            if backend not in ("builtin", "litellm"):
                raise ValidationError("router_backend 只能是 builtin/litellm")
            if backend == "litellm" and not litellm_status(root)["installed"]:
                raise ValidationError(
                    "LiteLLM 未安装，不能切为路由后端（不假装可用）。"
                    "请先在集成设置页确认安装，或保持自研路由。")
            data["settings"]["router_backend"] = backend
        _save(root, data)
    return status(root)


# ---------- 通用检测/隔离安装 ----------
def _isolated_dir(root, module):
    return Path(root) / "integration_env" / module


def _module_present(root, module, import_name):
    """系统环境或本软件隔离目录里能 import 才算已安装。"""
    if importlib.util.find_spec(import_name) is not None:
        return "system"
    env = _isolated_dir(root, module)
    if env.exists() and any(env.glob(f"{import_name}*")):
        return "isolated"
    return ""


def _pip_install_isolated(root, module, packages, timeout=900):
    if not packages or not all("==" in str(x) for x in packages):
        return {"ok": False,
                "message": "目录未指定固定版本，已拒绝安装（防供应链漂移）"}
    if not security_mod.is_safe_path_segment(module):
        return {"ok": False, "message": f"模块 id 不合法：{module}"}
    target = _isolated_dir(root, module)
    if target.is_symlink() or target.parent.is_symlink():
        return {"ok": False, "message": "隔离目录含符号链接，已拒绝安装"}
    target.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "install", "--target", str(target),
           "--disable-pip-version-check", "--no-input", *packages]
    try:
        r = security_mod.run_command(
            cmd, timeout=timeout,
            env=security_mod.minimal_env(
                {"PYTHONNOUSERSITE": "1",
                 "PIP_DISABLE_PIP_VERSION_CHECK": "1"}))
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "message": f"安装失败：{e}"}
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-600:]
        return {"ok": False,
                "message": f"安装失败（pip 退出码 {r.returncode}）：{tail}"}
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    return {"ok": True, "size_bytes": size,
            "message": f"已安装到隔离目录 {target}（约 {size/1048576:.0f} MB）"}


def _import_from(root, module, import_name):
    """从系统或隔离目录导入模块；失败抛 ImportError。"""
    import importlib
    env = str(_isolated_dir(root, module))
    added = False
    if Path(env).exists() and env not in sys.path:
        sys.path.insert(0, env)
        added = True
    try:
        return importlib.import_module(import_name)
    finally:
        if added:
            try:
                sys.path.remove(env)
            except ValueError:
                pass


MODULE_INFO = {
    "litellm": {
        "name": "LiteLLM 模型路由后端（可选）",
        "license": "MIT（核心库）；enterprise 目录与 litellm[proxy] 含商业许可包，本软件只装核心库、不用 proxy/enterprise",
        "source_url": "https://github.com/BerriAI/litellm",
        "packages": ["litellm==1.65.0"],
        "import_name": "litellm",
        "risk": "依赖较多（openai/httpx/tiktoken/tokenizers 等），隔离目录约数百 MB 级；只替换单次调用传输层，免费优先/敏感只走主力仍由本软件控制",
        "guide": "pip install litellm（只装 MIT 核心库，不要装 litellm[proxy]，那会拉入商业许可的 litellm-enterprise）",
    },
    "mem0": {
        "name": "Mem0 长期记忆后端（可选）",
        "license": "Apache-2.0",
        "source_url": "https://github.com/mem0ai/mem0",
        "packages": ["mem0ai==0.1.100"],
        "import_name": "mem0",
        "risk": "记忆抽取需调用模型（走模型池主力）并需要向量存储；数据目录在本机 data/mem0，不上传 Mem0 云端",
        "guide": "pip install mem0ai",
    },
    "openhands": {
        "name": "OpenHands 编码执行器（可选）",
        "license": "MIT",
        "source_url": "https://github.com/All-Hands-AI/OpenHands",
        "packages": ["openhands-ai==0.38.0"],
        "import_name": "openhands",
        "risk": "依赖极多（80+ 包）、要求 Python 3.12/3.13；其沙箱执行通常需要 Docker。执行一律走本软件审批+本线目录限制",
        "guide": "官方推荐 uvx --python 3.12 --from openhands-ai openhands，或 pip install openhands-ai",
    },
}


def module_status(root, module):
    info = MODULE_INFO[module]
    where = _module_present(root, module, info["import_name"])
    cmd = shutil.which("openhands") if module == "openhands" else None
    installed = bool(where or cmd)
    version = ""
    if installed and where:
        try:
            mod = _import_from(root, module, info["import_name"])
            version = str(getattr(mod, "__version__", "") or "")
        except Exception:
            version = ""
            installed = bool(cmd)
    return {
        "module": module, "name": info["name"], "license": info["license"],
        "source_url": info["source_url"], "risk": info["risk"],
        "guide": info["guide"], "installed": installed,
        "where": where or ("command" if cmd else ""),
        "version": version,
        "status_label": ("已安装" + (f" v{version}" if version else "")
                         if installed else "未安装"),
    }


def install_module(root, module, confirm=False):
    if module not in MODULE_INFO:
        raise ValidationError(f"未知集成模块：{module}")
    info = MODULE_INFO[module]
    st = module_status(root, module)
    if st["installed"]:
        return {"ok": True, "status": "installed",
                "message": f"{info['name']} 已安装，无需重复安装",
                "module_status": st}
    if confirm is not True:
        return {"ok": False, "status": "needs_confirm",
                "message": (f"将从 PyPI 安装 {', '.join(info['packages'])}"
                            f"（许可证 {info['license']}，来源 "
                            f"{info['source_url']}）到本机隔离目录。"
                            f"风险：{info['risk']}。确认后安装。")}
    r = _pip_install_isolated(root, module, info["packages"])
    if not r["ok"]:
        return {"ok": False, "status": "failed", "message": r["message"],
                "module_status": module_status(root, module)}
    with _lock:
        data = _load(root)
        data["module_installs"][module] = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "size_bytes": r.get("size_bytes", 0)}
        _save(root, data)
    st = module_status(root, module)
    ok = st["installed"]
    return {"ok": ok, "status": "installed" if ok else "failed",
            "message": r["message"] + ("" if ok else
                                       "；但导入检测未通过，如实报未就绪"),
            "module_status": st}


# ---------- 1. SKILL.md 导入/导出（Agent Skills 标准） ----------
_SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_RISK_PATTERNS = [
    (r"curl[^\n]*\|\s*(sh|bash)", "含 curl 管道执行 shell 的指令"),
    (r"wget[^\n]*\|\s*(sh|bash)", "含 wget 管道执行 shell 的指令"),
    (r"rm\s+-rf\s+[/~]", "含删除根目录/家目录的指令"),
    (r"powershell|Invoke-Expression|iex\s*\(", "含 PowerShell 远程执行指令"),
    (r"ignore\s+(all\s+)?(previous|prior)\s+instructions",
     "含「忽略先前指令」类提示注入文本"),
    (r"(api[_-]?key|password|secret|token)[^\n]{0,40}(send|upload|post|exfil|发到|上传)",
     "疑似要求外发密钥/凭据"),
    (r"chmod\s+\+x[^\n]*&&", "含下载后赋权执行的指令链"),
    (r"base64\s+-d[^\n]*\|\s*(sh|bash)", "含 base64 解码后执行的指令"),
]


def _yaml_quote(text):
    return json.dumps(str(text), ensure_ascii=False)


def export_skill_md(root, pack_id):
    """能力包 → 标准 SKILL.md（frontmatter name/description + 正文）。"""
    pack = cap_mod.get_pack(root, pack_id)
    name = pack["id"].lower()
    name = re.sub(r"[^a-z0-9-]+", "-", name).strip("-")
    name = re.sub(r"-{2,}", "-", name)[:64].strip("-") or "capability-pack"
    desc = (f"{pack['solves']}。适用岗位：{'、'.join(pack['roles'])}。"
            f"触发词：{pack['keywords']}")[:1024]
    five = pack.get("skill_five") or {}
    lines = [
        "---",
        f"name: {name}",
        f"description: {_yaml_quote(desc)}",
        f"license: {_yaml_quote(pack['license'])}",
        "metadata:",
        f"  source: {_yaml_quote('smart-office-agent')}",
        f"  pack-id: {_yaml_quote(pack['id'])}",
        f"  category: {_yaml_quote(pack['category'])}",
        "---",
        "",
        f"# {pack['name']}",
        "",
        pack["solves"],
        "",
        f"- 来源：{pack['source_url']}",
        f"- 许可证：{pack['license']}",
        f"- 安装：{pack['install']}（{pack['size']}）",
        f"- 风险：{pack['risk']}",
    ]
    sections = [("专业知识", "professional_knowledge"),
                ("工具技能", "tool_skills"),
                ("交付模板", "deliverable_template"),
                ("质量清单", "quality_checklist"),
                ("防坑要点", "pitfalls")]
    for title, key in sections:
        items = five.get(key) or []
        if items:
            lines += ["", f"## {title}", ""]
            lines += [f"- {x}" for x in items]
    if pack.get("skill_body"):
        lines += ["", "## 原始技能正文", "", pack["skill_body"]]
    lines += ["", "## 执行约束", "",
              "- 涉及发布、付款、对外发送、删除的动作停下等待人工审批。",
              "- 未真实安装/连通的工具不得声称已使用。", ""]
    return {"filename": f"{name}/SKILL.md", "name": name,
            "content": "\n".join(lines)}


def _parse_frontmatter(content):
    text = (content or "").lstrip("\ufeff")
    if not text.startswith("---"):
        raise ValidationError("SKILL.md 必须以 --- frontmatter 开头")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, re.S)
    if not m:
        raise ValidationError("SKILL.md frontmatter 未闭合（缺第二个 ---）")
    fm_text, body = m.group(1), m.group(2)
    fm, meta, in_meta = {}, {}, False
    for raw in fm_text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indented = raw[:1] in (" ", "\t")
        if ":" not in raw:
            raise ValidationError(f"frontmatter 行无法解析：{raw.strip()[:80]}")
        key, _, value = raw.strip().partition(":")
        value = value.strip()
        if value[:1] in ("\"", "'") and len(value) >= 2:
            try:
                value = json.loads(value) if value[0] == '"' else value[1:-1]
            except ValueError:
                value = value.strip("\"'")
        if indented and in_meta:
            meta[key.strip()] = value
            continue
        in_meta = key.strip() == "metadata"
        if not in_meta:
            fm[key.strip()] = value
    fm["metadata"] = meta
    return fm, body.strip()


def scan_skill_risks(body):
    warnings = []
    for pattern, label in _RISK_PATTERNS:
        if re.search(pattern, body or "", re.I):
            warnings.append(label)
    if re.search(r"<script|javascript:", body or "", re.I):
        warnings.append("含脚本/伪协议文本，导入后仅作知识文本、不会执行")
    return warnings


def import_skill_md(root, content, confirm=False):
    """导入外部 SKILL.md 为知识型能力包：校验标准字段 + 风险扫描。

    clean-room：正文是用户自己提供的文件内容，原样存为该包的技能
    正文供岗位参考；软件不从任何外部技能库抓取/复制内容。
    """
    if not settings(root)["skill_md"]:
        raise ValidationError("SKILL.md 互通已在集成设置中关闭")
    if not content or len(content) > 200_000:
        raise ValidationError("SKILL.md 内容为空或过大（上限 200KB）")
    fm, body = _parse_frontmatter(content)
    name = str(fm.get("name") or "").strip()
    desc = str(fm.get("description") or "").strip()
    if not _SKILL_NAME_RE.match(name) or len(name) > 64:
        raise ValidationError(
            "name 不符合 Agent Skills 标准：1-64 字符小写字母/数字/单连字符")
    if "anthropic" in name or "claude" in name:
        raise ValidationError("name 含保留词 anthropic/claude，标准不允许")
    if not desc or len(desc) > 1024:
        raise ValidationError("description 必填且不超过 1024 字符")
    if "<" in name or "<" in desc:
        raise ValidationError("name/description 不得含 XML 标签")
    if not body:
        raise ValidationError("SKILL.md 正文不能为空")
    warnings = scan_skill_risks(body)
    if warnings and confirm is not True:
        return {"ok": False, "status": "needs_confirm",
                "warnings": warnings,
                "message": "风险扫描发现：" + "；".join(warnings) +
                           "。导入后仅作为岗位知识文本注入，不会自动执行"
                           "其中指令；确认无误后再导入。"}
    pack_id = f"skill-{name}"[:80]
    if any(p["id"] == pack_id for p in cap_mod.all_packs(root)):
        raise ValidationError(f"能力包 {pack_id} 已存在")
    license_ = str(fm.get("license") or
                   "未声明（导入文件未写 license，商用/分发前须核查）")
    pack = cap_mod._p(
        pack_id, name, "software", "knowledge", desc[:500], ["制作"],
        "用户导入的 SKILL.md（本地文件）", license_,
        "内置即用（知识型）", "—",
        "外部技能文本未经本软件审核，执行其中指令前须人工判断；"
        + ("风险扫描：" + "；".join(warnings) if warnings else "风险扫描无命中"),
        f"{name} {desc[:120]}",
        ["按技能正文步骤执行，危险动作走审批"],
        ["按技能正文定义的交付物"],
        ["许可证核查", "危险指令人工复核"])
    pack["builtin"] = False
    pack["skill_body"] = body[:60000]
    pack["skill_name"] = name
    state = cap_mod._load(root)
    state["custom"].append(pack)
    cap_mod._save(root, state)
    return {"ok": True, "status": "imported", "warnings": warnings,
            "pack": {k: pack[k] for k in ("id", "name", "license", "solves")},
            "message": f"已导入为能力包 {pack_id}，可在能力包库赋予岗位"}


# ---------- 2. MCP 市场（精选目录 + 官方 Registry） ----------
# 精选目录：离线可用。只登记公开元数据（包名/许可证/权限说明），
# 不打包任何 MCP 服务器代码；安装时从 npm/PyPI 官方源下载到隔离目录。
def _mcp(id, name, desc, registry_type, identifier, version, license_,
         permissions, risk_level, env=None, args_hint="", source="",
         category="通用", keywords="", roles=None):
    return {
        "id": id, "name": name, "title": name, "description": desc,
        "version": version, "license": license_,
        "permissions": permissions, "risk_level": risk_level,
        "repository_url": source,
        "packages": [{
            "registryType": registry_type, "identifier": identifier,
            "version": version,
            "runtimeHint": "npx" if registry_type == "npm" else "uvx",
            "transport": {"type": "stdio"},
            "environmentVariables": env or [],
        }],
        "args_hint": args_hint, "curated": True, "verified_at": VERIFIED,
        "category": category, "keywords": keywords,
        "roles": roles or ["制作"],
    }


MCP_CURATED = [
    _mcp("io.modelcontextprotocol/filesystem", "Filesystem 文件系统",
         "在授权目录内读写文件（官方参考服务器）", "npm",
         "@modelcontextprotocol/server-filesystem", "2025.3.28", "MIT",
         "读写你指定的目录（安装/赋予时限定路径）", "high",
         args_hint="启动参数填允许访问的目录，如 D:\\公司资料",
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("io.modelcontextprotocol/git", "Git 仓库",
         "读取/操作本地 Git 仓库：状态、日志、diff、提交", "pypi",
         "mcp-server-git", "2025.2.3", "MIT",
         "读写指定仓库目录，可执行 git 提交", "high",
         args_hint="启动参数 --repository <仓库路径>",
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("io.modelcontextprotocol/fetch", "Fetch 网页抓取",
         "抓取网页转 Markdown 供模型阅读", "pypi",
         "mcp-server-fetch", "2025.4.7", "MIT",
         "访问互联网任意 URL（只读抓取）", "medium",
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("io.modelcontextprotocol/memory", "Memory 知识图谱记忆",
         "本地知识图谱式长期记忆（实体/关系）", "npm",
         "@modelcontextprotocol/server-memory", "2025.4.25", "MIT",
         "读写本地记忆文件", "low",
         env=[{"name": "MEMORY_FILE_PATH", "description": "记忆文件路径",
               "isRequired": False, "isSecret": False}],
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("io.modelcontextprotocol/sequential-thinking",
         "Sequential Thinking 分步思考",
         "结构化分步推理工具，无外部访问", "npm",
         "@modelcontextprotocol/server-sequential-thinking", "2025.4.25", "MIT",
         "无文件/网络访问", "low",
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("io.modelcontextprotocol/time", "Time 时间时区",
         "当前时间与时区换算", "pypi", "mcp-server-time", "2025.4.7", "MIT",
         "无文件/网络访问", "low",
         source="https://github.com/modelcontextprotocol/servers"),
    _mcp("com.microsoft/playwright", "Playwright 浏览器自动化",
         "驱动浏览器打开页面、点击、填表、截图（微软官方）", "npm",
         "@playwright/mcp", "0.0.29", "Apache-2.0",
         "控制浏览器访问网站，可登录/提交表单——高风险，须审批边界",
         "high",
         source="https://github.com/microsoft/playwright-mcp"),
    _mcp("io.github.github/github-mcp-server", "GitHub 官方 MCP",
         "GitHub 仓库/Issue/PR 操作（官方，远程或 Docker 部署为主）",
         "npm", "@modelcontextprotocol/server-github", "2025.4.8", "MIT",
         "用你的 GitHub Token 操作仓库", "high",
         env=[{"name": "GITHUB_PERSONAL_ACCESS_TOKEN",
               "description": "GitHub 个人访问令牌",
               "isRequired": True, "isSecret": True}],
         source="https://github.com/github/github-mcp-server"),
]

_BASE_MCP_META = {
    "io.modelcontextprotocol/filesystem": ("通用办公", "文件 资料 文档 目录", ["制作"]),
    "io.modelcontextprotocol/git": ("开发工具", "git 代码 仓库 版本", ["制作"]),
    "io.modelcontextprotocol/fetch": ("搜索研究", "网页 抓取 调研 资料", ["研究"]),
    "io.modelcontextprotocol/memory": ("通用办公", "记忆 知识库 长期", ["总控"]),
    "io.modelcontextprotocol/sequential-thinking": ("通用办公", "思考 推理 规划", ["总控"]),
    "io.modelcontextprotocol/time": ("通用办公", "时间 时区 日历 日程", ["行政"]),
    "com.microsoft/playwright": ("浏览器自动化", "浏览器 网页操作 填表 截图", ["制作"]),
    "io.github.github/github-mcp-server": ("开发工具", "github 仓库 issue pr 开源", ["制作"]),
}
for _srv in MCP_CURATED:
    _cat, _kw, _roles = _BASE_MCP_META.get(_srv["id"], ("通用", "", ["制作"]))
    _srv.update(category=_cat, keywords=_kw, roles=_roles)
del _srv, _cat, _kw, _roles

# 扩充目录：核实过的优秀 MCP，见 mcp_extra.py（版本全部锁定）
from .mcp_extra import (MCP_EXTRA as _MCP_EXTRA,
                        MCP_VERSIONS as _MCP_VERSIONS,
                        MCP_LAUNCH_ARGS as _MCP_LAUNCH_ARGS,
                        MCP_EXECUTABLES as _MCP_EXECUTABLES)
_EXTRA_ENV = {
    # Supabase 安全参数 --project-ref 需用户填项目 ref（非密钥）
    "com.supabase/mcp-server": [
        {"name": "SUPABASE_PROJECT_REF",
         "description": "Supabase 项目 ref（项目设置里查看，限定只能访问该项目）",
         "isRequired": True, "isSecret": False}],
    # Kubernetes 默认只暴露只读工具（真下发默认值，不只是文案）
    "io.github/flux159.mcp-server-kubernetes": [
        {"name": "ALLOW_ONLY_READONLY_TOOLS",
         "description": "只暴露只读工具（默认 true）",
         "isRequired": False, "isSecret": False, "default": "true"}],
}
for _row in _MCP_EXTRA:
    _srv = _mcp(
        _row[0], _row[1], _row[2], _row[3], _row[4],
        _MCP_VERSIONS.get(_row[0], ""), _row[5],
        _row[7], _row[6],
        env=[{"name": n, "description": d, "isRequired": req,
              "isSecret": sec} for n, d, req, sec in _row[8]]
            + _EXTRA_ENV.get(_row[0], []),
        args_hint=_row[9], source=_row[10], category=_row[11],
        keywords=_row[12], roles=_row[13])
    if _row[0] in _MCP_LAUNCH_ARGS:
        _srv["packages"][0]["launch_args"] = list(
            _MCP_LAUNCH_ARGS[_row[0]])
    if _row[0] in _MCP_EXECUTABLES:
        _srv["packages"][0]["executable"] = _MCP_EXECUTABLES[_row[0]]
    MCP_CURATED.append(_srv)
del _row, _MCP_EXTRA, _srv

MCP_CATEGORIES = sorted({s["category"] for s in MCP_CURATED})

_RISK_LABEL = {"low": "低", "medium": "中", "high": "高"}


def _mcp_public(root, server, source_label):
    data = _load(root)
    rec = data["mcp_installed"].get(server["id"])
    out = dict(server)
    out["source_label"] = source_label
    out["risk_label"] = _RISK_LABEL.get(server.get("risk_level", ""), "未知")
    out["installed"] = bool(rec)
    out["install_status"] = (rec or {}).get("status_label", "未安装")
    out["assigned"] = [
        {"line_id": lid, "role": a["role"]}
        for lid, lst in data["mcp_assignments"].items()
        for a in lst if a["server_id"] == server["id"]]
    return out


def _normalize_registry_server(raw):
    """官方 Registry server.json → 本软件统一结构（兼容包装/裸结构）。"""
    srv = raw.get("server") if isinstance(raw, dict) else None
    if not isinstance(srv, dict):
        srv = raw if isinstance(raw, dict) else {}
    repo = srv.get("repository") or {}
    packages = srv.get("packages") or []
    env_names = []
    for p in packages:
        for e in p.get("environmentVariables") or []:
            env_names.append(e.get("name", ""))
    perms = []
    for p in packages:
        perms.append(f"{p.get('registryType', '?')} 包 "
                     f"{p.get('identifier', '?')}"
                     f"@{p.get('version', 'latest')}，以 "
                     f"{p.get('runtimeHint') or '默认运行时'} 在本机执行")
    if env_names:
        perms.append("需要环境变量：" + "、".join(x for x in env_names if x))
    if srv.get("remotes"):
        perms.append("含远程服务地址：" + "、".join(
            str(r.get("url", "")) for r in srv["remotes"] if isinstance(r, dict)))
    return {
        "id": srv.get("name", ""), "name": srv.get("name", ""),
        "title": srv.get("title") or srv.get("name", ""),
        "description": srv.get("description", ""),
        "version": srv.get("version", ""),
        "license": "见仓库（Registry 元数据不含许可证，安装前须到仓库核查）",
        "permissions": "；".join(perms) or "未声明",
        "risk_level": "medium",
        "repository_url": repo.get("url", "") or srv.get("websiteUrl", ""),
        "packages": packages, "remotes": srv.get("remotes") or [],
        "curated": False, "verified_at": VERIFIED,
    }


def _registry_fetch(query, timeout=12):
    params = {"version": "latest", "limit": "30"}
    if query:
        params["search"] = query
    url = (f"{REGISTRY_BASE}/v0.1/servers?"
           + urllib.parse.urlencode(params))
    req = urllib.request.Request(
        url, headers={"User-Agent": "SmartOfficeAgent/1.3",
                      "Accept": "application/json"})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(req, timeout=timeout) as resp:
        payload = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))
    rows = payload.get("servers") or payload.get("items") or []
    return [_normalize_registry_server(r) for r in rows
            if isinstance(r, dict)]


def mcp_search(root, query="", online=True, fetcher=None):
    """精选目录（离线）+ 官方 Registry 在线搜索；在线失败如实标注。"""
    if not settings(root)["mcp_market"]:
        raise ValidationError("MCP 市场已在集成设置中关闭")
    q = (query or "").strip().lower()
    curated = [s for s in MCP_CURATED
               if not q or q in (s["name"] + s["description"] + s["id"]
                                 + s.get("category", "")
                                 + s.get("keywords", "")
                                 + " ".join(s.get("roles", []))).lower()]
    out = [_mcp_public(root, s, "精选目录（离线可用）") for s in curated]
    online_note = "未联网（只显示精选目录）"
    if online:
        try:
            rows = (fetcher or _registry_fetch)(query)
            # 服务端目录缓存：install_mcp 只认精选目录或这里缓存的
            # Registry 条目，客户端自带 server 描述一律不信任
            with _lock:
                data = _load(root)
                cache = data.setdefault("mcp_registry_cache", {})
                for s in rows:
                    if s.get("id") and _valid_mcp_id(s["id"]):
                        cache[s["id"]] = {
                            "server": s,
                            "fetched_at": time.strftime(
                                "%Y-%m-%dT%H:%M:%S")}
                _save(root, data)
            seen = {s["id"] for s in out}
            for s in rows:
                if s["id"] and s["id"] not in seen:
                    out.append(_mcp_public(
                        root, s, "官方 MCP Registry（在线）"))
                    seen.add(s["id"])
            online_note = (f"已连接官方 MCP Registry"
                           f"（{REGISTRY_BASE}/v0.1，预览版接口）")
        except Exception as e:  # 离线/超时：精选目录兜底，如实说明
            online_note = (f"官方 Registry 连接失败（{type(e).__name__}），"
                           "已用精选目录兜底；联网后可搜索全量")
    return {"servers": out, "total": len(out), "online_note": online_note,
            "registry_url": REGISTRY_BASE}


_IDENTIFIER_RE = re.compile(r"^(@[a-z0-9][\w.-]*/)?[a-zA-Z0-9][\w.-]*$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][\w.+-]*$")


def _mcp_package(server):
    for p in server.get("packages") or []:
        if p.get("registryType") in ("npm", "pypi"):
            return p
    return None


_MCP_ID_RE = re.compile(
    r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)+$")


def _valid_mcp_id(server_id):
    sid = str(server_id or "")
    return bool(_MCP_ID_RE.match(sid)) and ".." not in sid


def catalog_server(root, server_id):
    """服务端目录条目：精选目录优先，其次 Registry 搜索缓存
    （24 小时内）。客户端传入的 server 描述不作为安装依据。"""
    if not _valid_mcp_id(server_id):
        raise ValidationError(
            f"MCP 服务器 id 不合法（拒绝路径穿越等）：{str(server_id)[:80]}")
    for srv in MCP_CURATED:
        if srv["id"] == server_id:
            pkg = _mcp_package(srv) or {}
            if str(pkg.get("version") or "") not in ("", "latest"):
                return dict(srv)
            # 精选条目未固定版本：只接受 Registry 搜索缓存里的
            # 固定版本条目，绝不按 latest 安装（防供应链漂移）
            entry = (_load(root).get("mcp_registry_cache") or {}).get(
                server_id)
            if isinstance(entry, dict) and isinstance(
                    entry.get("server"), dict):
                cached_pkg = _mcp_package(entry["server"]) or {}
                if str(cached_pkg.get("version") or "") not in (
                        "", "latest"):
                    return dict(entry["server"])
            raise ValidationError(
                "该精选 MCP 条目尚未固定版本，已拒绝按 latest 安装；"
                "请先在 MCP 市场搜索刷新到官方 Registry 的固定版本"
                "条目后再安装")
    entry = (_load(root).get("mcp_registry_cache") or {}).get(server_id)
    if isinstance(entry, dict) and isinstance(entry.get("server"), dict):
        try:
            fetched = time.mktime(time.strptime(
                entry.get("fetched_at", ""), "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, OverflowError):
            fetched = 0
        if time.time() - fetched <= 24 * 3600:
            return dict(entry["server"])
        raise ValidationError(
            "该 MCP 条目的目录缓存已过期，请先在 MCP 市场重新搜索后再安装")
    raise ValidationError(
        "该 MCP 服务器不在服务端目录中，已拒绝安装："
        "请先在 MCP 市场搜索（精选目录/官方 Registry）后从结果安装，"
        "不能直接提交自定义服务器描述安装")


def mcp_launch_command(server, env_values=None):
    """由 server.json 包信息生成启动命令（不经 shell，参数逐项校验）。

    v1.7.0：安全启动参数（launch_args，如 MongoDB --readOnly、
    Supabase --read-only）真下发到命令；包名与可执行名不一致时
    显式指定入口；{env:NAME} 占位用已保存 env 替换，缺失拒绝。
    """
    pkg = _mcp_package(server)
    if not pkg:
        raise ValidationError(
            "该服务器没有 npm/pypi 本地包（可能只有远程/Docker 部署），"
            "本软件暂不支持一键安装，请按仓库官方说明部署")
    ident = str(pkg.get("identifier") or "")
    version = str(pkg.get("version") or "")
    if not _IDENTIFIER_RE.match(ident) or ".." in ident:
        raise ValidationError(f"包名不合法，拒绝安装：{ident[:80]}")
    if not version or version == "latest":
        raise ValidationError(
            "目录条目未指定固定版本，已拒绝安装（防供应链漂移）；"
            "请等目录更新到固定版本后再装")
    if not _VERSION_RE.match(version):
        raise ValidationError(f"版本号不合法，拒绝安装：{version[:40]}")
    args = []
    for a in pkg.get("packageArguments") or []:
        if not isinstance(a, dict):
            continue
        value = a.get("value") or a.get("default") or ""
        if a.get("isRequired") and not value:
            raise ValidationError(
                f"该服务器需要启动参数 {a.get('name') or a.get('valueHint') or ''}"
                "，请先在仓库说明确认后再安装")
        if value:
            if a.get("type") == "named" and a.get("name"):
                args.append(str(a["name"]))
            args.append(str(value))
    env_values = env_values or {}
    for raw in pkg.get("launch_args") or []:
        arg = str(raw)
        m = re.fullmatch(r"(.+)=\{env:([A-Z0-9_]+)\}", arg)
        if m:
            value = str(env_values.get(m.group(2)) or "")
            if not value:
                raise ValidationError(
                    f"缺少必填参数 {m.group(2)}，请在安装时填写后重试")
            arg = f"{m.group(1)}={value}"
        args.append(arg)
    if any(not re.match(r"^[A-Za-z0-9_@%+=:,./\\-]+$", x)
           or len(x) > 500 for x in args):
        raise ValidationError("启动参数含不允许的字符，拒绝安装")
    executable = str(pkg.get("executable") or "")
    if executable and not re.match(r"^[A-Za-z0-9][\w.-]*$", executable):
        raise ValidationError(f"可执行名不合法，拒绝安装：{executable[:40]}")
    if pkg["registryType"] == "npm":
        spec = f"{ident}@{version}"
        if executable:
            return ["npx", "-y", "--package", spec, executable,
                    *args], spec
        return ["npx", "-y", spec, *args], spec
    spec = f"{ident}=={version}"
    if executable and executable != ident:
        return ["uvx", "--from", spec, executable, *args], spec
    return ["uvx", spec, *args], spec


def _verify_installed_artifact(target, pkg, version):
    """安装成功判定：隔离目录里真有固定版本包才算装好。

    旧版只看 pip/npm 退出码，装错/装空也报已安装。npm 查
    node_modules/<包>/package.json 版本；pypi 查 dist-info 版本。
    返回 (ok, 说明)。"""
    target = Path(target)
    ident = str(pkg.get("identifier") or "")
    if pkg.get("registryType") == "npm":
        pj = target / "node_modules" / ident / "package.json"
        if not pj.is_file():
            return False, f"隔离目录里没找到 {ident}，安装未真正完成"
        try:
            got = str(json.loads(pj.read_text(
                encoding="utf-8", errors="ignore")).get("version") or "")
        except (OSError, ValueError):
            return False, "已装包的 package.json 损坏，安装未真正完成"
        if got != version:
            return False, f"已装版本 {got or '未知'} 与锁定版本 {version} 不一致"
        return True, f"已核对隔离目录包版本 {ident}@{got}"
    norm = re.sub(r"[-_.]+", "-", ident).lower()
    for info in target.glob("*.dist-info"):
        name = re.sub(r"[-_.]+", "-",
                      info.name.rsplit("-", 2)[0]).lower() \
            if info.name.count("-") >= 2 else ""
        meta = info / "METADATA"
        got_name = got_version = ""
        if meta.is_file():
            for line in meta.read_text(
                    encoding="utf-8", errors="ignore").splitlines()[:40]:
                if line.lower().startswith("name:"):
                    got_name = line.split(":", 1)[1].strip()
                elif line.lower().startswith("version:"):
                    got_version = line.split(":", 1)[1].strip()
        if re.sub(r"[-_.]+", "-", got_name).lower() == norm:
            if got_version != version:
                return False, (f"已装版本 {got_version or '未知'} 与"
                               f"锁定版本 {version} 不一致")
            return True, f"已核对隔离目录包版本 {ident}=={got_version}"
    return False, f"隔离目录里没找到 {ident} 的 dist-info，安装未真正完成"


def install_mcp(root, server, confirm=False, env_values=None):
    """一键安装到隔离环境：只接受服务端目录条目（精选/Registry 缓存）。

    客户端传来的 server 描述只取 id，其余字段（包名/版本/命令/
    权限）全部以服务端目录为准，防伪造条目装任意包。
    安装前明示命令/来源/许可证/权限；env 只接受目录声明的变量名。
    """
    server_id = server.get("id") if isinstance(server, dict) else server
    if not server_id:
        raise ValidationError("缺少 MCP 服务器 id")
    server = catalog_server(root, str(server_id))
    # AGPL/GPL 类 MCP 不自动安装：手动安装也须明示许可证义务
    license_text = str(server.get("license") or "")
    command, spec = mcp_launch_command(server, env_values or {})
    pkg = _mcp_package(server)
    env_defs = pkg.get("environmentVariables") or []
    env_values = env_values or {}
    if not isinstance(env_values, dict):
        raise ValidationError("env 必须是对象")
    declared = {e["name"] for e in env_defs if isinstance(e, dict)}
    unknown_env = set(env_values) - declared
    if unknown_env:
        raise ValidationError(
            "env 含目录未声明的变量，已拒绝："
            + "、".join(sorted(str(k) for k in unknown_env)))
    for k, v in env_values.items():
        if not isinstance(v, str) or len(v) > 4000:
            raise ValidationError(f"env.{k} 必须是文本（最多 4000 字）")
    missing_env = [e["name"] for e in env_defs
                   if e.get("isRequired") and not env_values.get(e["name"])
                   and not e.get("default")]
    source = ("npm 官方源 registry.npmjs.org" if pkg["registryType"] == "npm"
              else "PyPI 官方源 pypi.org")
    if confirm is not True:
        return {"ok": False, "status": "needs_confirm",
                "message": (f"将从 {source} 下载固定版本 {spec} 到本机隔离目录，"
                            f"启动命令：{' '.join(command)}。许可证："
                            f"{server.get('license', '见仓库')}。权限："
                            f"{server.get('permissions', '未声明')}。"
                            "MCP 服务器会在本机以你的用户权限运行，"
                            "只装你信任来源的服务器。确认后安装。"),
                "command": command, "missing_env": missing_env}
    if missing_env:
        return {"ok": False, "status": "needs_env",
                "message": "缺少必填环境变量：" + "、".join(missing_env) +
                           "（密钥只存本机，不外发）",
                "missing_env": missing_env}
    safe_id = server["id"].replace("/", "__")
    if not security_mod.is_safe_path_segment(safe_id):
        raise ValidationError(f"MCP 服务器 id 不合法：{server['id']}")
    target = Path(root) / "mcp_env" / safe_id
    if target.is_symlink() or target.parent.is_symlink():
        raise ValidationError("MCP 隔离目录含符号链接，已拒绝安装")
    target.mkdir(parents=True, exist_ok=True)
    env = security_mod.minimal_env(
        {"PYTHONNOUSERSITE": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
         "NPM_CONFIG_CACHE": str(target / ".npm-cache"),
         "UV_CACHE_DIR": str(target / ".uv-cache")})
    if pkg["registryType"] == "npm":
        npm = shutil.which("npm")
        if not npm:
            return {"ok": False, "status": "guide",
                    "message": "本机未检测到 Node.js/npm，无法安装 npm 类"
                               " MCP 服务器。请先到 nodejs.org 安装 LTS 版，"
                               "再回来一键安装（未假装已装）。"}
        cmd = [npm, "install", "--prefix", str(target), "--no-audit",
               "--no-fund", "--ignore-scripts", spec]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "--target",
               str(target), "--disable-pip-version-check", "--no-input",
               spec]
    try:
        r = security_mod.run_command(cmd, timeout=600, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "status": "failed", "message": f"安装失败：{e}"}
    if r.returncode != 0:
        return {"ok": False, "status": "failed",
                "message": "安装失败（退出码 "
                           f"{r.returncode}）：{(r.stderr or r.stdout or '')[-500:]}"}
    verified, verify_note = _verify_installed_artifact(
        target, pkg, str(pkg.get("version") or ""))
    if not verified:
        return {"ok": False, "status": "failed",
                "message": f"安装未通过核对：{verify_note}。"
                           "未标记为已安装，请重试或检查网络/包源。"}
    env_store = {e["name"]: str(env_values.get(e["name"])
                                or e.get("default") or "")
                 for e in env_defs if env_values.get(e["name"])
                 or e.get("default")}
    with _lock:
        data = _load(root)
        data["mcp_installed"][server["id"]] = {
            "server": {k: server.get(k) for k in
                       ("id", "name", "title", "description", "version",
                        "license", "permissions", "risk_level",
                        "repository_url", "packages", "curated")},
            "command": command, "spec": spec, "env": env_store,
            "env_dir": str(target),
            "status_label": "已安装（待连通测试）",
            "verified_artifact": verify_note,
            "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        _save(root, data)
    return {"ok": True, "status": "installed", "command": command,
            "message": f"已安装固定版本 {spec} 到隔离目录 {target}"
                       f"（{verify_note}）；可点「连通测试」真实启动"
                       "并握手验证，验证通过才算可用，再赋予岗位"}


def _validated_installed_command(root, server_id, rec):
    """已装记录的启动命令必须与服务端目录当前条目生成的命令一致，
    状态文件被篡改成任意命令时拒绝 probe/赋予。"""
    server = catalog_server(root, server_id)
    expected, spec = mcp_launch_command(server, rec.get("env") or {})
    if list(rec.get("command") or []) != expected:
        raise ValidationError(
            "已安装记录的启动命令与服务端目录不一致（可能被篡改），"
            "已拒绝执行；请卸载后从 MCP 市场重新安装")
    return expected, spec, server


def probe_mcp(root, server_id, timeout=20):
    """真实启动已装 MCP 服务器，走 stdio JSON-RPC initialize+tools/list。

    最小环境（不继承启动器秘密/其它 Key，只给目录声明的 env）；
    超时杀整棵进程树；读行带截止时间，服务器沉默不挂死。
    """
    if not _valid_mcp_id(server_id):
        raise ValidationError(f"MCP 服务器 id 不合法：{str(server_id)[:80]}")
    data = _load(root)
    rec = data["mcp_installed"].get(server_id)
    if not rec:
        raise ValidationError("该 MCP 服务器尚未安装")
    command, _spec, _server = _validated_installed_command(
        root, server_id, rec)
    exe = shutil.which(command[0])
    if not exe:
        return {"ok": False,
                "message": f"启动命令 {command[0]} 不在本机 PATH，"
                           "请先安装对应运行时（Node.js 或 uv）"}
    env_dir = Path(rec.get("env_dir") or "")
    mcp_root = (Path(root) / "mcp_env").resolve()
    if mcp_root not in env_dir.resolve().parents or env_dir.is_symlink():
        raise ValidationError("MCP 隔离目录路径异常，已拒绝启动")
    declared = {e["name"] for e in
                (_mcp_package(_server).get("environmentVariables") or [])
                if isinstance(e, dict)}
    env = security_mod.minimal_env({
        **{k: v for k, v in (rec.get("env") or {}).items()
           if k in declared},
        "NPM_CONFIG_CACHE": str(env_dir / ".npm-cache"),
        "UV_CACHE_DIR": str(env_dir / ".uv-cache"),
        "PYTHONNOUSERSITE": "1"})
    proc = None
    try:
        proc = subprocess.Popen(
            [exe, *command[1:]], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env, cwd=str(env_dir),
            **security_mod.popen_kwargs())
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "smart-office-agent",
                                       "version": "1.3.0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
             "params": {}},
        ]
        for req in requests:
            proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        lines = queue.Queue()

        def _reader():
            try:
                for line in proc.stdout:
                    lines.put(line)
            except Exception:  # noqa: BLE001
                pass
            lines.put(None)

        threading.Thread(target=_reader, daemon=True).start()
        tools, server_info = [], {}
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                line = lines.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                break
            if line is None:
                break
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == 1:
                server_info = (msg.get("result") or {}).get("serverInfo") or {}
            if msg.get("id") == 2:
                tools = [t.get("name", "") for t in
                         (msg.get("result") or {}).get("tools") or []]
                break
        if tools or server_info:
            with _lock:
                data = _load(root)
                rec = data["mcp_installed"].get(server_id)
                if rec is not None:
                    rec["status_label"] = "已安装并连通 ✓"
                    rec["probe_ok"] = True
                    rec["probed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                    rec["tools"] = tools[:50]
                    _save(root, data)
            return {"ok": True, "server_info": server_info, "tools": tools,
                    "message": f"连通成功：服务器 {server_info.get('name', '')} "
                               f"{server_info.get('version', '')}，"
                               f"工具 {len(tools)} 个：{'、'.join(tools[:12])}"}
        security_mod.kill_process_tree(proc, timeout=3)
        err = ""
        try:
            err = (proc.stderr.read() or "")[-400:]
        except Exception:  # noqa: BLE001
            pass
        with _lock:
            data = _load(root)
            rec = data["mcp_installed"].get(server_id)
            if rec is not None:
                rec["status_label"] = "已安装，连通测试未通过"
                rec["probe_ok"] = False
                _save(root, data)
        return {"ok": False,
                "message": f"未收到 MCP 握手响应（超时或服务器退出）。{err}"}
    except OSError as e:
        return {"ok": False, "message": f"启动失败：{e}"}
    finally:
        if proc is not None:
            security_mod.kill_process_tree(proc, timeout=3)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except Exception:  # noqa: BLE001
                    pass


def assign_mcp(store, server_id, line_id, role_name=""):
    """把已装 MCP 服务器赋予岗位，注入执行上下文（命令+权限+工具）。

    指定岗位不存在直接报错（不静默赋给第一个岗位）。
    """
    from . import tasks as tasks_mod
    if not _valid_mcp_id(server_id):
        raise ValidationError(f"MCP 服务器 id 不合法：{str(server_id)[:80]}")
    data = _load(store.root)
    rec = data["mcp_installed"].get(server_id)
    if not rec:
        raise ValidationError("该 MCP 服务器尚未安装，先安装再赋予岗位")
    _validated_installed_command(store.root, server_id, rec)
    store.require_line(line_id)
    roles = tasks_mod.list_roles(store, line_id)
    if role_name:
        target = tasks_mod.find_role(store, line_id, role_name)
        if target is None:
            names = "、".join(r["name"] for r in roles)
            raise ValidationError(
                f"本线没有岗位「{role_name}」，MCP 赋予已拒绝；"
                f"现有岗位：{names or '（无）'}")
        target = next(r for r in roles if r["id"] == target["id"])
    else:
        target = roles[0] if roles else None
    if target is None:
        raise ValidationError("该线还没有岗位")
    srv = rec["server"]
    cp = target.get("capability_pack") or {}
    servers = cp.setdefault("mcp_servers", [])
    if not any(s.get("id") == server_id for s in servers):
        servers.append({
            "id": server_id, "name": srv.get("title") or srv.get("name"),
            "description": srv.get("description", ""),
            "command": rec["command"],
            "env_names": sorted((rec.get("env") or {}).keys()),
            "permissions": srv.get("permissions", ""),
            "license": srv.get("license", ""),
            "install_status": rec.get("status_label", "已安装"),
        })
    tools = cp.setdefault("tools", [])
    label = f"MCP:{srv.get('title') or server_id}"
    if label not in tools:
        tools.append(label)
    target["capability_pack"] = cp
    tasks_mod.save_roles(store, line_id, roles)
    with _lock:
        data = _load(store.root)
        lst = data["mcp_assignments"].setdefault(line_id, [])
        entry = {"server_id": server_id, "role": target["name"]}
        if entry not in lst:
            lst.append(entry)
        _save(store.root, data)
    return {"assigned": [{"server_id": server_id, "role": target["name"]}],
            "message": f"已赋予岗位「{target['name']}」；执行时注册到 "
                       "DeerFlow extensions_config（本线独立配置，"
                       "密钥经环境变量注入不写明文），岗位提示词同时"
                       "注入权限边界"}


def mcp_registrations_for_line(store, line_id):
    """本线已赋予岗位的 MCP 注册清单（供 DeerFlow extensions_config）。

    只含已安装且命令与目录一致的服务器；env 值供启动器注入进程
    环境，配置文件里只写 $变量引用。未连通测试的也如实标注。
    """
    from . import tasks as tasks_mod
    data = _load(store.root)
    out, seen = [], set()
    for role in tasks_mod.list_roles(store, line_id):
        cp = role.get("capability_pack") or {}
        for srv in cp.get("mcp_servers") or []:
            sid = srv.get("id") if isinstance(srv, dict) else None
            if not sid or sid in seen:
                continue
            rec = data["mcp_installed"].get(sid)
            if not rec:
                continue
            try:
                command, _spec, server = _validated_installed_command(
                    store.root, sid, rec)
            except ValidationError:
                continue
            seen.add(sid)
            out.append({
                "id": sid,
                "name": (rec.get("server") or {}).get("title")
                        or sid,
                "command": command,
                "env": dict(rec.get("env") or {}),
                "probe_ok": bool(rec.get("probe_ok")),
                "status_label": rec.get("status_label", ""),
                "permissions": server.get("permissions", ""),
            })
    return out


# ---------- 3. LiteLLM 可选路由后端 ----------
def litellm_status(root):
    st = module_status(root, "litellm")
    st["backend"] = settings(root)["router_backend"]
    st["active"] = st["backend"] == "litellm" and st["installed"]
    st["note"] = ("当前走 LiteLLM 传输层（候选顺序/敏感过滤仍由本软件控制）"
                  if st["active"] else
                  "当前走自研路由（零依赖）；LiteLLM 为可选后端，"
                  "评估见 docs/LITELLM-EVALUATION.md")
    return st


def litellm_transport(root):
    """返回与 model_pool transport 同签名的调用函数；未装返回 None。"""
    if not module_status(root, "litellm")["installed"]:
        return None

    def transport(entry, payload):
        check = security_mod.validate_model_url(
            entry["base_url"], allow_local=bool(entry.get("allow_local")))
        if not check["ok"]:
            raise ConnectionError(check["detail"])
        litellm = _import_from(root, "litellm", "litellm")
        try:
            resp = litellm.completion(
                model=f"openai/{payload['model']}",
                messages=payload["messages"],
                api_base=entry["base_url"], api_key=entry["api_key"],
                temperature=payload.get("temperature", 0.2), timeout=30)
        except Exception as e:  # 映射回状态码语义供 model_pool 切换逻辑
            text = f"{type(e).__name__}: {e}".lower()
            for code, keys in ((429, ("429", "rate limit", "rate_limit")),
                               (402, ("402", "insufficient", "balance")),
                               (401, ("401", "unauthorized", "invalid api")),
                               (404, ("404", "not found"))):
                if any(k in text for k in keys):
                    return code, {"error": str(e)[:200]}
            raise ConnectionError(type(e).__name__) from None
        body = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
        return 200, body

    return transport


def chat_transport(root):
    """按设置返回传输层：litellm 已装且已选才用，否则自研（None）。"""
    if settings(root)["router_backend"] == "litellm":
        return litellm_transport(root)
    return None


# ---------- 4. Mem0 可选记忆后端 ----------
def mem0_status(root):
    st = module_status(root, "mem0")
    st["enabled"] = settings(root)["mem0"]
    st["data_dir"] = str(Path(root) / "mem0")
    st["ready"] = bool(st["enabled"] and st["installed"])
    st["note"] = ("已启用：记忆数据存本机 data/mem0，抽取走模型池主力"
                  if st["ready"] else
                  "默认关。启用需先安装 mem0ai；未装/未启用时软件"
                  "不使用 Mem0，也不假装有长期记忆")
    return st


def _mem0_namespace(line_id):
    """Mem0 按线命名空间隔离：每线独立 user_id + 独立数据目录，
    A 线记忆绝不召回到 B 线。无 line_id 直接拒绝（不再用全局 office）。"""
    if not line_id or not security_mod.is_safe_path_segment(line_id):
        raise ValidationError(
            "Mem0 记忆必须指定 line_id 按线隔离，不能使用全局命名空间")
    return f"line:{line_id}"


def _mem0_memory(root, line_id, factory=None):
    """构造本地 Mem0 Memory：向量库与历史都落本机 data/mem0/<线id>。"""
    namespace = _mem0_namespace(line_id)
    if factory is not None:
        return factory()
    mem0 = _import_from(root, "mem0", "mem0")
    main = pool_mod.select_entry(root, sensitive=True)
    if not main:
        raise ValidationError(
            "Mem0 记忆抽取需要模型池主力 API（敏感只走主力），请先填主力")
    check = security_mod.validate_model_url(
        main["base_url"], allow_local=bool(main.get("allow_local")))
    if not check["ok"]:
        raise ValidationError(check["detail"])
    data_dir = Path(root) / "mem0" / str(line_id)
    if data_dir.is_symlink() or data_dir.parent.is_symlink():
        raise ValidationError("Mem0 数据目录含符号链接，已拒绝")
    data_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "llm": {"provider": "openai",
                "config": {"model": main["model"],
                           "api_key": main["api_key"],
                           "openai_base_url": main["base_url"]}},
        "vector_store": {"provider": "qdrant",
                         "config": {"path": str(data_dir / "qdrant"),
                                    "on_disk": True,
                                    "collection_name": namespace.replace(
                                        ":", "_")}},
        "history_db_path": str(data_dir / "history.db"),
    }
    os.environ.setdefault("MEM0_TELEMETRY", "false")
    return mem0.Memory.from_config(config)


def mem0_add(root, text, line_id=None, factory=None, user_id=None):
    st = mem0_status(root)
    if not st["ready"] and factory is None:
        raise ValidationError("Mem0 未启用或未安装：" + st["note"])
    if not str(text or "").strip():
        raise ValidationError("记忆内容不能为空")
    namespace = _mem0_namespace(line_id)
    memory = _mem0_memory(root, line_id, factory=factory)
    result = memory.add(str(text)[:4000], user_id=namespace)
    return {"ok": True, "result": str(result)[:1000],
            "namespace": namespace,
            "message": f"已写入本线 Mem0 记忆（data/mem0/{line_id}，"
                       "与其它线隔离）"}


def mem0_search(root, query, line_id=None, factory=None, user_id=None):
    st = mem0_status(root)
    if not st["ready"] and factory is None:
        raise ValidationError("Mem0 未启用或未安装：" + st["note"])
    namespace = _mem0_namespace(line_id)
    memory = _mem0_memory(root, line_id, factory=factory)
    result = memory.search(str(query or "")[:500], user_id=namespace)
    rows = result.get("results") if isinstance(result, dict) else result
    items = []
    for r in rows or []:
        if isinstance(r, dict):
            items.append(str(r.get("memory") or r.get("text") or "")[:500])
        elif r:
            items.append(str(r)[:500])
    return {"ok": True, "namespace": namespace,
            "memories": [x for x in items if x]}


def mem0_context_text(root, query, line_id=None):
    """执行上下文注入用：只召回本线命名空间；未就绪/失败返回空串。"""
    try:
        if not mem0_status(root)["ready"]:
            return ""
        found = mem0_search(root, query, line_id=line_id)["memories"]
        if not found:
            return ""
        return "长期记忆（Mem0 本线召回，仅供参考，冲突时以任务单为准）：\n" \
            + "\n".join(f"- {x}" for x in found[:8])
    except Exception:  # noqa: BLE001
        return ""


# ---------- 5. OpenHands 可选编码执行器 ----------
def openhands_status(root):
    st = module_status(root, "openhands")
    st["enabled"] = settings(root)["openhands"]
    st["docker"] = bool(shutil.which("docker"))
    st["uvx"] = bool(shutil.which("uvx"))
    st["ready"] = bool(st["enabled"] and (st["installed"] or st["uvx"]))
    st["note"] = (
        "已启用：软件制作线可选用，执行走审批并限定在本线目录"
        + ("" if st["docker"] else
           "；注意本机未检测到 Docker，OpenHands 沙箱执行可能受限")
        if st["ready"] else
        "默认关。官方推荐 uvx --python 3.12 --from openhands-ai "
        "openhands；未装/未启用时不提供该执行器")
    return st


def openhands_command(root):
    exe = shutil.which("openhands")
    if exe:
        return [exe]
    if shutil.which("uvx"):
        return [shutil.which("uvx"), "--python", "3.12",
                "--from", "openhands-ai==0.38.0", "openhands"]
    return None


def openhands_run(store, line_id, task_text, runner=None, timeout=1800):
    """审批后执行：先建 sandbox_access 审批单，批准后同一请求放行一次。

    runner 可注入便于测试；真实执行在本线 artifacts/openhands 目录，
    捕获输出尾部落盘日志，失败如实报。
    """
    from . import approvals
    st = openhands_status(store.root)
    if not st["enabled"]:
        raise ValidationError("OpenHands 执行器未启用（集成设置里打开开关）")
    command = openhands_command(store.root)
    if not command and runner is None:
        raise ValidationError("未检测到 OpenHands（openhands 命令或 uvx），"
                              "请按集成设置页引导安装")
    if not str(task_text or "").strip():
        raise ValidationError("编码任务内容不能为空")
    store.require_line(line_id)
    target = "openhands: " + str(task_text).strip()[:300]
    auth = approvals.consume_sandbox_authorization(
        store, line_id, "command", target)
    if auth is None:
        approval = approvals.request_sandbox_access(
            store, line_id, "command", target,
            reason="OpenHands 编码执行器（本线目录内运行）")
        return {"ok": False, "status": "needs_approval",
                "approval": approval,
                "message": "已生成审批单，批准后再次点击执行将放行这一次"
                           "（审批中心处理）"}
    line_dir = store.line_dir(line_id)
    workdir = line_dir / "artifacts" / "openhands"
    if security_mod.reject_symlink_components(line_dir, workdir):
        raise ValidationError("OpenHands 工作目录含符号链接，已拒绝执行")
    workdir.mkdir(parents=True, exist_ok=True)
    if runner is not None:
        result = runner(command, str(task_text), workdir)
        return {"ok": bool(result.get("ok")), "status": "done",
                "output": str(result.get("output", ""))[-4000:],
                "workdir": str(workdir)}
    try:
        r = security_mod.run_command(
            [*command, "--task", str(task_text)], timeout=timeout,
            cwd=str(workdir),
            env=security_mod.minimal_env({"PYTHONNOUSERSITE": "1"}))
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "status": "failed",
                "message": f"OpenHands 执行失败：{e}", "workdir": str(workdir)}
    log = workdir / f"run-{time.strftime('%Y%m%d%H%M%S')}.log"
    log.write_text((r.stdout or "") + "\n--- stderr ---\n" + (r.stderr or ""),
                   encoding="utf-8")
    return {"ok": r.returncode == 0,
            "status": "done" if r.returncode == 0 else "failed",
            "output": ((r.stdout or "") + (r.stderr or ""))[-4000:],
            "log": str(log), "workdir": str(workdir)}


# ---------- 6. 本地模型检测（Ollama / Jan） ----------
LOCAL_PROVIDERS = [
    {"key": "ollama", "name": "Ollama 本地模型",
     "base_url": "http://127.0.0.1:11434/v1",
     "probe_url": "http://127.0.0.1:11434/api/tags",
     "guide": "到 ollama.com 下载安装，ollama pull <模型> 后保持运行；"
              "接口在 11434 端口"},
    {"key": "jan", "name": "Jan 本地模型",
     "base_url": "http://127.0.0.1:1337/v1",
     "probe_url": "http://127.0.0.1:1337/v1/models",
     "guide": "到 jan.ai 下载，Jan 内 Settings → Local API Server "
              "启动服务（默认 1337 端口）"},
]


def _probe_json(url, timeout=2.5):
    req = urllib.request.Request(url, headers={"User-Agent":
                                               "SmartOfficeAgent/1.3"})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read(1024 * 1024).decode("utf-8"))


def detect_local_models(root, fetcher=None):
    if not settings(root)["local_models"]:
        raise ValidationError("本地模型检测已在集成设置中关闭")
    fetcher = fetcher or _probe_json
    pool = pool_mod.public_pool(root)
    added = {(e["provider_key"], e["model"]) for e in pool["entries"]}
    out = []
    for p in LOCAL_PROVIDERS:
        row = dict(p)
        try:
            data = fetcher(p["probe_url"])
            if p["key"] == "ollama":
                models = [m.get("name", "") for m in data.get("models") or []]
            else:
                models = [m.get("id", "") for m in data.get("data") or []]
            row["running"] = True
            row["models"] = [{"model": m,
                              "in_pool": (f"local_{p['key']}", m) in added}
                             for m in models if m]
            row["status_label"] = (f"运行中，{len(row['models'])} 个模型"
                                   if row["models"] else
                                   "运行中，但还没下载模型")
        except Exception:
            row["running"] = False
            row["models"] = []
            row["status_label"] = "未检测到（未安装或未启动）"
        out.append(row)
    return {"providers": out,
            "note": "本地模型免费、数据不出本机；加入模型池后排在云端"
                    "免费层之前。敏感任务仍只走主力（硬规则不变）。"}


def add_local_model(root, provider_key, model, fetcher=None):
    detected = detect_local_models(root, fetcher=fetcher)["providers"]
    provider = next((p for p in detected if p["key"] == provider_key), None)
    if provider is None:
        raise ValidationError("未知本地模型服务")
    if not provider["running"]:
        raise ValidationError(f"{provider['name']} 未运行，不能加入模型池"
                              "（状态真实，不假装可用）")
    if model not in [m["model"] for m in provider["models"]]:
        raise ValidationError(f"模型 {model} 不在 {provider['name']} "
                              "已下载列表中")
    pool_mod.save_entry(root, {
        "name": f"{provider['name']} · {model}", "kind": "free",
        "provider_key": f"local_{provider_key}",
        "base_url": provider["base_url"], "model": model,
        "api_key": "local-no-key", "priority": 1,
        "allow_local": True})
    return {"ok": True,
            "message": f"已加入模型池（免费优先第一顺位）：{model}",
            "pool": pool_mod.public_pool(root)}


# ---------- 集成总状态 ----------
def status(root):
    s = settings(root)
    data = _load(root)
    return {
        "settings": s,
        "modules": [
            {"key": "auto_install", "name": "岗位技能/MCP 自动安装",
             "enabled": s.get("auto_install", True), "installed": True,
             "status_label": "默认开：建线确认后自动后台安装",
             "license": "只自动安装目录内已核实来源，许可证逐项明示",
             "note": "工具型能力包与精选低风险 MCP 自动安装+样品/连通"
                     "测试；重型软件只引导；中/高权限 MCP 与自定义包"
                     "须你确认权限后安装。关掉则回到手动一键安装。"},
            {"key": "skill_md", "name": "SKILL.md 能力包互通",
             "enabled": s["skill_md"], "installed": True,
             "status_label": "内置（Agent Skills 标准格式）",
             "license": "格式标准开放；导入内容版权归原作者",
             "note": "能力包一键导出 SKILL.md；外部 SKILL.md 校验+"
                     "风险扫描后导入。clean-room 不复制外部技能内容。"},
            {"key": "mcp_market", "name": "MCP 市场",
             "enabled": s["mcp_market"], "installed": True,
             "status_label": f"精选目录 {len(MCP_CURATED)} 个（离线）+ "
                             "官方 Registry 在线搜索",
             "license": "各 MCP 服务器许可证逐项标注",
             "note": "安装前明示命令/来源/权限，用户确认后装到隔离"
                     "目录；赋予岗位后注入执行上下文。"},
            {**litellm_status(root), "key": "litellm",
             "enabled": s["router_backend"] == "litellm"},
            {**mem0_status(root), "key": "mem0"},
            {**openhands_status(root), "key": "openhands"},
            {"key": "local_models", "name": "本地模型（Ollama/Jan）",
             "enabled": s["local_models"], "installed": True,
             "status_label": "检测 Ollama 11434 / Jan 1337",
             "license": "Ollama/Jan 各自开源许可；模型权重看各模型许可",
             "note": "检测到真实运行的本地模型才可加入模型池免费条目。"},
        ],
        "mcp_installed": [
            {"id": sid, "title": (rec.get("server") or {}).get("title", sid),
             "command": rec.get("command"),
             "status_label": rec.get("status_label", "")}
            for sid, rec in data["mcp_installed"].items()],
        "verified_at": VERIFIED,
    }
