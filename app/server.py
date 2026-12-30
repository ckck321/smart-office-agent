"""HTTP 服务：标准库 http.server 实现 docs/API.md 全部接口。

安全与硬性规则：
- 只监听 127.0.0.1。所有请求校验 Host 为 loopback；写接口额外校验
  Origin/Referer 同源、Content-Type: application/json、随机本地令牌
  X-MLA-Token（启动生成、注入首页 meta），无令牌写请求 403，防 CSRF/rebinding。
- 无降级/模拟：setup 门禁与执行门禁同一判定（vendor 关键文件、沙箱模式、
  本线模型 verified 且 24h 内新鲜）；未就绪任务执行 409，绝不假装跑通。
- 沙箱模式（用户决策「就用本地沙箱，不装 Docker」）：local 默认
  （LocalSandboxProvider，无需 Docker，但须勾选确认风险才解锁）；
  docker 可选增强（docker info 为必填）；cloud 仅预留配置位、未接入
  永不就绪。模式切换后门禁即时按新模式判定。
- 发票真实任务只处理 input.records；无 records 绝不用样品，样品只允许
  /api/sample/invoice-ledger/run 显式触发；stopped 线禁止 run。
- check-model 防 SSRF：默认拒绝内网/元数据地址（本地模型需 allow_local
  显式勾选）、不跟随重定向（不转发 Authorization）、失败不覆盖已存配置；
  成功返回 verification_token，保存配置时带 token 绑定 base_url+model+Key
  校验通过则 verified=true（前端不传 line_id 也不死循环）。
- 成本：适配层返回 cost/usage 真实记账；无 usage 记 unknown 如实显示。
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import os
import importlib
import ipaddress
import json
import math
import mimetypes
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import (approvals, autoinstall as autoinstall_mod,
               capabilities as cap_mod,
               charter as charter_mod, guardrails, invoice,
               learning as learning_mod, materials as materials_mod,
               model_pool as model_pool_mod,
               integrations as integrations_mod,
               knowledge as knowledge_mod,
               operations as ops_mod,
               optimizer as optimizer_mod, progress as progress_mod,
               quality as quality_mod,
               role_generator, switches,
               updater as updater_mod)
from . import sandbox as sandbox_mod
from . import security as security_mod
from . import tasks as tasks_mod
from .errors import (ConflictError, PayloadTooLargeError,
                     PermissionDeniedError, ValidationError)
from .store import Store, verified_is_fresh
from .version import APP_NAME, VERSION_LABEL, version_info

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_BODY_BYTES = 2 * 1024 * 1024
VERIFICATION_TOKEN_TTL_SECONDS = 1800
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MANAGEMENT_NOTICE = (
    "本机管理面：此界面可查看/修改全部业务线、审批与模型配置。"
    "正式启动应由启动器注入每实例秘密 MLA_BOOT_SECRET；"
    "无秘密为开发模式，令牌经首页发放，请勿把端口转发/共享给他人。")
# 无需令牌的公开 GET（静态目录类，不含用户数据）
PUBLIC_GET_PATHS = {"/api/version", "/api/health", "/api/templates",
                    "/api/line-wizard/templates", "/api/quality/standards",
                    "/api/auth/token", "/api/auth/bootstrap"}


class AdapterMissing(Exception):
    """DeerFlow 适配层不存在/不可用：明确报错，不模拟成功。"""


def load_adapter():
    try:
        module = importlib.import_module("app.deerflow_adapter")
    except ImportError as e:
        raise AdapterMissing(
            f"DeerFlow 适配层未就绪（app/deerflow_adapter.py 不存在或导入失败："
            f"{type(e).__name__}），任务未执行") from None
    run_task = getattr(module, "run_task", None)
    if not callable(run_task):
        raise AdapterMissing("DeerFlow 适配层缺少 run_task(line_config, task) 接口，任务未执行")
    return run_task


# ---------- 设置向导真实检测（与适配层同一判定口径） ----------

def vendor_status(project_root=PROJECT_ROOT):
    vendor = Path(project_root) / "vendor" / "deer-flow"
    checks = {
        "vendor_dir": vendor.is_dir(),
        "license": any((vendor / n).is_file()
                       for n in ("LICENSE", "LICENSE.md", "LICENSE.txt")),
        "backend": (vendor / "backend").is_dir(),
        # 便携包只内置 DeerFlow 后端，前端源码已精简出包（见
        # packaging/build_portable.py 瘦身清单），故不要求 frontend。
        "config_example": (vendor / "config.example.yaml").is_file(),
    }
    return {"ok": all(checks.values()), "checks": checks, "path": str(vendor)}


_docker_cache = {"ts": 0.0, "result": None}
_docker_lock = threading.Lock()


def docker_status():
    """查守护进程（docker info），不只是命令存在。结果缓存 15 秒。"""
    with _docker_lock:
        if _docker_cache["result"] is not None and \
                time.monotonic() - _docker_cache["ts"] < 15:
            return _docker_cache["result"]
        exe = shutil.which("docker")
        if not exe:
            result = {"ok": False, "detail": "未检测到 docker 命令",
                      "fix": "请安装 Docker Desktop 并启动后，回到设置向导重新检测"}
        else:
            try:
                r = security_mod.run_command([exe, "info"], timeout=10)
                if r.returncode == 0:
                    result = {"ok": True, "detail": "Docker 守护进程可达（docker info 成功）",
                              "fix": ""}
                else:
                    result = {"ok": False,
                              "detail": "Docker 已安装但守护进程不可达（docker info 失败）",
                              "fix": "请启动 Docker Desktop，等其就绪后重新检测"}
            except Exception as e:  # noqa: BLE001
                result = {"ok": False, "detail": f"Docker 检测失败：{type(e).__name__}",
                          "fix": "请确认 Docker 正常运行后重试"}
        _docker_cache.update(ts=time.monotonic(), result=result)
        return result


def setup_status(store, project_root=PROJECT_ROOT, auth=None):
    checks = []
    py_ok = sys.version_info >= (3, 10)
    checks.append({
        "id": "python_runtime", "name": "Python 运行时", "ok": py_ok,
        "detail": f"Python {sys.version.split()[0]}",
        "fix": "" if py_ok else "请安装 Python 3.10 或更高版本后重启软件",
    })
    data_ok, data_detail = False, ""
    try:
        store.root.mkdir(parents=True, exist_ok=True)
        probe = store.root / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        data_ok, data_detail = True, f"数据目录可写：{store.root}"
    except OSError as e:
        data_detail = f"数据目录不可写：{store.root}（{e.strerror or e}）"
    checks.append({
        "id": "data_dir_writable", "name": "数据目录可写", "ok": data_ok,
        "detail": data_detail,
        "fix": "" if data_ok else "请检查数据目录权限，或用 --data-dir 指定可写目录",
    })
    vendor = vendor_status(project_root)
    checks.append({
        "id": "deerflow_vendor", "name": "DeerFlow 内置代码", "ok": vendor["ok"],
        "detail": (f"DeerFlow 关键文件完整：{vendor['path']}" if vendor["ok"]
                   else f"DeerFlow 内置代码不完整（缺 "
                        f"{', '.join(k for k, v in vendor['checks'].items() if not v)}）："
                        f"{vendor['path']}"),
        "fix": "" if vendor["ok"] else "请确认安装包完整（vendor/deer-flow 含 backend/config.example.yaml/LICENSE），或重新安装",
    })
    # 沙箱模式：仅 docker 模式才真的检测 Docker；local 不出现
    # Docker 未就绪项，cloud 未接入直接不就绪。
    sandbox_settings = store.get_sandbox_settings()
    docker = docker_status() if sandbox_settings["mode"] == "docker" else None
    checks.append(sandbox_mod.sandbox_check(sandbox_settings, docker))
    verified_lines, expired_lines = [], []
    for line in store.list_lines():
        full = store.get_line(line["id"])
        m = full["model"]
        if m["verified"] and m["has_api_key"] and m["base_url"] and m["model"]:
            verified_lines.append(line["name"])
        elif m["verified_expired"]:
            expired_lines.append(line["name"])
    # v1.7.1：模型池与向导打通。池里已保存/已检测的 API 必须如实
    # 显示，不再误报“尚无一条线配置模型”；池检测通过即连通性通过，
    # 保存时已自动同步到线，建线时也会自动带入。
    pool_conn = model_pool_mod.connectivity_summary(store.root)
    model_ok = bool(verified_lines) or pool_conn["status"] == "ok"
    action = None
    if verified_lines:
        detail = (f"已验证连通的线：{', '.join(verified_lines)}"
                  "（验证结论 24 小时有效）")
        fix = ""
    elif pool_conn["status"] == "ok":
        detail = (f"模型池「{pool_conn['entry_name']}」已保存并检测通过"
                  f"（模型 {pool_conn['model']}）；保存时已自动同步到线，"
                  "新建线也会自动带入")
        fix = ""
    elif pool_conn["status"] in ("saved_untested", "expired"):
        detail = (f"模型池「{pool_conn['entry_name']}」API 已保存，"
                  + ("检测已过期" if pool_conn["status"] == "expired"
                     else "尚未检测")
                  + "；点右侧一键检测，通过后自动同步到线")
        fix = "点「一键检测已保存的 API」，不用重新填写 Key"
        action = {"type": "test_pool_entry",
                  "entry_id": pool_conn["entry_id"],
                  "label": "一键检测已保存的 API"}
    elif pool_conn["status"] == "failed":
        detail = (f"模型池「{pool_conn['entry_name']}」API 已保存，"
                  f"但检测失败：{pool_conn['detail']}")
        fix = ("核对 Key/模型名/余额后点一键重新检测；"
               "失败原因见上，不用重复保存")
        action = {"type": "test_pool_entry",
                  "entry_id": pool_conn["entry_id"],
                  "label": "一键重新检测"}
    else:
        detail = "尚未保存模型 API"
        fix = "在模型池或下方填写 API Key 保存，保存后会自动检测并同步到线"
    if expired_lines and verified_lines:
        detail += f"；验证已过期需重新检测：{', '.join(expired_lines)}"
    check_row = {
        "id": "model_api", "name": "模型 API 连通性", "ok": model_ok,
        "detail": detail, "fix": fix,
        "connectivity_status": ("ok" if verified_lines
                                else pool_conn["status"]),
    }
    if action:
        check_row["action"] = action
    checks.append(check_row)
    return {"ready": all(c["ok"] for c in checks), "checks": checks,
            "auth": auth or {"mode": "dev_no_secret",
                             "notice": MANAGEMENT_NOTICE},
            "sandbox": sandbox_mod.public_settings(sandbox_settings),
            "theme": store.get_theme_settings(),
            "upgrade": getattr(store, "upgrade_status", {}),
            "app": version_info(store.root),
            "version": VERSION_LABEL,
            "data_dir": str(store.root)}


# ---------- check-model（SSRF 防护） ----------

_METADATA_HOSTS = {"metadata.google.internal", "metadata"}
_METADATA_IPS = {"169.254.169.254", "fd00:ec2::254", "100.100.100.200"}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # 不跟随重定向，绝不把 Authorization 转发给新目标


def _resolve_host_ips(hostname):
    try:
        return [ipaddress.ip_address(hostname)]
    except ValueError:
        pass
    infos = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    ips = []
    for info in infos:
        try:
            ips.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    return ips


def check_model(base_url, api_key, model, allow_local=False):
    """真实请求模型服务 /models（超时 5 秒）。绝不回显/记录 Key。

    SSRF 口径统一走 security.validate_model_url：元数据永远拒绝、
    私网默认拒绝（allow_local 显式勾选才放行）、IPv4-mapped 解包、
    代理 fake-IP 对 https 公网域名放行并在 warning 中提示。
    """
    for value, field in ((base_url, "base_url"), (api_key, "api_key"),
                         (model, "model")):
        if value is not None and not isinstance(value, str):
            return {"ok": False, "detail": f"{field} 必须是文本"}
    base_url = str(base_url or "").strip()
    model = str(model or "").strip()
    if not base_url:
        return {"ok": False, "detail": "base_url 为空"}
    if not model:
        return {"ok": False, "detail": "模型名为空，请填写要检测的模型"}
    check = security_mod.validate_model_url(
        base_url, allow_local=bool(allow_local))
    if not check["ok"]:
        return {"ok": False, "detail": check["detail"]}
    url = base_url.rstrip("/")
    if not url.endswith("/models"):
        url += "/models"
    headers = {"Accept": "application/json", "User-Agent": "multi-line-agent/1.0"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    opener = urllib.request.build_opener(_NoRedirectHandler)
    started = time.monotonic()
    try:
        with opener.open(request, timeout=5) as resp:
            status = resp.status
            body = resp.read(1024 * 1024)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return {"ok": False,
                    "detail": f"模型服务返回重定向 HTTP {e.code}，已拒绝跟随"
                              "（防止 API Key 被转发到其他地址），请直接填写最终地址"}
        hint = {401: "鉴权失败，请检查 API Key", 403: "无权限，请检查 API Key",
                404: "端点不存在，请检查 base_url"}.get(e.code, "")
        return {"ok": False, "detail": f"模型服务返回 HTTP {e.code}" +
                (f"（{hint}）" if hint else "")}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        return {"ok": False, "detail": f"无法连接模型服务：{reason}"}
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if status != 200:
        return {"ok": False, "detail": f"模型服务返回 HTTP {status}"}
    try:
        data = json.loads(body.decode("utf-8"))
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError
        model_ids = [str(i.get("id")) for i in items
                     if isinstance(i, dict) and i.get("id")]
    except (ValueError, UnicodeDecodeError):
        return {"ok": False,
                "detail": "模型服务返回 200 但不是标准模型列表 JSON，检测未通过"}
    if not model_ids:
        return {"ok": False, "detail": "模型服务返回的模型列表为空，检测未通过"}
    result = {"elapsed_ms": elapsed_ms, "models_count": len(model_ids),
              "fake_ip": bool(check.get("fake_ip")),
              "warning": check.get("warning", "")}
    if model not in model_ids:
        return {"ok": False,
                "detail": f"服务连通，但模型列表中没有 {model}（共 {len(model_ids)} 个模型）",
                **result}
    return {"ok": True,
            "detail": f"连通成功（HTTP 200，{elapsed_ms}ms，模型列表 {len(model_ids)} 个）"
                      + (f"；{check['warning']}" if check.get("warning") else ""),
            **result}


def _normalize_base_url(url):
    parsed = urllib.parse.urlparse(str(url or "").strip())
    host = (parsed.hostname or "").lower()
    netloc = host + (f":{parsed.port}" if parsed.port else "")
    return urllib.parse.urlunparse(
        (parsed.scheme.lower(), netloc, parsed.path.rstrip("/"), "", "", ""))


# ---------- 应用 ----------

class App:
    def __init__(self, store=None, project_root=PROJECT_ROOT, static_dir=None,
                 boot_secret=None, deferred_store=False):
        # v1.6.6：HTTP 先绑定并提供 /api/health 就绪探针，Store
        # （迁移/锁/移动硬盘大库）在后台初始化。旧版 Store 卡住时
        # 端口根本不监听，启动器只能停在启动页干等。
        self.store = store
        self._startup_lock = threading.Lock()
        self._startup = {"ready": store is not None,
                         "stage": "ready" if store else "starting",
                         "detail": "数据初始化完成" if store else "正在启动本地服务",
                         "error": "", "started_at": time.time(),
                         "updated_at": time.time()}
        if store is None and not deferred_store:
            self.store = Store(progress=self._set_startup)
            self._set_startup("ready", "数据初始化完成")
        self.project_root = Path(project_root)
        self.static_dir = Path(static_dir) if static_dir else self.project_root / "static"
        # 每实例随机本地令牌（进程重启即换，旧令牌失效）
        self.local_token = secrets.token_urlsafe(32)
        # 启动器-后端每实例秘密：启动器生成随机秘密经环境变量
        # MLA_BOOT_SECRET 注入后端，并以 X-MLA-Boot-Secret 头 /
        # POST /api/auth/session 换会话；无秘密为开发模式（保留
        # 首页注入令牌，但敏感 GET 仍需令牌，界面明示管理面提示）
        self.boot_secret = (boot_secret if boot_secret is not None
                            else os.environ.get("MLA_BOOT_SECRET") or "")
        self._sessions = {}  # sha256(session_id) -> expires_at
        # 一次性引导码：桌面壳随机生成经 MLA_BOOTSTRAP_CODE 注入，
        # 窗口首跳 GET /api/auth/bootstrap?code=… 换 HttpOnly 会话
        # cookie 后 302 到首页（WebView2/Edge 均无法预置请求头）。
        # 单次使用、启动后 10 分钟过期，消费/过期即失效。
        self._bootstrap_code = os.environ.get("MLA_BOOTSTRAP_CODE") or ""
        self._bootstrap_expires = time.time() + 600
        self._session_lock = threading.Lock()
        self._background_started = False
        self._background_lock = threading.Lock()
        self._store_init_started = False
        self._verification_tokens = {}
        self._token_lock = threading.Lock()
        self._sample_state = {"running": False, "line_id": None, "started_at": None}
        self._sample_lock = threading.Lock()
        if self.store is not None:
            self._start_background_jobs()

    def _set_startup(self, stage, detail=""):
        with self._startup_lock:
            self._startup.update(stage=stage, detail=detail,
                                 updated_at=time.time(),
                                 ready=(stage == "ready"))
        print(f"[startup] {stage}: {detail}", flush=True)

    def startup_status(self):
        with self._startup_lock:
            out = dict(self._startup)
        out["elapsed_seconds"] = round(time.time() - out["started_at"], 1)
        out.update(version_info())
        return out

    def begin_store_init(self, data_dir=None):
        # 单飞门闩：重复调用（热升级/重试）绝不并发建两个 Store
        with self._background_lock:
            if self._store_init_started or self.store is not None:
                return False
            self._store_init_started = True
        def run():
            try:
                store = Store(data_dir, progress=self._set_startup) if data_dir else Store(progress=self._set_startup)
                self.store = store
                try:
                    updater_mod.start_auto_updater(store.root)
                except Exception:
                    pass
                self._start_background_jobs()
                self._set_startup("ready", "后端已就绪")
            except Exception as e:  # noqa: BLE001 健康探针如实报告
                import traceback; traceback.print_exc()
                with self._background_lock:
                    self._store_init_started = False  # 允许一键修复后重试
                with self._startup_lock:
                    self._startup.update(ready=False, stage="error",
                                         error=f"{type(e).__name__}: {e}",
                                         detail="数据初始化失败，请点一键修复",
                                         updated_at=time.time())
        threading.Thread(target=run, daemon=True, name="store-init").start()
        return True

    def _start_background_jobs(self):
        """后台任务门闩：迁移未完成（deferred）前不启动吸收/自动
        安装恢复/定时调度，避免后台写库与迁移抢锁；迁移完成后
        自动补启动。只启动一次（锁内判定）。"""
        with self._background_lock:
            if self._background_started or self.store is None:
                return False
            upgrade = getattr(self.store, "upgrade_status", {}) or {}
            if upgrade.get("deferred"):
                threading.Thread(target=self._background_gate_wait,
                                 daemon=True,
                                 name="background-gate").start()
                return False
            self._background_started = True
        try:
            resumed = knowledge_mod.resume_incomplete_scan(self.store.root)
            if not resumed.get("started"):
                knowledge_mod.scan_all_async(self.store.root)
        except Exception:  # noqa: BLE001 知识库后台吸收失败不阻断启动
            pass
        try:
            autoinstall_mod.recover_jobs(self.store.root)
        except Exception:  # noqa: BLE001 恢复失败不阻断启动
            pass
        try:
            # 定时任务调度：到点自动派活建任务单（执行走既有门禁）
            if os.environ.get("MLA_DISABLE_SCHEDULER") != "1":
                ops_mod.start_scheduler(self.store)
        except Exception:  # noqa: BLE001 调度启动失败不阻断
            pass
        return True

    def _background_gate_wait(self):
        for _ in range(240):  # 最多等 20 分钟迁移完成
            time.sleep(5)
            if self.store is None:
                return
            upgrade = getattr(self.store, "upgrade_status", {}) or {}
            if not upgrade.get("deferred"):
                self._start_background_jobs()
                return

    # ----- 本地认证（启动器秘密 / 会话 / 令牌） -----
    @property
    def auth_mode(self):
        return "boot_secret" if self.boot_secret else "dev_no_secret"

    def auth_info(self):
        return {"mode": self.auth_mode,
                "boot_secret_required": bool(self.boot_secret),
                "notice": MANAGEMENT_NOTICE}

    def check_boot_secret(self, value):
        return bool(self.boot_secret) and security_mod.constant_time_equal(
            value or "", self.boot_secret)

    def consume_bootstrap_code(self, value):
        """校验并消费一次性引导码（无论成败，正确码只可用一次）。"""
        if not self._bootstrap_code or not value:
            return False
        ok = security_mod.constant_time_equal(value, self._bootstrap_code)
        if ok:
            self._bootstrap_code = ""  # 单次使用，立即失效
            return time.time() <= self._bootstrap_expires
        return False

    def check_token(self, value):
        return security_mod.constant_time_equal(
            value or "", self.local_token)

    def create_session(self):
        session_id = secrets.token_urlsafe(32)
        digest = hashlib.sha256(session_id.encode()).hexdigest()
        with self._session_lock:
            now = time.time()
            self._sessions = {k: v for k, v in self._sessions.items()
                              if v > now}
            self._sessions[digest] = now + 12 * 3600
        return session_id

    def check_session(self, session_id):
        if not session_id:
            return False
        digest = hashlib.sha256(
            str(session_id).encode("utf-8", "surrogateescape")).hexdigest()
        with self._session_lock:
            expires = self._sessions.get(digest)
        return bool(expires and expires > time.time())

    # ----- verification_token（检测结论绑定到随后保存的配置） -----
    def _issue_verification_token(self, base_url, model, api_key,
                                  allow_local=False):
        token = secrets.token_urlsafe(32)
        with self._token_lock:
            now = time.time()
            self._verification_tokens = {
                k: v for k, v in self._verification_tokens.items()
                if v["expires_at"] > now}
            self._verification_tokens[token] = {
                "base_url": _normalize_base_url(base_url),
                "model": str(model or "").strip(),
                "api_key_hash": hashlib.sha256(
                    str(api_key or "").encode()).hexdigest(),
                "allow_local": bool(allow_local),
                "expires_at": now + VERIFICATION_TOKEN_TTL_SECONDS,
            }
        return token

    def _validate_verification_token(self, token, base_url, model, api_key):
        if not isinstance(token, str) or not token:
            raise ValidationError("verification_token 无效")
        with self._token_lock:
            entry = self._verification_tokens.get(token)
        if entry is None or entry["expires_at"] <= time.time():
            raise ValidationError(
                "verification_token 已过期或不存在，请重新做连通性检测")
        if entry["base_url"] != _normalize_base_url(base_url) \
                or entry["model"] != str(model or "").strip():
            raise ValidationError(
                "保存的 base_url/model 与检测通过的配置不一致，"
                "verified 未生效，请对新配置重新检测")
        key_hash = hashlib.sha256(str(api_key or "").encode()).hexdigest()
        if not security_mod.constant_time_equal(
                entry["api_key_hash"], key_hash):
            raise ValidationError(
                "保存的 API Key 与检测时使用的 Key 不一致，"
                "verified 未生效，请重新检测")
        return entry

    def _consume_verification_token(self, token):
        with self._token_lock:
            self._verification_tokens.pop(token, None)

    def check_model_and_maybe_save(self, body):
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        allow_local = body.get("allow_local", False)
        if not isinstance(allow_local, bool):
            raise ValidationError("allow_local 必须是 true/false")
        base_url = body.get("base_url") or ""
        model = body.get("model") or ""
        api_key = body.get("api_key") or ""
        line_id = body.get("line_id")
        if line_id:
            if not isinstance(line_id, str):
                raise ValidationError("line_id 必须是文本")
            internal = self.store.get_line_config_internal(line_id)  # 404
            # 空字段用已保存配置补齐，支持“检测当前模型”不重输 Key；
            # 但 base_url 主机变了绝不把已保存 Key 发往新地址
            if base_url and security_mod.origin_changed(
                    internal["model"]["base_url"], base_url) \
                    and internal["model"].get("api_key") \
                    and (not api_key or "****" in str(api_key)):
                return {"ok": False, "saved": False, "line_id": line_id,
                        "detail": "base_url 的主机已变更：为防止已保存的 "
                                  "API Key 被发往新地址，必须重新输入 "
                                  "API Key 后再检测"}
            base_url = base_url or internal["model"]["base_url"]
            model = model or internal["model"]["model"]
            if not api_key or "****" in str(api_key):
                api_key = internal["model"]["api_key"]
            if not body.get("allow_local"):
                allow_local = bool(internal["model"].get("allow_local")) \
                    if "allow_local" not in body else allow_local
        result = check_model(base_url, api_key, model, allow_local=allow_local)
        result["saved"] = False
        if result["ok"]:
            result["verification_token"] = self._issue_verification_token(
                base_url, model, api_key, allow_local=allow_local)
            result["verification_expires_in_seconds"] = \
                VERIFICATION_TOKEN_TTL_SECONDS
            if line_id and api_key:
                self.store.update_line(line_id, {"model": {
                    "base_url": base_url, "model": model, "api_key": api_key,
                    "allow_local": allow_local}})
                self.store.set_model_verified(line_id, True)
                result.update({"line_id": line_id, "saved": True,
                               "verified": True})
                guardrails.log_event(self.store, line_id, "model_config_saved",
                                     input_summary=f"模型 {model} 连通性检测通过并保存")
            elif line_id:
                result["line_id"] = line_id
                result["detail"] += "；未提供 API Key，未标记 verified"
        elif line_id:
            result["line_id"] = line_id
            result["detail"] += "；检测失败，未覆盖已保存的模型配置与验证结论"
        return result

    def create_line(self, body):
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        body = dict(body)
        token = body.pop("verification_token", None)
        model = body.get("model") if isinstance(body.get("model"), dict) else {}
        if token is not None:
            entry = self._validate_verification_token(
                token, model.get("base_url", ""), model.get("model", ""),
                model.get("api_key", ""))
            model = dict(model)
            model.setdefault("allow_local", entry.get("allow_local", False))
            body["model"] = model
        pool_entry = None
        if token is None and not (model.get("api_key")
                                  and model.get("base_url")
                                  and model.get("model")):
            # v1.7.1：建线自动带入模型池已检测通过的 API，
            # 用户在模型池保存过就不用在向导/建线再填一遍。
            summary = model_pool_mod.connectivity_summary(self.store.root)
            if summary["status"] == "ok" and summary["entry_id"]:
                pool_entry = model_pool_mod.get_entry_internal(
                    self.store.root, summary["entry_id"])
                model = dict(model)
                model.update({
                    "base_url": pool_entry["base_url"],
                    "model": pool_entry["model"],
                    "api_key": pool_entry["api_key"],
                    "allow_local": bool(pool_entry.get("allow_local"))})
                body["model"] = model
        line = self.store.create_line(
            name=body.get("name"), goal=body.get("goal", ""),
            template=body.get("template", "blank"),
            budget_daily_cny=body.get("budget_daily_cny"),
            model=body.get("model"), acceptance=body.get("acceptance", "") or "",
            permissions=body.get("permissions"),
            charter=body.get("charter")
            if isinstance(body.get("charter"), dict) else None)
        if pool_entry is not None:
            self.store.set_model_verified(line["id"], True)
            line = self.store.get_line(line["id"])
        if token is not None:
            try:
                self.store.set_model_verified(line["id"], True)
            except Exception:
                self.store.delete_line(line["id"])  # 建线事务回滚
                raise
            self._consume_verification_token(token)
            line = self.store.get_line(line["id"])
        return line

    def update_line(self, line_id, body):
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        body = dict(body)
        token = body.pop("verification_token", None)
        if token is not None:
            internal = self.store.get_line_config_internal(line_id)
            model_fields = {}
            for key in ("model", "model_config"):
                if isinstance(body.get(key), dict):
                    model_fields.update(body[key])
            base_url = model_fields.get("base_url",
                                        body.get("model_base_url",
                                                 internal["model"]["base_url"]))
            model = model_fields.get("model",
                                     body.get("model_name",
                                              internal["model"]["model"]))
            api_key = model_fields.get("api_key", "")
            if not api_key or "****" in str(api_key):
                api_key = internal["model"]["api_key"]
            entry = self._validate_verification_token(
                token, base_url, model, api_key)
            # 检测时勾选的 allow_local 随 token 带入保存（向导不重勾）
            model_obj = body.get("model")
            if isinstance(model_obj, dict):
                model_obj = dict(model_obj)
                model_obj.setdefault("allow_local",
                                     entry.get("allow_local", False))
                body["model"] = model_obj
            elif entry.get("allow_local"):
                body["model"] = {"base_url": base_url, "model": model,
                                 "allow_local": True}
        # 关闭跨线/外发审批：不直接生效，生成 permission_change 审批单
        pending_changes = {}
        perms = body.get("permissions")
        if isinstance(perms, dict):
            current = self.store.permissions_of(line_id)
            perms = dict(perms)
            for key in ("require_approval_cross_line",
                        "require_approval_external"):
                if current.get(key) and perms.get(key) is False:
                    pending_changes[key] = False
                    del perms[key]
            body["permissions"] = perms
        before = self.store.get_line(line_id)
        line = self.store.update_line(line_id, body)
        # 模型/权限变更：停掉该线 DeerFlow 实例，下次运行按新配置
        # 哈希重启（适配层哈希校验是第二道保险）
        if before["model"] != line["model"] or \
                before["permissions"] != line["permissions"]:
            self._stop_deerflow_if(line_id)
        if token is not None:
            self.store.set_model_verified(line_id, True)
            self._consume_verification_token(token)
            line = self.store.get_line(line_id)
        if pending_changes:
            approval = approvals.request_permission_change(
                self.store, line_id, pending_changes)
            line = dict(line)
            line["pending_permission_approval"] = approval
            line["note"] = ("关闭审批开关需审批确认：已生成审批单，"
                            "批准前原审批要求保持不变")
        return line

    # ----- 成本记账 -----
    def _record_result_cost(self, line, task, result):
        """适配层 cost/usage 真实记账；无 usage 记 unknown。返回成本信息。
        实际成本落账后释放执行前预算预留。"""
        line_id, task_id = line["id"], task["id"]
        try:
            guardrails.release_reservation(self.store, line_id, task_id)
        except Exception:  # noqa: BLE001
            pass
        usage = result.get("usage") if isinstance(result.get("usage"), dict) \
            else None
        model_name = str(result.get("model") or line["model"]["model"] or "")
        cost = result.get("cost_cny")
        if cost is not None:
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) \
                    or not math.isfinite(float(cost)) or float(cost) < 0:
                cost = None  # 非法成本按 unknown 处理并如实标注
            else:
                cost = float(cost)
        if cost is None and usage:
            pricing = line["model"].get("pricing") or {}
            cost = guardrails.compute_cost_from_usage(usage, pricing)
        if cost is None and result.get("pool_kind") == "free":
            cost = 0.0  # 免费层真实成本 0，不记 unknown
        description = f"任务执行：{task['title']}"
        if cost is not None:
            resolved = guardrails.resolve_unknown_cost(
                self.store, line_id, task_id, cost, usage=usage,
                model=model_name)
            if resolved is None:
                guardrails.record_cost(self.store, line_id, cost,
                                       description=description,
                                       task_id=task_id, usage=usage,
                                       model=model_name)
            return {"cost_cny": cost, "cost_known": True, "usage": usage}
        if not guardrails.unknown_cost_exists(self.store, line_id, task_id):
            guardrails.record_unknown_cost(
                self.store, line_id, description=description,
                task_id=task_id, usage=usage, model=model_name)
        return {"cost_cny": None, "cost_known": False, "usage": usage,
                "note": "执行未返回 usage/cost，成本已记为 unknown，"
                        "未计入已花费汇总"}

    def _stop_deerflow_if(self, line_id=None):
        try:
            from . import deerflow_adapter
            if line_id is None or \
                    deerflow_adapter.active_line_id() == line_id:
                if deerflow_adapter.active_line_id() is not None:
                    deerflow_adapter.stop_service()
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    # ----- 沙箱设置 -----
    def update_sandbox(self, body):
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        before_mode = self.store.get_sandbox_settings()["mode"]
        settings = self.store.update_sandbox_settings(body)
        if settings["mode"] != before_mode:
            # 切换沙箱模式：停当前实例，下次运行按新模式重启
            self._stop_deerflow_if()
        return {"sandbox": sandbox_mod.public_settings(settings),
                "setup": setup_status(self.store, self.project_root,
                                      auth=self.auth_info())}

    def _declared_sandbox_gate(self, line, task, inp):
        """本地沙箱声明式越界门禁（本软件侧可拦截点）。

        任务 input.sandbox_requests 声明的命令/目录外文件请求，在 local
        模式下必须先有审批中心的一次性批准才放行；未批准时生成（或复用）
        pending 审批单并返回 409，任务不执行。DeerFlow 内部工具调用
        不经过本软件、无回调拦截点，靠 config 层限制（见适配层），
        边界如实写在 docs/FINAL-REPORT.md。
        返回 None 表示放行，否则 (code, body)。
        """
        requests = inp.get("sandbox_requests")
        if requests is None:
            return None
        if not isinstance(requests, list):
            return 400, {"error": "input.sandbox_requests 必须是列表"}
        settings = self.store.get_sandbox_settings()
        if settings["mode"] != "local":
            return None  # docker 容器隔离内执行；cloud 门禁已拦截
        line_dir = self.store.line_dir(line["id"]).resolve()
        allowed_roots = [line_dir / "artifacts", line_dir / "materials"]
        for req in requests:
            if not isinstance(req, dict):
                return 400, {"error": "sandbox_requests 每项必须是对象"}
            kind = req.get("kind")
            target = str(req.get("target") or "").strip()
            if kind not in ("command", "file_outside") or not target:
                return 400, {"error": "sandbox_requests 每项需 kind"
                                      "（command/file_outside）与 target"}
            if kind == "file_outside":
                from pathlib import Path as _P
                cand = _P(target)
                if not cand.is_absolute():
                    cand = line_dir / cand
                resolved = cand.resolve()
                if any(root == resolved or root in resolved.parents
                       for root in allowed_roots):
                    continue  # 本线挂载区内，无需审批
            approval = approvals.consume_sandbox_authorization(
                self.store, line["id"], kind, target)
            if approval is None:
                pending = approvals.request_sandbox_access(
                    self.store, line["id"], kind, target,
                    str(req.get("reason") or "任务声明需要"))
                return 409, {
                    "error": "本地沙箱越界请求待审批，任务未执行："
                             f"{kind} {target}。请在审批中心批准后"
                             "重新运行（批准仅放行一次同一请求）",
                    "approval_id": pending["id"], "approval": pending,
                }
        return None

    # ----- 任务执行 -----
    def run_task(self, line_id, task_id):
        store = self.store
        line = store.get_line(line_id)
        task = tasks_mod.get_task(store, line_id, task_id)
        if task["status"] not in ("pending", "rejected"):
            return 409, {"error": f"任务当前状态为 {task['status']}，不能执行"
                                  "（需 pending 或 rejected 重跑）"}
        try:
            guardrails.ensure_can_run(store, line_id)
        except guardrails.BudgetExceeded as e:
            return 409, {"error": str(e)}

        inp = task.get("input") if isinstance(task.get("input"), dict) else {}
        if inp.get("sample"):
            return 400, {"error": "样品数据不能挂到真实任务上执行；"
                                  "样品自检请用 POST /api/sample/invoice-ledger/run"}
        is_invoice = line["template"] == "invoice_ocr" and (
            "records" in inp or inp.get("kind") == "invoice_ledger"
            or inp.get("type") == "invoice_ledger")
        if is_invoice:
            if line["status"] != "running":
                return 409, {"error": "线已停止（stopped），禁止执行任务；"
                                      "请先启动该线"}
            records = inp.get("records")
            if not isinstance(records, list) or not records:
                return 400, {"error": "发票任务缺少真实票据记录 input.records，"
                                      "已拒绝执行（绝不用样品数据替代）"}
            return self._run_invoice_task(line, task, records)

        # DeerFlow 路径：全局门禁 + 本线模型门禁（同一判定）
        status = setup_status(store, self.project_root,
                              auth=self.auth_info())
        missing = [c for c in status["checks"] if not c["ok"]]
        internal = store.get_line_config_internal(line_id)
        m = internal["model"]
        pool_settings = model_pool_mod.public_pool(
            store.root)["settings"]
        # v1.7.0 敏感按任务判定：任务显式标记优先，其次关键词保守
        # 判定；全局 allow_free_tasks 只作为「未标记任务默认可走
        # 免费」的总开关——关时未标记任务仍按敏感处理（旧行为），
        # 开时按任务逐个判定，敏感任务永远只走主力。
        pool_task_text = " ".join(str(task.get(k) or "") for k in
                                  ("title", "goal", "deliverable",
                                   "acceptance"))
        explicit_sensitive = inp.get("sensitive") if isinstance(
            inp, dict) else None
        if explicit_sensitive not in (True, False):
            explicit_sensitive = None
        sens = model_pool_mod.task_sensitive(pool_task_text,
                                             explicit_sensitive)
        if explicit_sensitive is None and not pool_settings.get(
                "allow_free_tasks"):
            pool_sensitive = True
            sens_reason = ("免费任务总开关未打开，未标记任务按敏感"
                           "处理只走主力（可在模型池打开，或派活时"
                           "标记非敏感）")
        else:
            pool_sensitive = sens["sensitive"]
            sens_reason = sens["reason"]
        pool_candidates = model_pool_mod.candidates(
            store.root, sensitive=pool_sensitive,
            task_text=pool_task_text)
        if pool_candidates:
            # 模型池有可用条目（任务默认敏感只走主力；用户打开
            # allow_free_tasks 后免费优先），不再要求本线模型验证
            missing = [c for c in missing if c["id"] != "model_api"]
        if not pool_candidates and not (
                m["verified"] and m["api_key_set"] and m["base_url"]
                and m["model"]):
            if not any(c["id"] == "model_api" for c in missing):
                missing.append({
                    "id": "model_api", "name": "模型 API 连通性", "ok": False,
                    "detail": f"本线「{line['name']}」模型未通过连通性检测"
                              "或验证已过期（24 小时）",
                    "fix": "请在设置向导对本线做连通性检测"})
        if missing:
            return 409, {
                "error": "设置未就绪，任务未执行。请先在设置向导补齐："
                         + "、".join(c["name"] for c in missing),
                "missing": missing, "checks": status["checks"], "ready": False,
            }
        if line["status"] != "running":
            return 409, {"error": "线已停止（stopped），禁止执行任务；请先启动该线"}
        declared_gate = self._declared_sandbox_gate(line, task, inp)
        if declared_gate is not None:
            return declared_gate
        # 预算预留：执行前原子预占估算成本，并发任务合计不超日预算；
        # 估算优先任务预算上限，其次成本预估，无单价时预占剩余的
        # 一部分（至少 1 元、至多剩余），实际落账后释放
        budget_now = guardrails.budget_status(store, line_id)
        estimate = inp.get("budget_cny") if isinstance(inp, dict) else None
        if not (isinstance(estimate, (int, float))
                and not isinstance(estimate, bool)
                and math.isfinite(float(estimate)) and float(estimate) > 0):
            est = self.cost_estimate(
                {"line_id": line_id,
                 "purpose": task["title"] + " " + (task.get("goal") or "")})
            estimate = est.get("est_cost_cny") or min(
                budget_now["remaining_cny"],
                max(1.0, budget_now["budget_daily_cny"] * 0.2))
        try:
            reservation = guardrails.reserve_budget(
                store, line_id, task_id, float(estimate))
            reservation_id = reservation["reservation_id"]
        except guardrails.BudgetExceeded as e:
            return 409, {"error": str(e)}
        install_gate = autoinstall_mod.ensure_ready_for_task(
            store, line_id, task.get("assignee_role", ""))
        if install_gate is not None:
            guardrails.release_reservation(
                store, line_id, task_id, reservation_id)
            return 409, install_gate
        try:
            adapter_run = load_adapter()
        except AdapterMissing as e:
            guardrails.release_reservation(
                store, line_id, task_id, reservation_id)
            return 503, {"error": str(e)}

        try:
            tasks_mod.claim_for_run(store, line_id, task_id)
        except ConflictError as e:
            guardrails.release_reservation(
                store, line_id, task_id, reservation_id)
            return 409, {"error": str(e)}
        # 执行心跳：长任务定期刷新，启动恢复据此回收僵死 running
        heartbeat_stop = threading.Event()

        def _heartbeat():
            while not heartbeat_stop.wait(30):
                tasks_mod.touch_heartbeat(store, line_id, task_id)

        threading.Thread(target=_heartbeat, daemon=True,
                         name="task-heartbeat").start()
        started = time.monotonic()
        line_config = dict(internal)
        line_config["sandbox"] = store.get_sandbox_settings()
        line_config["roles"] = tasks_mod.list_roles(store, line_id)
        try:
            line_config["mcp_registrations"] = \
                integrations_mod.mcp_registrations_for_line(store, line_id)
        except Exception:  # noqa: BLE001 MCP 注册失败不阻断任务，提示词仍有边界
            line_config["mcp_registrations"] = []
        role = tasks_mod.find_role(store, line_id, task.get("assignee_role", ""))
        task_for_adapter = dict(tasks_mod.get_task(store, line_id, task_id))
        task_for_adapter["execution_context"] = {
            "charter": line.get("charter"),
            "charter_text": (line.get("charter") or {}).get(
                "injection_text", "") if isinstance(
                line.get("charter"), dict) else "",
            "line_acceptance": line.get("acceptance", ""),
            "task_acceptance": task.get("acceptance", ""),
            "assignee_role": task.get("assignee_role", ""),
            "role_prompt": role.get("prompt", "") if role else "",
            "capability_pack": role.get("capability_pack", {})
            if role else {},
            "knowledge": knowledge_mod.context_text(
                store.root,
                task.get("title", "") + " " + (task.get("goal") or ""),
                include_sensitive=not any(
                    (c or {}).get("kind") == "free"
                    for c in (pool_candidates or []))),
            "memory_text": integrations_mod.mem0_context_text(
                store.root, task.get("title", ""), line_id=line_id),
            "learning_rules": learning_mod.rules_text(
                store, line_id, task.get("assignee_role", "")),
            "role_deliverable": role.get("deliverable", "") if role else "",
            "permissions": line.get("permissions", {}),
            "deliverable": task.get("deliverable", ""),
            "priority": task.get("priority") or "normal",
            "materials": (inp.get("materials") or []
                          if isinstance(inp, dict) else []),
            "reference_links": (inp.get("links") or []
                                if isinstance(inp, dict) else []),
            "deadline": inp.get("deadline", "") if isinstance(inp, dict) else "",
            "budget_cny": inp.get("budget_cny") if isinstance(inp, dict) else None,
            "deliverable_format": (inp.get("deliverable_format", "")
                                   if isinstance(inp, dict) else ""),
            "quality_gate": {
                "tier": quality_mod.normalize_tier(
                    (line.get("charter") or {}).get("quality_tier")
                    if isinstance(line.get("charter"), dict) else None),
                "tiers": quality_mod.quality_tiers(),
                "standards": quality_mod.deliverable_type_standards(),
                "document_templates": quality_mod.document_templates(),
                "instruction": "产出必须达到所选质量档位阈值；文档用高级"
                               "排版模板（封面/目录/页眉页脚/页码/表格/"
                               "图表），软件附测试结果与运行说明，图纸/"
                               "视频按对应清单自检；审查岗独立评分，"
                               "低于阈值打回重做并说明问题。"},
        }
        try:
            import inspect
            params = inspect.signature(adapter_run).parameters
            # 模型池路由：候选依次尝试，限速/额度/鉴权类失败自动切换
            attempts = pool_candidates or [None]
            result = None
            last_exc = None
            dispatch_switches = []
            if pool_candidates:
                first = pool_candidates[0]
                tasks_mod.record_model_dispatch(store, line_id, task_id, {
                    "status": "planned", "entry_name": first["name"],
                    "kind": first["kind"], "model": first["model"],
                    "category": first["category"],
                    "category_label": first["category_label"],
                    "reason": first["reason"],
                    "locked": first["locked"],
                    "auto_dispatch": first["auto_dispatch"],
                    "sensitive": pool_sensitive,
                    "sensitive_reason": sens_reason, "switches": []})
            for idx, entry in enumerate(attempts):
                cfg = dict(line_config)
                kwargs = {}
                if "data_root" in params:
                    kwargs["data_root"] = store.root
                if entry:
                    cfg["model"] = {
                        **(cfg.get("model") or {}),
                        "base_url": entry["base_url"],
                        "model": entry["model"],
                        "api_key": entry["api_key"],
                        "api_key_set": True, "verified": True}
                    if "api_key" in params:
                        kwargs["api_key"] = entry["api_key"]
                elif "api_key" in params:
                    kwargs["api_key"] = internal["model"].get("api_key", "")
                try:
                    result = adapter_run(cfg, task_for_adapter, **kwargs)
                    if entry:
                        usage = (result or {}).get("usage") or {}
                        model_pool_mod.record_external(
                            store.root, entry["id"], "used",
                            f"任务执行成功（{task['title'][:40]}）",
                            tokens=int(usage.get("total_tokens") or 0),
                            input_tokens=int(
                                usage.get("input_tokens")
                                or usage.get("prompt_tokens") or 0),
                            output_tokens=int(
                                usage.get("output_tokens")
                                or usage.get("completion_tokens") or 0),
                            model=entry["model"], reason=entry["reason"],
                            category=entry["category"],
                            category_label=entry["category_label"],
                            purpose=task["title"][:80],
                            switches=dispatch_switches,
                            sensitive=pool_sensitive,
                            locked=entry["locked"],
                            auto_dispatch=entry["auto_dispatch"])
                        dispatch_info = {
                            "status": "used", "entry_name": entry["name"],
                            "kind": entry["kind"], "model": entry["model"],
                            "category": entry["category"],
                            "category_label": entry["category_label"],
                            "reason": entry["reason"],
                            "locked": entry["locked"],
                            "auto_dispatch": entry["auto_dispatch"],
                            "sensitive": pool_sensitive,
                            "sensitive_reason": sens_reason,
                            "switches": dispatch_switches}
                        tasks_mod.record_model_dispatch(
                            store, line_id, task_id, dispatch_info)
                        if isinstance(result, dict):
                            result["pool_entry"] = entry["name"]
                            result["pool_kind"] = entry.get("kind", "")
                            result["model_dispatch"] = dispatch_info
                    last_exc = None
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    text = f"{type(exc).__name__}: {exc}".lower()
                    switchable = any(k in text for k in (
                        "429", "402", "401", "403", "rate limit",
                        "rate_limit", "quota", "insufficient",
                        "balance", "too many requests", "overloaded",
                        "503", "502", "timeout", "timed out"))
                    if entry and switchable and idx < len(attempts) - 1:
                        nxt = attempts[idx + 1]
                        locked_note = ("（已锁定模型失败，按规则切换备用"
                                       "并说明）" if entry.get("locked")
                                       else "")
                        dispatch_switches.append({
                            "from": entry["name"], "model": entry["model"],
                            "reason": f"{str(exc)[:120]}{locked_note}"})
                        model_pool_mod.record_external(
                            store.root, entry["id"], "switch",
                            f"任务执行失败自动切换{locked_note}："
                            f"{str(exc)[:120]}",
                            model=entry["model"])
                        guardrails.log_event(
                            store, line_id, "model_pool_switch",
                            input_summary=task["title"],
                            detail=f"{entry['name']} 模型 {entry['model']} "
                                   f"失败{locked_note}，切换到 "
                                   f"{nxt['name']} 模型 {nxt['model']}")
                        continue
                    raise
            if last_exc is not None:
                raise last_exc
        except Exception as e:  # noqa: BLE001 适配层真实失败如实报错
            heartbeat_stop.set()
            guardrails.release_reservation(
                store, line_id, task_id, reservation_id)
            duration = int((time.monotonic() - started) * 1000)
            try:
                tasks_mod.transition_task(
                    store, line_id, task_id, ("running",), "pending",
                    error=f"DeerFlow 执行失败：{type(e).__name__}: {e}")
            except ConflictError:
                pass
            learning_mod.record_sample(
                store, line_id, "task_run_failed",
                role=task.get("assignee_role", ""), task_id=task_id,
                title=task["title"],
                detail=f"{type(e).__name__}: {e}")
            guardrails.log_event(store, line_id, "task_run_failed",
                                 input_summary=task["title"],
                                 duration_ms=duration,
                                 detail=f"{type(e).__name__}: {e}")
            missing_attr = getattr(e, "missing", None)
            if type(e).__name__ == "SetupIncomplete" or missing_attr:
                return 409, {"error": f"设置未就绪，任务未执行：{e}",
                             "missing": missing_attr or [],
                             "task": tasks_mod.get_task(store, line_id, task_id)}
            return 502, {"error": f"DeerFlow 执行失败：{type(e).__name__}: {e}",
                         "task": tasks_mod.get_task(store, line_id, task_id)}
        heartbeat_stop.set()
        duration = int((time.monotonic() - started) * 1000)
        if not isinstance(result, dict):
            result = {"summary": str(result)}
        cost_info = self._record_result_cost(line, task, result)
        if result.get("status") == "running" and not result.get("summary"):
            guardrails.log_event(store, line_id, "task_submitted_to_deerflow",
                                 input_summary=task["title"],
                                 cost_cny=cost_info["cost_cny"] or 0,
                                 duration_ms=duration,
                                 detail=str(result.get("note", "")))
            return 200, {"task": tasks_mod.get_task(store, line_id, task_id),
                         "result": result, "cost": cost_info}
        if not result.get("summary") and not result.get("artifacts"):
            try:
                tasks_mod.transition_task(
                    store, line_id, task_id, ("running",), "pending",
                    error="DeerFlow 适配层未返回回执摘要，任务未标记完成")
            except ConflictError:
                pass
            return 502, {"error": "DeerFlow 适配层未返回回执摘要，"
                                  "任务未标记完成（成本已按返回信息记账）",
                         "task": tasks_mod.get_task(store, line_id, task_id),
                         "cost": cost_info}
        try:
            artifacts = tasks_mod.validate_artifact_paths(
                store, line_id, result.get("artifacts") or [],
                task_id=task_id)
        except ValidationError as e:
            try:
                tasks_mod.transition_task(
                    store, line_id, task_id, ("running",), "pending",
                    error=f"适配层回执产物不合法：{e}")
            except ConflictError:
                pass
            return 502, {"error": f"适配层回执产物不合法：{e}",
                         "task": tasks_mod.get_task(store, line_id, task_id),
                         "cost": cost_info}
        updated = tasks_mod.submit_receipt(
            store, line_id, task_id, summary=result.get("summary", ""),
            artifacts=artifacts, receipt_type="agent")
        guardrails.log_event(
            store, line_id, "task_run", input_summary=task["title"],
            artifacts=artifacts, cost_cny=cost_info["cost_cny"] or 0,
            duration_ms=duration,
            detail=f"经 DeerFlow 适配层执行，等待审查；"
                   f"岗位提示词{'已注入' if role else '未匹配岗位卡'}；"
                   f"线验收标准：{line.get('acceptance', '')[:100]}")
        return 200, {"task": updated, "result": result, "cost": cost_info}

    def _run_invoice_task(self, line, task, records):
        store = self.store
        line_id, task_id = line["id"], task["id"]
        try:
            tasks_mod.claim_for_run(store, line_id, task_id)
        except ConflictError as e:
            return 409, {"error": str(e)}
        started = time.monotonic()
        out_dir = tasks_mod.task_artifacts_dir(store, line_id, task_id)
        try:
            result = invoice.write_ledger(records, out_dir)
        except ValueError as e:
            tasks_mod.transition_task(store, line_id, task_id,
                                      ("running",), "pending", error=str(e))
            return 400, {"error": str(e)}
        duration = int((time.monotonic() - started) * 1000)
        artifact_paths = result["artifact_paths"]
        summary = result["summary_text"] + "（真实票据记录，本地校验引擎，"
        summary += "非智能体执行）" + result["xlsx_note"]
        updated = tasks_mod.submit_receipt(
            store, line_id, task_id, summary=summary,
            artifacts=artifact_paths, receipt_type="local_invoice")
        guardrails.record_cost(store, line_id, 0,
                               description=f"发票台账本地校验（无模型费用）：{task['title']}",
                               task_id=task_id)
        guardrails.log_event(store, line_id, "invoice_ledger_run",
                             input_summary=task["title"],
                             artifacts=artifact_paths, cost_cny=0,
                             duration_ms=duration,
                             detail="本地确定性校验真实 records，非智能体执行；"
                                    f"线验收标准：{line.get('acceptance', '')[:100]}")
        return 200, {"task": updated, "result": result,
                     "engine": result["engine"],
                     "cost": {"cost_cny": 0, "cost_known": True}}

    # ----- 人工回执 -----
    def _validate_receipt_cost(self, body):
        cost = body.get("cost_cny")
        usage = body.get("usage")
        if usage is not None and not isinstance(usage, dict):
            raise ValidationError("usage 必须是对象")
        if cost is not None and (isinstance(cost, bool)
                                 or not isinstance(cost, (int, float))
                                 or not math.isfinite(float(cost))
                                 or float(cost) < 0):
            raise ValidationError("cost_cny 必须是有限非负数字")
        return cost, usage

    def manual_start(self, line_id, task_id):
        line = self.store.get_line(line_id)
        if line["status"] != "running":
            raise ConflictError("线已停止（stopped），禁止开始人工执行；请先启动该线")
        task = tasks_mod.manual_start(self.store, line_id, task_id)
        guardrails.log_event(self.store, line_id, "task_manual_start",
                             input_summary=task["title"],
                             detail="人工执行开始（manual=true）")
        return task

    def submit_manual_receipt(self, line_id, task_id, body, resubmit=False):
        if not isinstance(body, dict):
            raise ValidationError("请求体必须是对象")
        cost, usage = self._validate_receipt_cost(body)
        fn = tasks_mod.resubmit_receipt if resubmit else tasks_mod.submit_receipt
        task = fn(self.store, line_id, task_id,
                  summary=body.get("summary", ""),
                  artifacts=body.get("artifacts") or [],
                  manual=body.get("manual"))
        if cost is not None or usage:
            line = self.store.get_line(line_id)
            self._record_result_cost(
                line, task, {"cost_cny": cost, "usage": usage,
                             "model": body.get("model", "")})
        guardrails.log_event(
            self.store, line_id,
            "task_resubmitted" if resubmit else "task_manual_receipt",
            input_summary=task["title"],
            artifacts=task.get("artifacts") or [],
            cost_cny=cost or 0,
            detail="人工回执（manual=true），与智能体回执区分")
        return task

    # ----- 替用户想到的优化：通知中心 / 全局搜索 / 成本预估 -----
    def notifications(self):
        items = []
        for a in approvals.list_approvals(self.store, status="pending"):
            items.append({"kind": "approval", "level": "warn",
                          "title": "待审批：" + str(a.get("summary") or a.get("type")),
                          "detail": a.get("created_at", ""),
                          "view": "approvals"})
        for line in self.store.list_lines():
            for t in tasks_mod.list_tasks(self.store, line["id"]):
                if t["status"] == "review":
                    items.append({"kind": "review", "level": "info",
                                  "title": f"待审查：{t['title']}",
                                  "detail": line["name"],
                                  "line_id": line["id"], "view": "line"})
                elif t["status"] == "rejected":
                    items.append({"kind": "rejected", "level": "warn",
                                  "title": f"任务被打回：{t['title']}",
                                  "detail": t.get("review_comment", ""),
                                  "line_id": line["id"], "view": "line"})
                elif t["status"] == "done":
                    items.append({"kind": "done", "level": "ok",
                                  "title": f"任务完成：{t['title']}",
                                  "detail": line["name"],
                                  "line_id": line["id"], "view": "line"})
            budget = guardrails.budget_status(self.store, line["id"])
            if budget["over_budget"]:
                items.append({"kind": "budget", "level": "bad",
                              "title": f"线「{line['name']}」今日超预算已停线",
                              "detail": f"已花 {budget['spent_today_cny']} / "
                                        f"{budget['budget_daily_cny']} 元",
                              "line_id": line["id"], "view": "line"})
            elif budget["budget_daily_cny"] and \
                    budget["spent_today_cny"] >= \
                    budget["budget_daily_cny"] * 0.8:
                items.append({"kind": "budget_warn", "level": "warn",
                              "title": f"线「{line['name']}」预算已用超 80%",
                              "detail": f"已花 {budget['spent_today_cny']} / "
                                        f"{budget['budget_daily_cny']} 元",
                              "line_id": line["id"], "view": "line"})
            for adj in learning_mod.list_adjustments(self.store, line["id"]):
                if adj["status"] == "pending":
                    items.append({"kind": "learning", "level": "info",
                                  "title": "自学习待确认：" + adj["title"],
                                  "detail": line["name"],
                                  "line_id": line["id"], "view": "line"})
        order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
        items.sort(key=lambda x: order.get(x["level"], 2))
        return {"items": items[:100], "count": len(items)}

    def global_search(self, query):
        q = str(query or "").strip().lower()
        if not q:
            return {"items": []}
        items = []
        for line in self.store.list_lines():
            if q in line["name"].lower() or q in (line["goal"] or "").lower():
                items.append({"kind": "线", "title": line["name"],
                              "detail": line["goal"], "line_id": line["id"]})
            for r in tasks_mod.list_roles(self.store, line["id"]):
                if q in r["name"].lower() or q in (
                        r.get("responsibility") or "").lower():
                    items.append({"kind": "岗位",
                                  "title": f"{line['name']} · {r['name']}",
                                  "detail": r.get("deliverable", ""),
                                  "line_id": line["id"]})
            for t in tasks_mod.list_tasks(self.store, line["id"]):
                if q in t["title"].lower() or q in (t.get("goal") or "").lower():
                    items.append({"kind": "任务", "title": t["title"],
                                  "detail": f"{line['name']} · {t['status']}",
                                  "line_id": line["id"]})
            materials_dir = self.store.line_dir(line["id"]) / "materials"
            if materials_dir.is_dir():
                for f in materials_dir.iterdir():
                    if f.is_file() and q in f.name.lower():
                        items.append({"kind": "资料", "title": f.name,
                                      "detail": line["name"],
                                      "line_id": line["id"]})
        return {"items": items[:50]}

    def cost_estimate(self, body):
        body = body or {}
        line_id = body.get("line_id")
        purpose = str(body.get("purpose") or "")
        # 粗估 token：中文约 1 字 1 token，英文约 4 字符 1 token；
        # 输出按输入 2 倍估。仅为派活前参考，如实标注估算。
        han = sum(1 for ch in purpose if "\u4e00" <= ch <= "\u9fff")
        est_in = int(han + (len(purpose) - han) / 4) + 800
        est_out = est_in * 2
        result = {"est_input_tokens": est_in, "est_output_tokens": est_out,
                  "note": "粗估：含宪章与岗位上下文约 800 token，"
                          "实际以模型返回 usage 记账为准"}
        if line_id:
            line = self.store.get_line(line_id)
            pricing = line["model"].get("pricing") or {}
            cost = guardrails.compute_cost_from_usage(
                {"input_tokens": est_in, "output_tokens": est_out}, pricing)
            budget = guardrails.budget_status(self.store, line_id)
            result.update({"line_id": line_id,
                           "est_cost_cny": cost,
                           "budget_daily_cny": budget["budget_daily_cny"],
                           "spent_today_cny": budget["spent_today_cny"],
                           "remaining_cny": round(
                               budget["budget_daily_cny"] -
                               budget["spent_today_cny"], 4)})
            if cost is None:
                result["note"] += "；本线未配置模型单价，无法折算金额"
            elif cost > result["remaining_cny"]:
                result["warning"] = "预估成本超过今日剩余预算，可能触发停线"
        return result

    def pool_model_config(self, purpose):
        """模型池已配置时返回带路由 caller 的 model_config。

        业务描述默认按敏感处理（只走主力）；用户在模型池打开
        「允许免费层处理业务描述」后才免费优先。无可用条目返回 None。
        """
        pool = model_pool_mod.public_pool(self.store.root)
        if not pool["entries"]:
            return None
        sensitive = not pool["settings"].get("allow_free_business")
        chosen = model_pool_mod.select_entry(self.store.root,
                                             sensitive=sensitive,
                                             purpose=purpose)
        if not chosen:
            return None
        root = self.store.root

        def caller(messages):
            result = model_pool_mod.call_chat(
                root, messages, sensitive=sensitive, purpose=purpose,
                task_text=purpose,
                transport=integrations_mod.chat_transport(root))
            caller.used = result
            return result["content"]
        return {"base_url": chosen["base_url"], "model": chosen["model"],
                "api_key": "", "_caller": caller,
                "_pool_entry": chosen["name"]}


    def _sync_pool_entry_to_lines(self, entry):
        """检测通过的模型池条目自动同步到线（v1.7.1）。

        主力同步到全部线；免费/备用只同步到尚无已验证模型的线，
        不覆盖已有好配置。返回同步的线名列表。
        """
        synced = []
        for line in self.store.list_lines():
            full = self.store.get_line(line["id"])
            m = full["model"]
            already = bool(m["verified"] and m["has_api_key"]
                           and m["base_url"] and m["model"])
            same = (m["base_url"].rstrip("/") == entry["base_url"].rstrip("/")
                    and m["model"] == entry["model"] and m["has_api_key"])
            if entry.get("kind") != "main" and already and not same:
                continue
            self.store.update_line(line["id"], {"model": {
                "base_url": entry["base_url"], "model": entry["model"],
                "api_key": entry["api_key"],
                "allow_local": bool(entry.get("allow_local"))}})
            self.store.set_model_verified(line["id"], True)
            synced.append(line["name"])
        return synced

    def test_model_pool_entry(self, entry_id):
        """一键检测已保存的模型池 API；通过后自动同步到线。"""
        entry = model_pool_mod.get_entry_internal(self.store.root, entry_id)
        result = check_model(entry["base_url"], entry["api_key"],
                             entry["model"],
                             allow_local=bool(entry.get("allow_local")))
        corrected = ""
        if not result["ok"] and "模型列表中没有" in result.get("detail", ""):
            # 服务连通但配置模型名不在列表（如 AMD 模型改名）：
            # 自动改用列表里最合适的对话模型再检测，不让用户猜名。
            try:
                pool = model_pool_mod.fetch_models(self.store.root, entry_id)
                pub = next((e for e in pool["entries"]
                            if e["id"] == entry_id), {})
                chat = [m["id"] for m in pub.get("available_models") or []
                        if m.get("chat_capable") is not False]
                if chat:
                    best = max(chat, key=lambda mid: model_pool_mod.score_model(
                        mid, "general", "normal")[0])
                    retry = check_model(
                        entry["base_url"], entry["api_key"], best,
                        allow_local=bool(entry.get("allow_local")))
                    if retry["ok"]:
                        corrected = best
                        result = retry
                        result["detail"] += (
                            f"；配置模型 {entry['model']} 不在服务商列表，"
                            f"已自动改用 {best}")
            except Exception:
                pass
        pool = model_pool_mod.record_connectivity(
            self.store.root, entry_id, bool(result["ok"]),
            result.get("detail", ""), model=corrected or None)
        synced = []
        if result["ok"]:
            fresh = model_pool_mod.get_entry_internal(
                self.store.root, entry_id)
            synced = self._sync_pool_entry_to_lines(fresh)
        pool["connectivity_result"] = {
            "ok": bool(result["ok"]), "entry_id": entry_id,
            "detail": result.get("detail", ""),
            "synced_lines": synced,
            "corrected_model": corrected,
        }
        return pool

    def save_model_pool_entry(self, body):
        """保存模型池条目后自动连通性检测 + 同步到线（v1.7.1）。

        检测失败不回滚保存：状态明确标检测失败及原因，可一键重测。
        """
        before = {e["id"] for e in
                  model_pool_mod.public_pool(self.store.root)["entries"]}
        pool = model_pool_mod.save_entry(self.store.root, body or {})
        entry_id = str((body or {}).get("id") or "").strip()
        if not entry_id:
            new = [e for e in pool["entries"] if e["id"] not in before]
            entry_id = new[0]["id"] if new else ""
        if entry_id:
            try:
                return self.test_model_pool_entry(entry_id)
            except Exception as e:  # 检测异常不吞保存结果
                pool = model_pool_mod.record_connectivity(
                    self.store.root, entry_id, False,
                    f"自动检测异常：{type(e).__name__}，请点一键重新检测")
                pool["connectivity_result"] = {
                    "ok": False, "entry_id": entry_id,
                    "detail": f"自动检测异常：{type(e).__name__}",
                    "synced_lines": [], "corrected_model": ""}
                return pool
        return pool

    def model_pool_test(self, body):
        sensitive = bool((body or {}).get("sensitive"))
        category = (body or {}).get("category") or None
        result = model_pool_mod.call_chat(
            self.store.root,
            [{"role": "user", "content": "只回复两个字：就绪"}],
            sensitive=sensitive, purpose="模型池连通性测试",
            task_text=str((body or {}).get("task_text") or ""),
            category=category,
            transport=integrations_mod.chat_transport(self.store.root))
        return {"ok": True, "entry_name": result["entry_name"],
                "kind": result["kind"], "model": result["model"],
                "category": result["category"],
                "category_label": result["category_label"],
                "dispatch_reason": result["dispatch_reason"],
                "locked": result["locked"],
                "switches": result["switches"],
                "reply": result["content"][:50],
                "note": "真实调用成功；实际模型与调配理由见上，"
                        "切换记录见下方日志"}

    def dashboard(self):
        store = self.store
        lines, anomalies, active_tasks = [], [], []
        for line in store.list_lines():
            task_list = tasks_mod.list_tasks(store, line["id"])
            counts = {s: 0 for s in tasks_mod.TASK_STATUSES}
            for t in task_list:
                counts[t["status"]] = counts.get(t["status"], 0) + 1
            for t in task_list:
                if t["status"] in ("running", "review", "rejected") or \
                        (t["status"] == "pending" and t.get("error")):
                    active_tasks.append({
                        "id": t["id"], "line_id": line["id"],
                        "line_name": line["name"], "title": t["title"],
                        "assignee_role": t.get("assignee_role", ""),
                        "status": t["status"],
                        "progress": progress_mod.task_progress(t)})
            budget = guardrails.budget_status(store, line["id"])
            lines.append({**line, "task_counts": counts,
                          "task_total": len(task_list),
                          "task_count": len(task_list),
                          "over_budget": budget["over_budget"],
                          "has_unknown_costs": budget["has_unknown_costs"]})
            if budget["over_budget"]:
                anomalies.append({"line_id": line["id"], "type": "over_budget",
                                  "detail": f"线「{line['name']}」今日已知成本超预算，已自动停线"})
            if budget["has_unknown_costs"]:
                anomalies.append({"line_id": line["id"], "type": "unknown_costs",
                                  "detail": f"线「{line['name']}」{budget['cost_note']}"})
            if counts.get("rejected"):
                anomalies.append({"line_id": line["id"], "type": "rejected_tasks",
                                  "detail": f"线「{line['name']}」有 {counts['rejected']} 个任务被审查打回"})
        return {
            "lines": lines,
            "pending_approvals": approvals.pending_count(store),
            "failed_approvals": approvals.failed_count(store),
            "spent_today_cny": round(sum(l["spent_today_cny"] for l in lines), 4),
            "anomalies": anomalies,
            "active_tasks": active_tasks[:30],
            "setup": setup_status(store, self.project_root,
                                      auth=self.auth_info()),
            "data_dir": str(store.root),
        }

    def generate_roles(self, body):
        biz = role_generator.parse_business(body or {})
        # 只用用户明确选择的已验证模型线，绝不跨线借用 Key（隔离口径）
        model_line_id = (body or {}).get("model_line_id") or biz.get("line_id")
        model_config = None
        model_info = None
        if model_line_id:
            full = self.store.get_line(model_line_id)  # 不存在则 404
            internal = self.store.get_line_config_internal(model_line_id)
            m = full["model"]
            if m["verified"] and m["has_api_key"] and m["base_url"] \
                    and m["model"]:
                model_config = {
                    "base_url": internal["model"]["base_url"],
                    "model": internal["model"]["model"],
                    "api_key": internal["model"].get("api_key", ""),
                    "allow_local": bool(
                        internal["model"].get("allow_local"))}
                model_info = {"line_id": model_line_id,
                              "line_name": full["name"],
                              "model": m["model"],
                              "base_url": m["base_url"]}
        pool_config = None
        if model_config is None and (body or {}).get("use_pool") is True:
            pool_config = self.pool_model_config("岗位生成")
            model_config = pool_config
        result = role_generator.generate_roles(biz, model_config)
        if pool_config and result["method"] == "model":
            used = getattr(pool_config["_caller"], "used", {})
            result["model_info"] = {
                "pool": True,
                "entry_name": used.get("entry_name",
                                       pool_config["_pool_entry"]),
                "switches": used.get("switches", [])}
            result["method_label"] += "（经模型池路由，免费优先自动切换）"
        if model_info and result["method"] == "model":
            result["model_info"] = model_info
            guardrails.log_event(
                self.store, model_line_id, "model_role_generation",
                input_summary=f"用本线模型 {model_info['model']} 生成岗位方案"
                              f"（{len(result['roles'])} 个岗位）",
                detail="业务内容已发送至该线配置的模型服务商；"
                       "费用由该线模型账号承担")
        result["business"] = {k: biz[k] for k in
                              ("name", "goal", "description", "process",
                               "inputs", "channel", "forbidden",
                               "acceptance")}
        c = charter_mod.parse_charter({**biz, **(body or {})})
        domain = optimizer_mod.detect_domain(
            " ".join([c["goal"], c["deliverable"], c["description"]]))
        result["roles"] = optimizer_mod.enhance_roles(
            result["roles"], domain)
        result["charter"] = charter_mod.build_charter(c, result["roles"])
        result["quality"] = charter_mod.score_charter(c, result["roles"])
        result["validation"] = charter_mod.validate_roles_plan(
            result["roles"])
        result["trial_task"] = charter_mod.trial_task_preview(
            c, result["roles"])
        return result

    def line_wizard_optimize(self, body):
        body = body or {}
        c = charter_mod.parse_charter(body)
        roles = body.get("roles") if isinstance(
            body.get("roles"), list) else None
        model_config = None
        model_line_id = body.get("model_line_id")
        if model_line_id:
            full = self.store.get_line(model_line_id)
            internal = self.store.get_line_config_internal(model_line_id)
            m = full["model"]
            if m["verified"] and m["has_api_key"] and m["base_url"] \
                    and m["model"]:
                model_config = {
                    "base_url": internal["model"]["base_url"],
                    "model": internal["model"]["model"],
                    "api_key": internal["model"].get("api_key", ""),
                    "allow_local": bool(
                        internal["model"].get("allow_local"))}
                guardrails.log_event(
                    self.store, model_line_id, "model_charter_optimize",
                    input_summary="白话优化：业务内容已发送至该线模型服务商",
                    detail="费用由该线模型账号承担；优化结果经防编造校验")
        if model_config is None and body.get("use_pool") is True:
            model_config = self.pool_model_config("白话优化")
        result = optimizer_mod.optimize(c, roles, model_config)
        if model_config and model_config.get("_caller") \
                and result.get("method") == "model":
            used = getattr(model_config["_caller"], "used", {})
            result["pool_info"] = {
                "entry_name": used.get("entry_name",
                                       model_config["_pool_entry"]),
                "switches": used.get("switches", [])}
            result["method_label"] = (
                "模型优化（经模型池路由："
                + str(result["pool_info"]["entry_name"])
                + "，免费优先自动切换）")
        return result

    # ----- 新建线向导：评分 / 模板 / 建线（防跑偏） -----
    def line_wizard_score(self, body):
        body = body or {}
        c = charter_mod.parse_charter(body)
        roles = body.get("roles") if isinstance(
            body.get("roles"), list) else None
        return {"quality": charter_mod.score_charter(c, roles),
                "validation": charter_mod.validate_roles_plan(roles)
                if roles else None,
                "charter": charter_mod.build_charter(c, roles),
                "trial_task": charter_mod.trial_task_preview(c, roles)
                if roles else None}

    def line_wizard_create(self, body):
        body = body or {}
        c = charter_mod.parse_charter(body)
        if not c["name"]:
            raise ValidationError("请填写业务线名称")
        roles = body.get("roles")
        if not isinstance(roles, list) or not roles:
            raise ValidationError("岗位方案为空：请先自动生成岗位并预览确认")
        validation = charter_mod.validate_roles_plan(roles)
        if not validation["ok"]:
            raise ValidationError(
                "岗位方案未通过防跑偏校验，已拒绝创建："
                + "；".join(validation["errors"]))
        tasks_mod.validate_roles(roles)
        quality = charter_mod.score_charter(c, roles)
        if quality["total"] < 40 and body.get("confirm_low_quality") is not True:
            raise ValidationError(
                f"建线质量仅 {quality['total']} 分（差）：目标/交付物/验收"
                "至少补齐两项再建，否则容易跑偏。如确要先建，"
                "请在向导里勾选「我知道质量低，仍要创建」。")
        # 建线前全量预校验能力包选择（包存在+岗位存在），
        # 任一坏整体拒绝，不建半成品线
        selections = body.get("capability_packs")
        if selections is not None and not isinstance(selections, list):
            raise ValidationError("capability_packs 必须是列表")
        role_keys = set()
        for r in roles:
            role_keys.update({r.get("name"), r.get("role"), r.get("id")})
        for sel in selections or []:
            if not isinstance(sel, dict):
                raise ValidationError("能力包选择每项必须是对象")
            pack = cap_mod.get_pack(self.store.root, sel.get("pack_id", ""))
            role_name = sel.get("role") or ""
            if role_name and role_name not in role_keys and \
                    tasks_mod.ROLE_ALIASES.get(role_name) not in role_keys:
                raise ValidationError(
                    f"岗位方案中没有岗位「{role_name}」，能力包"
                    f"「{pack['name']}」赋予已拒绝，整线未创建")
        charter = charter_mod.build_charter(c, roles)
        template = body.get("template") or c["template_key"] or "blank"
        if template not in ("blank", "invoice_ocr", "ecommerce_content",
                            "research_report"):
            template = "blank"
        line = self.store.create_line(
            name=c["name"], goal=c["goal"] or c["deliverable"],
            template=template,
            budget_daily_cny=c["budget_daily_cny"]
            if c["budget_daily_cny"] is not None else 20,
            acceptance=charter["acceptance"], charter=charter,
            roles=roles)
        try:
            trial = None
            if body.get("create_trial_task") is True:
                preview = charter_mod.trial_task_preview(c, roles)
                trial = tasks_mod.create_task(
                    self.store, line["id"], title=preview["title"],
                    goal=preview["goal"],
                    assignee_role=preview["assignee_role"],
                    input={"trial": True,
                           "note": "试运行任务单：确认分工与交付物后再运行"},
                    acceptance=preview["acceptance"],
                    deliverable=preview["deliverable"])
            cap_assigned = []
            if selections:
                cap_assigned = cap_mod.assign_packs(
                    self.store, line["id"], selections)["assigned"]
            enabled = False
            if body.get("enable") is True:
                line = self.store.start_line(line["id"])
                enabled = True
        except Exception:
            # 建线事务性：试运行/赋包/启用任一步失败回滚整条线
            try:
                self.store.delete_line(line["id"])
            except Exception:  # noqa: BLE001
                pass
            raise
        # 自动安装触发是非关键后置动作：失败如实记录不回滚已建线
        try:
            auto_packs = autoinstall_mod.trigger_pack_installs(
                self.store, line["id"], selections or [])
        except Exception as e:  # noqa: BLE001
            auto_packs = {"auto_install": True, "jobs": [],
                          "message": f"自动安装触发失败：{type(e).__name__}"}
        try:
            auto_mcp = autoinstall_mod.trigger_mcp_for_line(
                self.store, line["id"],
                " ".join(str(c.get(k) or "") for k in
                         ("name", "goal", "deliverable", "description",
                          "inputs")) + " " + " ".join(
                             c.get("process_steps") or []),
                roles)
        except Exception as e:  # noqa: BLE001
            auto_mcp = {"recommendations": [], "jobs": [],
                        "message": f"MCP 推荐触发失败：{type(e).__name__}"}
        guardrails.log_event(
            self.store, line["id"], "line_created_via_wizard",
            input_summary=f"新建线「{c['name']}」质量评分 "
                          f"{quality['total']}（{quality['grade']}）",
            detail="线宪章已落库；试运行任务"
                   + ("已创建（排队）" if trial else "未创建")
                   + ("；已启用" if enabled else "；未启用，等确认后开开关"))
        return {"line": self.store.get_line(line["id"]),
                "quality": quality, "validation": validation,
                "charter": charter, "trial_task": trial,
                "capability_packs": cap_assigned,
                "autoinstall": {"packs": auto_packs, "mcp": auto_mcp},
                "enabled": enabled}

    # ----- 3D 办公室状态（岗位数动态，状态全部来自真实后端数据） -----
    def run_sample_ledger(self, body):
        line_id = (body or {}).get("line_id")
        if line_id:
            self.store.require_line(line_id)
            out_dir = self.store.line_dir(line_id) / "artifacts" \
                / "sample-invoice-ledger"
        else:
            out_dir = self.store.root / "sample-invoice-ledger"
        with self._sample_lock:
            self._sample_state = {
                "running": True, "line_id": line_id,
                "started_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        try:
            result = invoice.run_sample(out_dir)
        finally:
            with self._sample_lock:
                self._sample_state = {"running": False, "line_id": None,
                                      "started_at": None}
        if line_id:
            guardrails.log_event(
                self.store, line_id, "sample_invoice_ledger_run",
                input_summary="样品发票台账自检（本地校验引擎，样品数据）",
                artifacts=result["artifact_paths"])
        return result

    def office_status(self):
        """聚合办公室场景所需真实状态。

        岗位不固定：每条线实际分配几个岗位就返回几个 role_states。
        状态推导只用真实任务/审批/样品运行标记，绝不假忙碌：
        busy=有 running 任务；attention=待审查/待审批/被打回待处理；
        failed=执行失败待重试；celebrate=120 秒内刚完成；
        queued=有待处理/等审查；offline=线已停止；idle=空闲。
        """
        store = self.store
        dash = self.dashboard()
        pending = approvals.list_approvals(store, status="pending")
        with self._sample_lock:
            sample = dict(self._sample_state)
        now = time.time()
        lines_out = []
        for line in dash["lines"]:
            roles = tasks_mod.list_roles(store, line["id"])
            task_list = tasks_mod.list_tasks(store, line["id"])
            line_logs = guardrails.list_logs(store, line["id"], limit=100)
            slim_tasks = [{
                "id": t["id"], "title": t["title"],
                "assignee_role": t.get("assignee_role", ""),
                "status": t["status"], "error": t.get("error", ""),
                "review_comment": t.get("review_comment", ""),
                "manual": bool(t.get("manual")),
                "priority": t.get("priority") or "normal",
                "deliverable": t.get("deliverable", ""),
                "created_at": t.get("created_at", ""),
                "updated_at": t.get("updated_at", ""),
                "progress": progress_mod.task_progress(t, line_logs),
            } for t in task_list]
            line_pending = [a for a in pending
                            if (a.get("payload") or {}).get("line_id")
                            == line["id"]
                            or (a.get("payload") or {}).get("from_line")
                            == line["id"]
                            or (a.get("payload") or {}).get("to_line")
                            == line["id"]]
            role_states = []
            has_production = any(
                r.get("role") == "production" or r.get("name") == "制作"
                for r in roles)
            for role_index, role in enumerate(roles):
                keys = {role.get("role"), role.get("name"), role.get("id")}
                keys.discard("")
                keys.discard(None)
                mine = [t for t in task_list
                        if t.get("assignee_role")
                        and t.get("assignee_role") in keys]
                state, label, task_id = "idle", "空闲待命", None
                running = [t for t in mine if t["status"] == "running"]
                rejected = [t for t in mine if t["status"] == "rejected"]
                failed = [t for t in mine
                          if t["status"] == "pending" and t.get("error")]
                in_review = [t for t in task_list
                             if t["status"] == "review"]
                my_review = [t for t in mine if t["status"] == "review"]
                done_recent = []
                for t in mine:
                    if t["status"] != "done":
                        continue
                    try:
                        ts = time.mktime(time.strptime(
                            t.get("updated_at", ""), "%Y-%m-%dT%H:%M:%S"))
                    except (ValueError, OverflowError):
                        continue
                    if 0 <= now - ts <= 120:
                        done_recent.append(t)
                queued = [t for t in mine if t["status"] == "pending"
                          and not t.get("error")]
                is_review_role = role.get("role") == "review" or \
                    role.get("name") == "审查"
                is_controller = role.get("role") == "controller" or \
                    role.get("name") == "总控"
                sample_here = sample["running"] and \
                    sample.get("line_id") == line["id"] and \
                    (role.get("role") == "production"
                     or role.get("name") == "制作"
                     or (not has_production and role_index == 0))
                if running:
                    t = running[0]
                    state, task_id = "busy", t["id"]
                    label = ("人工执行中：" if t.get("manual")
                             else "执行中：") + t["title"]
                elif sample_here:
                    state = "busy"
                    label = "样品台账校验中（本地计算，非智能体执行）"
                elif is_review_role and in_review:
                    t = in_review[0]
                    state, task_id = "attention", t["id"]
                    label = f"待审查 {len(in_review)} 个任务：{t['title']}"
                elif rejected:
                    t = rejected[0]
                    state, task_id = "attention", t["id"]
                    label = "任务被打回待修改：" + t["title"]
                elif failed:
                    t = failed[0]
                    state, task_id = "failed", t["id"]
                    label = "执行失败待重试：" + t["title"]
                elif is_controller and line_pending:
                    state = "attention"
                    label = f"{len(line_pending)} 个审批待处理"
                elif done_recent:
                    t = max(done_recent, key=lambda x: x.get("updated_at", ""))
                    state, task_id = "celebrate", t["id"]
                    label = "刚完成：" + t["title"]
                elif my_review:
                    t = my_review[0]
                    state, task_id = "queued", t["id"]
                    label = "等待审查：" + t["title"]
                elif queued:
                    t = queued[0]
                    state, task_id = "queued", t["id"]
                    label = f"待处理 {len(queued)} 个任务：{t['title']}"
                elif line["status"] != "running":
                    state, label = "offline", "线已停止"
                if line["status"] != "running" and state not in (
                        "busy", "offline"):
                    label += "（线已停止，不会执行）"
                role_states.append({
                    "role_id": role["id"], "role": role.get("role", ""),
                    "name": role.get("name", ""),
                    "responsibility": role.get("responsibility", ""),
                    "avatar": role.get("avatar") or {},
                    "state": state, "label": label, "task_id": task_id,
                    "progress": progress_mod.task_progress(
                        next((t for t in task_list if t["id"] == task_id), {})
                    ) if task_id else None,
                    "task_counts": {
                        st: sum(1 for t in mine if t["status"] == st)
                        for st in tasks_mod.TASK_STATUSES},
                })
            role_keys = set()
            for r in roles:
                role_keys.update({r.get("role"), r.get("name"), r.get("id")})
            role_keys.discard("")
            unassigned = [t for t in task_list
                          if not t.get("assignee_role")
                          or t.get("assignee_role") not in role_keys]
            lines_out.append({
                **line, "roles": role_states,
                # 只回最近 30 条任务，防历史增长拖垮轮询
                "tasks": sorted(slim_tasks,
                                key=lambda t: t["updated_at"])[-30:],
                "flow": progress_mod.line_flow(roles, task_list),
                "pending_approvals": len(line_pending),
                "unassigned_tasks": len(unassigned),
                "unassigned_running": sum(
                    1 for t in unassigned if t["status"] == "running"),
                "health": ops_mod.line_health(store, line),
            })
        return {
            "lines": lines_out,
            "pending_approvals": dash["pending_approvals"],
            "failed_approvals": dash["failed_approvals"],
            "spent_today_cny": dash["spent_today_cny"],
            "anomalies": dash["anomalies"],
            "setup": dash["setup"], "data_dir": dash["data_dir"],
            "sample": sample,
            "overview": ops_mod.overview(store, dash["setup"]),
            "server_time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }


# ---------- HTTP 层 ----------

_STATIC_CACHE = {}
_STATIC_CACHE_LOCK = threading.Lock()
_GZIP_TYPES = ("text/", "application/javascript", "application/json",
               "image/svg+xml")


def _static_etag_gzip(target, data):
    """返回 (etag, gzip_bytes|None)，结果按文件版本缓存。"""
    stat = target.stat()
    key = (str(target), stat.st_mtime_ns, stat.st_size)
    with _STATIC_CACHE_LOCK:
        hit = _STATIC_CACHE.get(key)
    if hit:
        return hit
    etag = '"' + hashlib.sha256(data).hexdigest() + '"'
    gz = gzip.compress(data, compresslevel=6, mtime=0) \
        if len(data) >= 1024 else None
    with _STATIC_CACHE_LOCK:
        if len(_STATIC_CACHE) > 64:
            _STATIC_CACHE.clear()
        _STATIC_CACHE[key] = (etag, gz)
    return etag, gz


_SECURITY_HEADERS = [
    ("Content-Security-Policy",
     "default-src 'self'; script-src 'self'; "
     "style-src 'self' 'unsafe-inline'; "
     "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
     "frame-ancestors 'none'; "
     "base-uri 'none'; form-action 'self'"),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
]


def make_handler(app):

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "MultiLineAgent"
        sys_version = ""
        timeout = 15

        def log_message(self, fmt, *args):
            # http 日志默认写文件不刷屏（无黑框启动时也不污染控制台）；
            # 故障排查时设 MLA_HTTP_LOG=stderr 可回显到控制台。
            path = urllib.parse.urlparse(self.path).path
            line = f"[http] {self.command} {path}\n"
            import os
            if os.environ.get("MLA_HTTP_LOG") == "stderr":
                sys.stderr.write(line)
                return
            try:
                if app.store is None:
                    return
                log_dir = Path(app.store.root) / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                log_file = log_dir / "http.log"
                if log_file.exists() and log_file.stat().st_size > 2_000_000:
                    log_file.write_text("", encoding="utf-8")
                with open(log_file, "a", encoding="utf-8") as fh:
                    fh.write(line)
            except OSError:
                pass

        # ----- 基础 -----
        _pending_cookie = None

        def _send_bytes(self, code, data, ctype, extra_headers=None):
            extra = dict(extra_headers or {})
            self.send_response(code)
            if ctype:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in _SECURITY_HEADERS:
                if k not in extra:
                    self.send_header(k, v)
            for k, v in extra.items():
                self.send_header(k, v)
            if code >= 400:
                # 错误响应可能未读完请求体，关闭连接防 keep-alive 错位
                self.send_header("Connection", "close")
                self.close_connection = True
            if self._pending_cookie:
                self.send_header("Set-Cookie", self._pending_cookie)
                self._pending_cookie = None
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _send_json(self, code, body):
            data = json.dumps(body, ensure_ascii=False,
                              default=str).encode("utf-8")
            self._send_bytes(code, data, "application/json; charset=utf-8")

        def _read_json(self):
            if self.headers.get("Transfer-Encoding"):
                raise ValidationError("不支持 Transfer-Encoding 请求体")
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                return {}
            try:
                length = int(raw_length)
            except ValueError:
                raise ValidationError("Content-Length 不合法") from None
            if length < 0:
                raise ValidationError("Content-Length 不合法")
            if length > MAX_BODY_BYTES:
                # 有界排空请求体再返回 413，避免客户端写管道破裂/连接错位
                remaining = min(length, MAX_BODY_BYTES * 4)
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                self.close_connection = True
                raise PayloadTooLargeError(
                    f"请求体过大（上限 {MAX_BODY_BYTES // 1024 // 1024}MB）")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            if not raw:
                return {}

            def _reject_constant(value):
                raise ValidationError(
                    f"请求体包含非法数值 {value}（NaN/Infinity 不允许）")

            try:
                body = json.loads(raw.decode("utf-8"),
                                  parse_constant=_reject_constant)
            except ValidationError:
                raise
            except (ValueError, UnicodeDecodeError):
                raise ValidationError("请求体不是合法 JSON") from None
            if not isinstance(body, (dict, list)):
                raise ValidationError("请求体必须是 JSON 对象")
            return body

        # ----- CSRF / Origin / Host / 令牌 -----
        def _host_ok(self):
            host = self.headers.get("Host") or ""
            parsed = urllib.parse.urlparse(f"//{host}")
            hostname = (parsed.hostname or "").lower()
            if hostname not in LOOPBACK_HOSTS:
                return False
            try:
                port = parsed.port
            except ValueError:
                return False
            return port is None or port == self.server.server_address[1]

        def _origin_ok(self):
            for header in ("Origin", "Referer"):
                value = self.headers.get(header)
                if not value:
                    continue
                parsed = urllib.parse.urlparse(value)
                hostname = (parsed.hostname or "").lower()
                if parsed.scheme != "http" or hostname not in LOOPBACK_HOSTS:
                    return False
                try:
                    port = parsed.port or 80
                except ValueError:
                    return False
                if port != self.server.server_address[1]:
                    return False
            return True

        def _session_id(self):
            cookie = self.headers.get("Cookie") or ""
            for part in cookie.split(";"):
                name, _, value = part.strip().partition("=")
                if name == "mla_session":
                    return value
            return ""

        def _read_authenticated(self):
            """敏感 GET / 首页注入的认证：令牌头、会话 cookie 或
            启动器秘密头任一有效。"""
            return (app.check_token(self.headers.get("X-MLA-Token"))
                    or app.check_session(self._session_id())
                    or app.check_boot_secret(
                        self.headers.get("X-MLA-Boot-Secret")))

        def _validate_request(self, method):
            """返回 (code, error_body) 或 None（通过）。"""
            if not self._host_ok():
                return 403, {"error": "Host 不合法：只接受 127.0.0.1/localhost 访问"}
            if not self._origin_ok():
                return 403, {"error": "Origin/Referer 跨源，已拒绝（防 CSRF）"}
            path = self.path.split("?")[0].rstrip("/") or "/"
            if method == "GET" and path.startswith("/api/") \
                    and path not in PUBLIC_GET_PATHS \
                    and not self._read_authenticated():
                # 敏感 GET（backup/export、lines export、logs、
                # approvals、search 等）默认全部要求令牌；前端在
                # GET 上同样带 X-MLA-Token 头即可
                return 403, {"error": "敏感接口需要本地令牌：请在请求头带 "
                                      "X-MLA-Token（从软件首页获取）"}
            if method in ("POST", "PUT", "DELETE", "PATCH"):
                ctype = (self.headers.get("Content-Type") or "") \
                    .split(";")[0].strip().lower()
                is_upload = (method == "POST"
                             and (path.endswith("/materials")
                                  or path == "/api/knowledge/import"))
                if ctype != "application/json" and not (
                        is_upload and ctype == "application/octet-stream"):
                    return 415, {"error": "写接口要求 Content-Type: application/json"}
                if path == "/api/auth/session" and method == "POST":
                    return None  # 秘密换会话的引导接口，秘密在 _api 校验
                token = self.headers.get("X-MLA-Token") or ""
                if not app.check_token(token):
                    return 403, {"error": "缺少或无效的本地令牌 X-MLA-Token；"
                                          "请从软件首页打开界面后重试"}
            return None

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PUT(self):
            self._dispatch("PUT")

        def do_DELETE(self):
            self._dispatch("DELETE")

        def do_PATCH(self):
            self._dispatch("PATCH")

        def do_HEAD(self):
            self._dispatch("HEAD")

        def do_OPTIONS(self):
            self._dispatch("OPTIONS")

        def _dispatch(self, method):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = urllib.parse.parse_qs(parsed.query)
            try:
                blocked = self._validate_request(method)
                if blocked:
                    self._send_json(*blocked)
                    return
                if method in ("HEAD", "OPTIONS", "PATCH"):
                    self._send_json(405, {"error": f"不支持的方法：{method}"})
                    return
                if path.startswith("/api/") and path not in (
                        "/api/health", "/api/version", "/api/auth/session",
                        "/api/auth/bootstrap", "/api/auth/token") \
                        and app.store is None:
                    st = app.startup_status()
                    self._send_json(503, {"error": "后端正在初始化",
                                          "startup": st})
                    return
                if path == "/api/auth/bootstrap" and method == "GET":
                    code_value = (query.get("code") or [""])[0]
                    if not app.consume_bootstrap_code(code_value):
                        self._send_json(403, {
                            "error": "引导码无效或已使用，请关闭窗口后"
                                     "重新双击软件图标启动"})
                        return
                    session_id = app.create_session()
                    self._pending_cookie = (
                        f"mla_session={session_id}; HttpOnly; "
                        "SameSite=Strict; Path=/; Max-Age=43200")
                    self._send_bytes(302, b"", None,
                                     {"Location": "/"})
                elif method == "GET" and path.startswith(
                        "/api/knowledge/thumb/"):
                    got = knowledge_mod.thumb_bytes(
                        app.store.root,
                        urllib.parse.unquote(path.rsplit("/", 1)[-1]))
                    if not got:
                        self._send_json(404, {"error": "缩略图不存在"})
                    else:
                        self._send_bytes(200, got[0], got[1],
                                         {"Cache-Control": "private, max-age=3600"})
                elif method == "GET" and path == \
                        "/api/operations/results/file":
                    data, ctype, fname = ops_mod.result_file(
                        app.store,
                        (query.get("line_id") or [""])[0],
                        (query.get("task_id") or [""])[0],
                        (query.get("name") or [""])[0])
                    disp = "inline; filename*=UTF-8''" + \
                        urllib.parse.quote(fname)
                    self._send_bytes(200, data, ctype,
                                     {"Content-Disposition": disp,
                                      "Cache-Control": "private, no-store"})
                elif path.startswith("/api/"):
                    code, body = self._api(method, path, query)
                    self._send_json(code, body)
                elif method == "GET":
                    self._static(path)
                else:
                    self._send_json(404, {"error": "接口不存在"})
            except approvals.ApprovalExecutionError as e:
                self._send_json(409, {"error": str(e), "approval": e.approval})
            except KeyError as e:
                self._send_json(404, {"error": str(e).strip("'")})
            except knowledge_mod.KnowledgeUnavailableError as e:
                self._send_json(503, {"error": str(e),
                                      "repair_available": True})
            except sqlite3.OperationalError as e:
                locked = "lock" in str(e).lower() or "busy" in str(e).lower()
                self._send_json(503, {"error": (
                    "数据库正忙（可能正在吸收资料），资料没有丢失，"
                    "请稍等后重新加载，或重启软件后再试。" if locked else
                    "数据库暂时无法读取，资料没有丢失，"
                    "请点一键修复或重启软件后再试。"),
                    "repair_available": True})
            except sqlite3.IntegrityError:
                self._send_json(409, {"error": "数据冲突（重复 id 或唯一约束），请修改后重试"})
            except (ValidationError, ConflictError, PermissionDeniedError,
                    PayloadTooLargeError) as e:
                self._send_json(getattr(e, "status_code", 400),
                                {"error": str(e)})
            except ValueError as e:
                self._send_json(400, {"error": str(e)})
            except BrokenPipeError:
                pass
            except Exception as e:  # noqa: BLE001 不回栈、不回密钥
                self._send_json(500, {"error": f"服务器内部错误：{type(e).__name__}"})

        def _static(self, path):
            rel = "index.html" if path == "/" else path.lstrip("/")
            if rel.startswith("static/"):
                rel = rel[len("static/"):]
            target = (app.static_dir / rel).resolve()
            if app.static_dir.resolve() not in target.parents \
                    and target != app.static_dir.resolve():
                self._send_json(404, {"error": "文件不存在"})
                return
            if not target.is_file():
                self._send_json(404, {"error": f"静态文件不存在：{rel}"})
                return
            data = target.read_bytes()
            ctype = mimetypes.guess_type(str(target))[0] \
                or "application/octet-stream"
            if ctype.startswith("text/") or ctype == "application/javascript":
                ctype += "; charset=utf-8"
            if rel == "index.html":
                html = data.decode("utf-8", "replace")
                # 管理面提示 + 认证模式 meta（前端据此提示）
                notice = MANAGEMENT_NOTICE.replace('"', "&quot;")
                meta = (f'<meta name="mla-auth-mode" '
                        f'content="{app.auth_mode}">'
                        f'<meta name="mla-management-notice" '
                        f'content="{notice}">')
                # 令牌注入：开发模式（无启动器秘密）保留注入；
                # 有秘密时仅已认证（会话/秘密/令牌）才注入，
                # 未认证首页拿不到令牌
                if not app.boot_secret or self._read_authenticated():
                    meta += (f'<meta name="mla-token" '
                             f'content="{app.local_token}">')
                    placeholder = '<meta name="mla-token" content="">'
                    if placeholder in html:
                        html = html.replace(
                            placeholder,
                            f'<meta name="mla-token" '
                            f'content="{app.local_token}">', 1)
                        meta = meta.split('<meta name="mla-token"')[0]
                if "</head>" in html:
                    html = html.replace("</head>", meta + "</head>", 1)
                else:
                    html = meta + html
                data = html.encode("utf-8")
                # 首页含每实例令牌，绝不缓存（默认 no-store）
                self._send_bytes(200, data, ctype)
                return
            etag, gz = _static_etag_gzip(target, data)
            headers = {"ETag": etag,
                       "Cache-Control": "private, no-cache",
                       "Vary": "Accept-Encoding"}
            inm = (self.headers.get("If-None-Match") or "").strip()
            candidates = [c.strip().removeprefix("W/")
                          for c in inm.split(",") if c.strip()]
            if etag in candidates or "*" in candidates:
                self._send_bytes(304, b"", None, headers)
                return
            accept = self.headers.get("Accept-Encoding") or ""
            if gz is not None and "gzip" in accept.lower() \
                    and ctype.split(";")[0].startswith(_GZIP_TYPES):
                headers["Content-Encoding"] = "gzip"
                self._send_bytes(200, gz, ctype, headers)
                return
            self._send_bytes(200, data, ctype, headers)

        # ----- API 路由 -----
        def _api(self, method, path, query):
            seg = [urllib.parse.unquote(s) for s in path.split("/") if s]
            if (method == "POST" and len(seg) == 4
                    and seg[:2] == ["api", "lines"] and seg[3] == "materials"):
                return self._upload_material(seg[2], query)
            if method == "POST" and seg == ["api", "knowledge", "import"]:
                return self._upload_knowledge(query)
            body = self._read_json() if method in ("POST", "PUT", "DELETE") \
                else {}
            if isinstance(body, list):
                if len(seg) == 4 and seg[:2] == ["api", "lines"] \
                        and seg[3] == "roles" and method == "PUT":
                    return self._line_api(method, seg, body)
                raise ValidationError("请求体必须是 JSON 对象")

            if seg == ["api", "auth", "session"] and method == "POST":
                # 启动器秘密换会话：秘密经 X-MLA-Boot-Secret 头或
                # body.boot_secret 传入；成功下发 HttpOnly 会话
                # cookie 并返回本实例令牌（前端存内存带头使用）
                secret = self.headers.get("X-MLA-Boot-Secret") or \
                    (body.get("boot_secret") if isinstance(body, dict)
                     else "")
                if app.boot_secret and not app.check_boot_secret(secret):
                    return 403, {"error": "启动器秘密不正确，已拒绝发放令牌"}
                session_id = app.create_session()
                self._pending_cookie = (
                    f"mla_session={session_id}; HttpOnly; "
                    "SameSite=Strict; Path=/; Max-Age=43200")
                return 200, {"token": app.local_token,
                             "auth": app.auth_info()}
            if seg == ["api", "auth", "token"] and method == "GET":
                # 令牌接口：有启动器秘密时需秘密/会话/已有令牌；
                # 无秘密开发模式保留发放并明示风险
                if app.boot_secret and not self._read_authenticated():
                    return 403, {"error": "需要启动器秘密 "
                                          "（X-MLA-Boot-Secret）或已认证会话"
                                          "才能获取本地令牌",
                                 "auth": app.auth_info()}
                return 200, {"token": app.local_token,
                             "auth": app.auth_info()}
            if seg == ["api", "health"] and method == "GET":
                st = app.startup_status()
                return (200 if st["ready"] else 503), st
            if seg == ["api", "version"] and method == "GET":
                info = version_info(app.store.root if app.store else None)
                info["ready"] = app.startup_status()["ready"]
                info["startup"] = app.startup_status()
                if not self._read_authenticated():
                    info.pop("data_dir", None)
                return 200, info
            if seg == ["api", "setup", "status"] and method == "GET":
                return 200, setup_status(app.store, app.project_root,
                                         auth=app.auth_info())
            if seg == ["api", "setup", "check-model"] and method == "POST":
                return 200, app.check_model_and_maybe_save(body)
            if seg == ["api", "setup", "sandbox"] and method == "GET":
                return 200, {"sandbox": sandbox_mod.public_settings(
                    app.store.get_sandbox_settings()),
                    "setup": setup_status(app.store, app.project_root,
                                      auth=app.auth_info())}
            if seg == ["api", "setup", "sandbox"] and method in ("PUT", "POST"):
                # 写接口已过 X-MLA-Token/CSRF 校验（_validate_request）
                return 200, app.update_sandbox(body)
            if seg == ["api", "setup", "theme"] and method == "GET":
                return 200, app.store.get_theme_settings()
            if seg == ["api", "setup", "theme"] and method in ("PUT", "POST"):
                return 200, app.store.update_theme_settings(body)
            if seg == ["api", "update", "status"] and method == "GET":
                return 200, updater_mod.status(app.store.root)
            if seg == ["api", "update", "config"] and method == "POST":
                return 200, updater_mod.save_config(app.store.root, body or {})
            if seg == ["api", "update", "check"] and method == "POST":
                return 200, updater_mod.check_update(app.store.root)
            if seg == ["api", "update", "install"] and method == "POST":
                return 202, updater_mod.install_update_async(
                    app.store.root, confirm=(body or {}).get("confirm") is True)
            if seg == ["api", "update", "restart"] and method == "POST":
                return 200, updater_mod.request_restart(app.store.root)
            if seg == ["api", "update", "hot-apply"] and method == "POST":
                return 200, updater_mod.request_hot_upgrade(app.store.root)
            if seg == ["api", "model-pool"] and method == "GET":
                return 200, model_pool_mod.public_pool(app.store.root)
            if seg == ["api", "model-pool", "entries"] and method == "POST":
                return 200, app.save_model_pool_entry(body or {})
            if seg == ["api", "model-pool", "settings"] and method == "POST":
                return 200, model_pool_mod.save_settings(app.store.root, body or {})
            if len(seg) == 4 and seg[:3] == ["api", "model-pool", "entries"] \
                    and method == "DELETE":
                return 200, model_pool_mod.delete_entry(app.store.root, seg[3])
            if seg == ["api", "model-pool", "test"] and method == "POST":
                return 200, app.model_pool_test(body or {})
            if len(seg) == 5 and seg[:3] == ["api", "model-pool",
                                             "entries"] \
                    and seg[4] == "refresh-models" and method == "POST":
                return 200, model_pool_mod.fetch_models(app.store.root, seg[3])
            if len(seg) == 5 and seg[:3] == ["api", "model-pool",
                                             "entries"] \
                    and seg[4] == "lock" and method == "POST":
                return 200, model_pool_mod.set_locked_model(
                    app.store.root, seg[3], (body or {}).get("locked_model"))
            if len(seg) == 5 and seg[:3] == ["api", "model-pool",
                                             "entries"] \
                    and seg[4] == "test-connectivity" and method == "POST":
                return 200, app.test_model_pool_entry(seg[3])
            if seg == ["api", "notifications"] and method == "GET":
                return 200, app.notifications()
            if seg == ["api", "search"] and method == "GET":
                return 200, app.global_search((query.get("q") or [""])[0])
            if seg == ["api", "cost-estimate"] and method == "POST":
                return 200, app.cost_estimate(body)
            if seg == ["api", "dashboard"] and method == "GET":
                return 200, app.dashboard()
            # ---- v1.5 运营中心 ----
            if seg == ["api", "operations", "overview"] and method == "GET":
                return 200, ops_mod.overview(
                    app.store, setup_status(app.store, app.project_root,
                                        auth=app.auth_info()))
            if seg == ["api", "operations", "diagnostics"] \
                    and method in ("GET", "POST"):
                return 200, ops_mod.diagnostics(
                    app.store, app.project_root,
                    setup_status(app.store, app.project_root,
                                 auth=app.auth_info()))
            if seg == ["api", "operations", "onboarding"] \
                    and method == "GET":
                return 200, ops_mod.onboarding(app.store)
            if seg == ["api", "operations", "onboarding"] \
                    and method == "POST":
                return 200, ops_mod.save_onboarding(app.store, body or {})
            if seg == ["api", "operations", "costs"] and method == "GET":
                try:
                    days = int((query.get("days") or ["7"])[0])
                except ValueError:
                    days = 7
                return 200, ops_mod.cost_board(app.store, days)
            if seg == ["api", "operations", "health"] and method == "GET":
                return 200, ops_mod.health_board(app.store)
            if seg == ["api", "operations", "results"] and method == "GET":
                return 200, ops_mod.list_results(app.store)
            if seg == ["api", "operations", "schedules"] \
                    and method == "GET":
                return 200, {"schedules": ops_mod.list_schedules(app.store)}
            if seg == ["api", "operations", "schedules"] \
                    and method == "POST":
                return 200, ops_mod.save_schedule(app.store, body or {})
            if len(seg) == 4 and seg[:3] == ["api", "operations",
                                             "schedules"] \
                    and method == "DELETE":
                return 200, ops_mod.delete_schedule(app.store, seg[3])
            if len(seg) == 5 and seg[:3] == ["api", "operations",
                                             "schedules"] \
                    and seg[4] == "run" and method == "POST":
                return 201, ops_mod.run_schedule_now(app.store, seg[3])
            if seg == ["api", "operations", "backup"] and method == "GET":
                return 200, ops_mod.backup_status(app.store)
            if seg == ["api", "operations", "backup"] \
                    and method == "POST":
                return 201, ops_mod.create_backup(app.store)
            if seg == ["api", "operations", "backup", "restore"] \
                    and method == "POST":
                return 201, ops_mod.restore_backup(app.store, body or {})
            if seg == ["api", "operations", "backup", "settings"] \
                    and method == "POST":
                return 200, ops_mod.save_backup_settings(app.store, body or {})
            if seg == ["api", "office", "status"] and method == "GET":
                return 200, app.office_status()
            if seg == ["api", "templates"] and method == "GET":
                return 200, {"templates": [
                    {"id": tid, "name": name,
                     "description": desc,
                     "roles": [f"{r['name']}：{r['responsibility']}"
                               for r in tasks_mod.default_roles(tid)],
                     "example_tasks": examples,
                     "deliverables": deliverables}
                    for tid, name, desc, examples, deliverables in [
                        ("blank", "空白线",
                         "只有总控/研究/制作/审查基础岗位，业务流程自己搭；也可用新建业务线向导按业务内容自动生成岗位。",
                         ["把目标拆成第一批任务单并排优先级"], ["自定义交付物"]),
                        ("invoice_ocr", "文档 / OCR 发票台账",
                         "导入真实票据 records 后本地校验，产出台账与异常清单；样品只在样品页运行。",
                         ["导入客户本月票据 records，生成台账与异常清单"],
                         ["发票台账（CSV/XLSX）", "异常清单"]),
                        ("ecommerce_content", "电商内容包",
                         "商品信息进，标题/卖点/详情文案包出，发布走审批且批准后待人工执行。",
                         ["根据商品表生成一批标题与卖点文案"],
                         ["文案包（标题/卖点/详情）", "发布前检查清单"]),
                        ("research_report", "研究报告",
                         "先定提纲与来源，再写带引用的报告，结论与来源可追溯。",
                         ["围绕主题列提纲与待查来源清单"],
                         ["研究报告（带引用）", "来源清单"]),
                    ]]}
            if seg == ["api", "roles", "generate"] and method == "POST":
                return 200, app.generate_roles(body)
            if seg == ["api", "line-wizard", "templates"] and method == "GET":
                return 200, {"templates": charter_mod.template_list()}
            if seg == ["api", "line-wizard", "score"] and method == "POST":
                return 200, app.line_wizard_score(body)
            if seg == ["api", "line-wizard", "create"] and method == "POST":
                return 201, app.line_wizard_create(body)
            if seg == ["api", "line-wizard", "optimize"] and method == "POST":
                return 200, app.line_wizard_optimize(body)
            if seg == ["api", "quality", "standards"] and method == "GET":
                return 200, {
                    "tiers": quality_mod.quality_tiers(),
                    "templates": quality_mod.document_templates(),
                    "standards": quality_mod.deliverable_type_standards(),
                    "source": quality_mod.QUALITY_SOURCE}
            if seg == ["api", "quality", "sample-document"] \
                    and method == "POST":
                kind = quality_mod.normalize_template_kind(
                    (body or {}).get("kind", "proposal"))
                sample_dir = app.store.root / "quality-samples"
                if sample_dir.is_symlink():
                    raise ValidationError(
                        "quality-samples 为符号链接，已拒绝生成样品")
                sample_path = sample_dir / f"样品-{kind}.html"
                if sample_path.is_symlink():
                    raise ValidationError(
                        "样品文件为符号链接，已拒绝覆盖")
                quality_mod.generate_sample_document(sample_path, kind)
                html_text = sample_path.read_text(encoding="utf-8")
                result = quality_mod.evaluate_task_output(
                    {"title": "高级排版模板样品", "deliverable": "方案文档"},
                    [str(sample_path)], tier="flagship")
                return 200, {"name": sample_path.name,
                             "path": str(sample_path), "kind": kind,
                             "html": html_text, "quality": result}
            if seg == ["api", "capabilities"] and method == "GET":
                return 200, cap_mod.catalog_view(
                    app.store.root, (query.get("q") or [""])[0],
                    (query.get("category") or [""])[0])
            if seg == ["api", "capabilities", "recommend"] and method == "POST":
                return 200, cap_mod.recommend(
                    app.store.root, body.get("text", ""), body.get("roles"))
            if seg == ["api", "capabilities", "custom"] and method == "POST":
                return 201, cap_mod.add_custom_pack(app.store.root,
                                                    body.get("url", ""))
            if len(seg) == 4 and seg[:2] == ["api", "capabilities"] \
                    and seg[3] == "install" and method == "POST":
                return 200, cap_mod.install_pack(
                    app.store.root, seg[2], confirm=body.get("confirm") is True)
            if len(seg) == 4 and seg[:2] == ["api", "capabilities"] \
                    and seg[3] == "skill-md" and method == "GET":
                return 200, integrations_mod.export_skill_md(
                    app.store.root, seg[2])
            if seg == ["api", "capabilities", "import-skill"] \
                    and method == "POST":
                return 200, integrations_mod.import_skill_md(
                    app.store.root, body.get("content", ""),
                    confirm=body.get("confirm") is True)
            if seg == ["api", "integrations"] and method == "GET":
                return 200, integrations_mod.status(app.store.root)
            if seg == ["api", "integrations", "settings"] \
                    and method == "POST":
                return 200, integrations_mod.save_settings(
                    app.store.root, body or {})
            if seg == ["api", "integrations", "install"] \
                    and method == "POST":
                return 200, integrations_mod.install_module(
                    app.store.root, body.get("module", ""),
                    confirm=body.get("confirm") is True)
            if seg == ["api", "integrations", "local-models"] \
                    and method == "GET":
                return 200, integrations_mod.detect_local_models(app.store.root)
            if seg == ["api", "integrations", "local-models", "add"] \
                    and method == "POST":
                return 200, integrations_mod.add_local_model(
                    app.store.root, body.get("provider", ""),
                    body.get("model", ""))
            if seg == ["api", "integrations", "mem0", "add"] \
                    and method == "POST":
                return 200, integrations_mod.mem0_add(
                    app.store.root, body.get("text", ""),
                    line_id=body.get("line_id", ""))
            if seg == ["api", "integrations", "mem0", "search"] \
                    and method == "POST":
                return 200, integrations_mod.mem0_search(
                    app.store.root, body.get("query", ""),
                    line_id=body.get("line_id", ""))
            if seg == ["api", "integrations", "openhands", "run"] \
                    and method == "POST":
                return 200, integrations_mod.openhands_run(
                    app.store, body.get("line_id", ""), body.get("task", ""))
            if seg == ["api", "mcp", "recommend"] and method == "POST":
                return 200, {"recommendations": [
                    {k: v for k, v in r.items() if k != "server"}
                    for r in autoinstall_mod.recommend_mcp(
                        body.get("text", ""), body.get("roles"))],
                    "auto_install": autoinstall_mod.auto_install_enabled(
                        app.store.root)}
            if seg == ["api", "mcp", "search"] and method == "GET":
                return 200, integrations_mod.mcp_search(
                    app.store.root, (query.get("q") or [""])[0],
                    online=(query.get("online") or ["1"])[0] != "0")
            if seg == ["api", "mcp", "install"] and method == "POST":
                return 200, integrations_mod.install_mcp(
                    app.store.root, body.get("server") or {},
                    confirm=body.get("confirm") is True,
                    env_values=body.get("env") or {})
            if seg == ["api", "mcp", "probe"] and method == "POST":
                return 200, integrations_mod.probe_mcp(
                    app.store.root, body.get("server_id", ""))
            if seg == ["api", "autoinstall"] and method == "GET":
                return 200, autoinstall_mod.jobs_view(
                    app.store.root, (query.get("line_id") or [""])[0])
            if len(seg) == 4 and seg[:2] == ["api", "autoinstall"] \
                    and seg[3] == "confirm" and method == "POST":
                autoinstall_mod._store_ref = app.store
                return 200, autoinstall_mod.confirm_job(app.store.root, seg[2])
            if len(seg) == 4 and seg[:2] == ["api", "autoinstall"] \
                    and seg[3] == "retry" and method == "POST":
                autoinstall_mod._store_ref = app.store
                return 200, autoinstall_mod.retry_job(app.store.root, seg[2])
            if seg == ["api", "autoinstall", "uninstall"] \
                    and method == "POST":
                return 200, autoinstall_mod.uninstall(
                    app.store.root, body.get("kind", ""),
                    body.get("item_id", ""))
            if seg == ["api", "mcp", "assign"] and method == "POST":
                return 200, integrations_mod.assign_mcp(
                    app.store, body.get("server_id", ""),
                    body.get("line_id", ""), body.get("role", ""))

            if seg == ["api", "knowledge"] and method == "GET":
                return 200, knowledge_mod.list_docs(
                    app.store.root, (query.get("q") or [""])[0],
                    (query.get("category") or [""])[0])
            if seg == ["api", "knowledge", "repair"] and method == "POST":
                return 200, knowledge_mod.repair_knowledge(app.store.root)
            if seg == ["api", "knowledge", "search"] and method == "GET":
                return 200, knowledge_mod.search(
                    app.store.root, (query.get("q") or [""])[0])
            if seg == ["api", "knowledge", "storage"] and method == "GET":
                return 200, knowledge_mod.storage_status(app.store.root)
            if seg == ["api", "knowledge", "storage", "migrate"] \
                    and method == "POST":
                return 200, knowledge_mod.migrate_storage(
                    app.store.root, body or {})
            if seg == ["api", "knowledge", "sources"] and method == "GET":
                return 200, knowledge_mod.list_sources(app.store.root)
            if seg == ["api", "knowledge", "sources"] and method == "POST":
                return 201, knowledge_mod.add_source(app.store.root, body or {})
            if seg == ["api", "knowledge", "sources", "preview"] \
                    and method == "POST":
                return 200, knowledge_mod.preview_source(
                    app.store.root, body or {})
            if seg == ["api", "knowledge", "absorb-mode"] \
                    and method == "GET":
                return 200, knowledge_mod.get_absorb_settings(app.store.root)
            if seg == ["api", "knowledge", "absorb-mode"] \
                    and method == "POST":
                return 200, knowledge_mod.set_absorb_mode(
                    app.store.root, body or {})
            if seg == ["api", "knowledge", "scan"] and method == "GET":
                return 200, {"scan": knowledge_mod._scan_snapshot(),
                             "absorb": knowledge_mod.get_absorb_settings(
                                 app.store.root)}
            if seg == ["api", "knowledge", "scan", "control"] \
                    and method == "POST":
                return 200, knowledge_mod.control_scan(
                    str((body or {}).get("action") or ""), app.store.root)
            if seg == ["api", "knowledge", "scan-all"] \
                    and method == "POST":
                return 200, knowledge_mod.scan_all_async(
                    app.store.root, force=True)
            if seg == ["api", "knowledge", "ocr-pending"] \
                    and method == "POST":
                return 200, knowledge_mod.process_pending_ocr(app.store.root)
            if len(seg) == 5 and seg[:3] == ["api", "knowledge", "sources"] \
                    and seg[4] == "scan" and method == "POST":
                if (body or {}).get("async"):
                    return 200, knowledge_mod.scan_source_async(
                        app.store.root, seg[3])
                return 200, knowledge_mod.scan_source(app.store.root, seg[3])
            if len(seg) == 4 and seg[:3] == ["api", "knowledge", "sources"] \
                    and method == "DELETE":
                return 200, knowledge_mod.delete_source(app.store.root, seg[3])
            if len(seg) == 4 and seg[:3] == ["api", "knowledge", "docs"] \
                    and method == "GET":
                return 200, knowledge_mod.preview_doc(app.store.root, seg[3])
            if len(seg) == 4 and seg[:3] == ["api", "knowledge", "docs"] \
                    and method in ("PUT", "POST"):
                return 200, knowledge_mod.update_doc(
                    app.store.root, seg[3], body or {})
            if len(seg) == 4 and seg[:3] == ["api", "knowledge", "docs"] \
                    and method == "DELETE":
                return 200, knowledge_mod.delete_doc(app.store.root, seg[3])

            if seg == ["api", "sample", "invoice-ledger", "run"] \
                    and method == "POST":
                return 200, app.run_sample_ledger(body)

            if seg == ["api", "backup", "export"] and method == "GET":
                return 200, app.store.export_backup()
            if seg == ["api", "backup", "import"] and method == "POST":
                backup = body.get("backup", body)
                return 201, app.store.import_backup(backup)

            if seg == ["api", "approvals"] and method == "GET":
                status = (query.get("status") or [None])[0]
                return 200, approvals.list_approvals(app.store, status=status)
            if seg == ["api", "approvals"] and method == "POST":
                # 直创与 request_* 同一校验，无法绕过类型/目标检查
                return 201, approvals.create_approval(
                    app.store, body.get("type"), body.get("payload") or {})
            if len(seg) == 4 and seg[:2] == ["api", "approvals"] \
                    and method == "POST":
                if seg[3] == "approve":
                    return 200, approvals.approve(app.store, seg[2])
                if seg[3] == "reject":
                    return 200, approvals.reject(
                        app.store, seg[2], body.get("comment", ""))

            if seg == ["api", "examples"] and method == "GET":
                return 200, {"examples": switches.list_examples(app.store)}
            if len(seg) == 4 and seg[:2] == ["api", "examples"] \
                    and seg[3] == "toggle" and method == "POST":
                enabled = body.get("enabled")
                if not isinstance(enabled, bool):
                    raise ValidationError("enabled 必须是 true/false")
                if enabled:
                    return 200, switches.enable_example(app.store, seg[2])
                result = switches.disable_example(
                    app.store, seg[2], force=body.get("force") is True)
                return (409 if result.get("needs_confirm") else 200), result
            if seg == ["api", "interactions", "links"] and method == "GET":
                return 200, switches.list_cross_links(app.store)
            if seg == ["api", "interactions", "link"] \
                    and method in ("POST", "PUT"):
                return 200, switches.set_cross_link(
                    app.store, body.get("from_line"), body.get("to_line"),
                    body.get("enabled"))
            if seg == ["api", "interactions", "transfer"] and method == "POST":
                return 201, approvals.request_transfer(
                    app.store, body.get("from_line"), body.get("to_line"),
                    body.get("task_title"), body.get("payload"))
            if seg == ["api", "interactions", "share"] and method == "POST":
                return 201, approvals.request_share(
                    app.store, body.get("from_line"), body.get("to_line"),
                    body.get("path", ""))

            if seg == ["api", "lines"] and method == "GET":
                return 200, app.store.list_lines()
            if seg == ["api", "lines"] and method == "POST":
                return 201, app.create_line(body)
            if seg == ["api", "lines", "import"] and method == "POST":
                config = body.get("config", body)
                return 201, app.store.import_line(config)
            if len(seg) >= 3 and seg[:2] == ["api", "lines"]:
                return self._line_api(method, seg, body)
            return 404, {"error": f"接口不存在：{method} {path}"}

        def _upload_knowledge(self, query):
            """知识库导入：原始字节 + ?name=&category=&tags=&sensitive=。"""
            filename = (query.get("name") or [""])[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise ValidationError("Content-Length 不合法") from None
            if length <= 0:
                raise ValidationError("导入文件内容为空")
            if length > knowledge_mod.MAX_FILE_BYTES:
                self.close_connection = True
                raise PayloadTooLargeError("知识库单文件上限 50MB")
            data = self.rfile.read(length)
            return 201, knowledge_mod.import_bytes(
                app.store.root, filename, data,
                category=(query.get("category") or ["未分类"])[0],
                tags=(query.get("tags") or [""])[0],
                sensitive=(query.get("sensitive") or ["0"])[0] == "1")

        def _upload_material(self, line_id, query):
            """派活资料上传：原始字节 + ?name=文件名，落该线 materials/。"""
            filename = (query.get("name") or [""])[0]
            raw_length = self.headers.get("Content-Length")
            try:
                length = int(raw_length or 0)
            except ValueError:
                raise ValidationError("Content-Length 不合法") from None
            limit = materials_mod.MAX_MATERIAL_BYTES
            if length <= 0:
                raise ValidationError("上传资料内容为空")
            if length > limit:
                remaining = min(length, limit * 2)
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                self.close_connection = True
                raise PayloadTooLargeError(
                    f"资料文件过大，单文件上限 {limit // 1024 // 1024}MB，"
                    "请压缩或拆分后重试")
            data = self.rfile.read(length)
            info = materials_mod.save_material(app.store, line_id, filename, data)
            guardrails.log_event(app.store, line_id, "material_uploaded",
                                 input_summary=info["name"],
                                 detail=f"{info['path']}（{info['size']} 字节）")
            return 201, info

        def _line_api(self, method, seg, body):
            line_id = seg[2]
            rest = seg[3:]
            if not rest:
                if method == "GET":
                    return 200, app.store.get_line(line_id)
                if method == "PUT":
                    return 200, app.update_line(line_id, body)
                if method == "DELETE":
                    approval = approvals.request_delete_line(app.store, line_id)
                    return 409, {
                        "error": "删除线必须走审批：已生成删除审批单，"
                                 "请在审批中心批准后再删除",
                        "approval_id": approval["id"], "approval": approval,
                    }
            if rest == ["clone"] and method == "POST":
                return 201, app.store.clone_line(line_id, body.get("name"))
            if rest == ["start"] and method == "POST":
                before = app.store.get_line(line_id)
                line = app.store.start_line(line_id)
                if before["status"] != "running":
                    guardrails.log_event(app.store, line_id, "line_started")
                return 200, line
            if rest == ["stop"] and method == "POST":
                before = app.store.get_line(line_id)
                line = app.store.stop_line(line_id)
                if before["status"] != "stopped":
                    guardrails.log_event(app.store, line_id, "line_stopped")
                return 200, line
            if rest == ["materials"] and method == "DELETE":
                return 200, materials_mod.delete_material(
                    app.store, line_id, body.get("path", ""))
            if rest == ["export"] and method == "GET":
                return 200, app.store.export_line(line_id)
            if rest == ["roles"] and method == "GET":
                return 200, tasks_mod.list_roles(app.store, line_id)
            if rest == ["roles"] and method == "PUT":
                roles = body if isinstance(body, list) else body.get("roles", [])
                return 200, tasks_mod.save_roles(app.store, line_id, roles)
            if rest == ["capabilities"] and method == "GET":
                app.store.require_line(line_id)
                return 200, cap_mod.line_assignments(app.store.root, line_id)
            if rest == ["capabilities"] and method == "POST":
                app.store.require_line(line_id)
                result = cap_mod.assign_packs(
                    app.store, line_id, body.get("selections") or [])
                result["autoinstall"] = \
                    autoinstall_mod.trigger_pack_installs(
                        app.store, line_id, body.get("selections") or [])
                return 200, result
            if rest == ["install-status"] and method == "GET":
                app.store.require_line(line_id)
                return 200, autoinstall_mod.role_install_status(
                    app.store, line_id)
            if rest == ["capabilities"] and method == "DELETE":
                app.store.require_line(line_id)
                return 200, cap_mod.unassign_pack(
                    app.store, line_id, body.get("pack_id", ""),
                    body.get("role", ""))
            if rest == ["costs"] and method == "GET":
                return 200, guardrails.list_costs(app.store, line_id)
            if rest == ["logs"] and method == "GET":
                return 200, guardrails.list_logs(app.store, line_id)
            if rest == ["learning"] and method == "GET":
                return 200, learning_mod.overview(app.store, line_id)
            if rest == ["learning", "settings"] and method in ("PUT", "POST"):
                return 200, learning_mod.update_settings(
                    app.store, line_id, body)
            if rest == ["learning", "report"] and method == "POST":
                return 200, learning_mod.generate_report(app.store, line_id)
            if len(rest) == 4 and rest[:2] == ["learning", "adjustments"] \
                    and method == "POST":
                return 200, learning_mod.decide_adjustment(
                    app.store, line_id, rest[2], body.get("approve"))
            if len(rest) == 4 and rest[:2] == ["learning", "rules"] \
                    and method == "POST":
                if rest[3] == "delete":
                    return 200, learning_mod.delete_rule(
                        app.store, line_id, body.get("rule_id", ""))
                return 200, learning_mod.set_rule_enabled(
                    app.store, line_id, rest[2] if rest[3] == "toggle"
                    else body.get("rule_id", ""),
                    body.get("enabled"))
            if rest == ["tasks"] and method == "GET":
                logs = guardrails.list_logs(app.store, line_id, limit=200)
                return 200, [{**t, "progress": progress_mod.task_progress(t, logs)}
                             for t in tasks_mod.list_tasks(app.store, line_id)]
            if rest == ["tasks"] and method == "POST":
                task_input = body.get("input")
                if isinstance(task_input, dict) and task_input.get("materials"):
                    task_input = dict(task_input)
                    task_input["materials"] = \
                        materials_mod.validate_task_materials(
                            app.store, line_id, task_input["materials"])
                task = tasks_mod.create_task(
                    app.store, line_id, title=body.get("title"),
                    goal=body.get("goal", ""),
                    assignee_role=body.get("assignee_role", ""),
                    input=task_input,
                    acceptance=body.get("acceptance", ""),
                    priority=body.get("priority", "normal"),
                    deliverable=body.get("deliverable", ""))
                deviation = charter_mod.deviation_check(
                    app.store.get_line(line_id).get("charter"),
                    task["title"], task.get("goal", ""))
                guardrails.log_event(
                    app.store, line_id, "task_created",
                    input_summary=task["title"],
                    detail=f"派活给岗位 {task.get('assignee_role') or '未分配'}"
                           f"（优先级 {task.get('priority') or 'normal'}）"
                           + (f"；偏离警告：{deviation['warning']}"
                              if deviation["warning"] else ""))
                # 派活回执：如实说明排队/就绪状态，绝不假装已执行
                status = setup_status(app.store, app.project_root)
                missing = [c["name"] for c in status["checks"] if not c["ok"]]
                line_now = app.store.get_line(line_id)
                if status["ready"] and line_now["status"] == "running":
                    queue_note = ("已派活并进入该岗位队列（排队中）。"
                                  "到任务列表点「运行」即开始执行。")
                elif status["ready"]:
                    queue_note = ("已派活并进入该岗位队列（排队中）。"
                                  "该线当前已停止，启动该线后即可运行。")
                else:
                    queue_note = ("已派活并进入该岗位队列（排队中），尚未执行："
                                  f"运行条件未就绪（缺 {'、'.join(missing)}）。"
                                  "到「首次设置向导」补齐后即可运行，"
                                  "任务不会丢失。")
                return 201, {**task, "dispatch": {
                    "ready": status["ready"], "missing": missing,
                    "queue_note": queue_note,
                    "deviation": deviation}}
            if len(rest) == 3 and rest[0] == "tasks":
                task_id, action = rest[1], rest[2]
                if action == "run" and method == "POST":
                    return app.run_task(line_id, task_id)
                if action == "manual-start" and method == "POST":
                    return 200, app.manual_start(line_id, task_id)
                if action == "receipt" and method == "POST":
                    return 200, app.submit_manual_receipt(
                        line_id, task_id, body, resubmit=False)
                if action == "resubmit" and method == "POST":
                    return 200, app.submit_manual_receipt(
                        line_id, task_id, body, resubmit=True)
                if action == "review" and method == "POST":
                    if "approved" not in body:
                        raise ValidationError("审查必须传 approved=true/false")
                    task = tasks_mod.review_task(
                        app.store, line_id, task_id,
                        approved=body.get("approved"),
                        comment=body.get("comment", ""))
                    if not body.get("approved"):
                        learning_mod.record_sample(
                            app.store, line_id, "review_rejected",
                            role=task.get("assignee_role", ""),
                            task_id=task["id"], title=task["title"],
                            detail="审查打回",
                            correction=body.get("comment", ""))
                    guardrails.log_event(
                        app.store, line_id,
                        "task_review_approved" if body.get("approved")
                        else "task_review_rejected",
                        input_summary=task["title"],
                        detail=f"{body.get('comment', '')}"
                               f"（回执类型 {task.get('receipt_type') or '未知'}"
                               f"{'，人工回执' if task.get('receipt_manual') else ''}）")
                    return 200, task
                if action == "cancel" and method == "POST":
                    task = tasks_mod.cancel_task(app.store, line_id, task_id)
                    learning_mod.record_sample(
                        app.store, line_id, "task_cancelled",
                        role=task.get("assignee_role", ""),
                        task_id=task["id"], title=task["title"],
                        detail="用户取消任务")
                    guardrails.log_event(app.store, line_id, "task_cancelled",
                                         input_summary=task["title"])
                    return 200, task
                if action == "reassign" and method == "POST":
                    before = tasks_mod.get_task(app.store, line_id, task_id)
                    task = tasks_mod.reassign_task(
                        app.store, line_id, task_id,
                        body.get("assignee_role", ""))
                    learning_mod.record_sample(
                        app.store, line_id, "task_reassigned",
                        role=before.get("assignee_role", ""),
                        task_id=task["id"], title=task["title"],
                        detail=f"改派给 {task.get('assignee_role')}")
                    guardrails.log_event(
                        app.store, line_id, "task_reassigned",
                        input_summary=task["title"],
                        detail=f"由 {before.get('assignee_role') or '未分配'} "
                               f"转派给 {task.get('assignee_role')}")
                    return 200, task
                if action == "artifacts" and method == "GET":
                    return 200, tasks_mod.list_artifacts(app.store, line_id, task_id)
            return 404, {"error": "接口不存在"}

    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address, handler):
        self._semaphore = threading.BoundedSemaphore(32)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self._semaphore.acquire(blocking=False):
            try:
                request.close()
            except OSError:
                pass
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._semaphore.release()


def make_server(host=DEFAULT_HOST, port=DEFAULT_PORT, app=None, store=None,
                project_root=PROJECT_ROOT, static_dir=None):
    if host != "127.0.0.1":
        raise ValueError("服务只允许监听 127.0.0.1")
    app = app or App(store=store, project_root=project_root,
                     static_dir=static_dir)
    return _Server((host, port), make_handler(app))


def serve(host=DEFAULT_HOST, port=DEFAULT_PORT, data_dir=None):
    # v1.6.6：先绑定端口提供健康探针，再后台初始化 Store。
    app = App(deferred_store=True)
    server = make_server(host=host, port=port, app=app)
    print(f"[startup] listening: http://{host}:{server.server_address[1]}", flush=True)
    app.begin_store_init(data_dir)
    threading.Thread(target=server.serve_forever, daemon=True,
                     name="http-server").start()
    while app.store is None and app.startup_status()["stage"] != "error":
        time.sleep(0.2)
    if app.store is None:
        # 健康探针保留 error 状态供启动器立即弹窗一键修复；
        # 进程不退出，避免启动器只看到无日志的服务退出。
        while True:
            time.sleep(3600)
    store = app.store
    status = setup_status(store)
    print(f"智能办公室 Agent 已启动：http://127.0.0.1:{port}")
    if os.environ.get("MLA_BOOT_SECRET"):
        print("已启用启动器秘密（MLA_BOOT_SECRET）：令牌只经秘密/会话发放")
    else:
        print("警告：开发模式（未设置 MLA_BOOT_SECRET）：打开首页即可"
              "获得本地令牌，敏感接口仍需令牌；正式启动器应注入每实例秘密")
    print(MANAGEMENT_NOTICE)
    recovery = getattr(store, "startup_recovery", None)
    if recovery and any(recovery.values()):
        print(f"启动恢复：{recovery}")
    print(f"{APP_NAME} {VERSION_LABEL} 已启动："
          f"http://{host}:{server.server_address[1]}", flush=True)
    print(f"数据目录：{store.root}")
    print("设置向导状态：" + ("已就绪" if status["ready"]
                             else "未就绪（停留在设置向导，任务执行将被门禁拦截）"))
    for c in status["checks"]:
        print(f"  [{'✓' if c['ok'] else '✗'}] {c['name']}：{c['detail']}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
