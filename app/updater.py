"""GitHub Releases 全自动更新（v1.6.0 更新替换重构）。

流程：自动更新默认开 -> 启动/定时后台检查 Releases -> 有新版自动
下载便携包并校验 SHA256 -> 暂存 .update/ 写 update-pending.json ->
界面顶部提示一键重启，或下次启动时桌面启动器自动完成替换
（保留 data/knowledge，失败回滚）。检查更新按钮保留手动入口。

安全：只访问 api.github.com 与 GitHub 下载域名；仓库名严格校验；
无 SHA256 校验值拒绝安装；解压防路径越界；私有仓库 Token 只存
本机数据目录 update_config.json（0600），界面只回显是否已保存。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .errors import ValidationError
from .version import VERSION, VERSION_LABEL

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com",
                  "release-assets.githubusercontent.com",
                  "api.github.com"}
PRESERVE_DIRS = {"data", "knowledge"}
DEFAULT_REPO = "ckck321/smart-office-agent"
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
AUTO_INTERVAL_SECONDS = 6 * 3600
TOKEN_CREATE_URL = ("https://github.com/settings/personal-access-tokens/new"
                    "?name=smart-office-agent-update&description="
                    "智能办公室Agent只读更新")

_lock = threading.Lock()
_job = {"status": "idle", "stage": "", "percent": 0, "message": "",
        "version": "", "error": "", "updated_at": 0}


def software_root():
    """便携版软件文件夹（exe 所在目录）；开发环境为项目根。"""
    env = os.environ.get("MLA_PORTABLE_ROOT", "").strip()
    if env:
        return Path(env)
    if PROJECT_ROOT.name == "_internal":
        return PROJECT_ROOT.parent
    return PROJECT_ROOT


def _config_path(data_root):
    return Path(data_root) / "update_config.json"


def load_config(data_root):
    p = _config_path(data_root)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {"repo": str(data.get("repo") or DEFAULT_REPO),
                        "token": str(data.get("token") or ""),
                        "auto_update": data.get("auto_update", True) is not False}
        except (OSError, ValueError):
            pass
    return {"repo": DEFAULT_REPO, "token": "", "auto_update": True}


def save_config(data_root, body):
    body = body or {}
    repo = str(body.get("repo") or "").strip()
    # 容忍粘贴完整 GitHub 地址，归一成 owner/repo
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/"
                 r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", repo)
    if m:
        repo = m.group(1)
    if repo and not REPO_RE.match(repo):
        raise ValidationError(
            "仓库格式应为「用户名/仓库名」，例如 zhangsan/smart-office")
    cfg = load_config(data_root)
    if repo:
        cfg["repo"] = repo
    if "auto_update" in body:
        cfg["auto_update"] = body.get("auto_update") is True
    if body.get("clear_token"):
        cfg["token"] = ""
    elif body.get("token"):
        cfg["token"] = str(body["token"]).strip()
    p = _config_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)
    return public_config(data_root)


def public_config(data_root):
    cfg = load_config(data_root)
    return {"repo": cfg["repo"], "has_token": bool(cfg["token"]),
            "auto_update": cfg.get("auto_update", True),
            "auto_interval_hours": AUTO_INTERVAL_SECONDS // 3600,
            "token_create_url": TOKEN_CREATE_URL,
            "current_version": VERSION_LABEL}


def _auto_state_path(data_root):
    return Path(data_root) / "update_auto_state.json"


def auto_state(data_root):
    p = _auto_state_path(data_root)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {"last_checked_at": 0, "last_result": "", "last_error": "",
            "auth_required": False, "latest_version": ""}


def _save_auto_state(data_root, **kw):
    state = auto_state(data_root)
    state.update(kw)
    p = _auto_state_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return state


def parse_version(tag):
    m = VERSION_RE.match(str(tag or "").strip())
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def _headers(cfg, accept="application/vnd.github+json"):
    h = {"Accept": accept, "User-Agent": "SmartOfficeAgent-Updater",
         "X-GitHub-Api-Version": "2022-11-28"}
    if cfg.get("token"):
        h["Authorization"] = "Bearer " + cfg["token"]
    return h


def _open(url, cfg, accept="application/vnd.github+json", timeout=30,
          opener=None):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS:
        raise ValidationError(f"拒绝访问非 GitHub 地址：{parsed.hostname}")
    req = urllib.request.Request(url, headers=_headers(cfg, accept))
    if opener is not None:
        return opener(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _asset_checksum(release, asset):
    digest = str(asset.get("digest") or "")
    if digest.startswith("sha256:") and SHA256_RE.fullmatch(digest[7:]):
        return digest[7:].lower()
    name = asset.get("name") or ""
    for line in str(release.get("body") or "").splitlines():
        if name and name in line:
            m = SHA256_RE.search(line)
            if m:
                return m.group(1).lower()
    return ""


def select_asset(release):
    """选便携包资产：优先带本版版本号的 Windows 便携包，兼容旧名。

    资产名形如 智能办公室Agent-Windows便携版-v1.6.5.zip；GitHub 可能
    把中文转成 Agent-Windows-v1.6.5.zip，两者都要认。源码包
    （含「源码」/source，或 GitHub 转名后的 Agent-vX.Y.Z.zip 这类
    无 windows/portable 标识者）绝不能误选为更新包。
    """
    assets = release.get("assets") or []
    zips = [a for a in assets
            if str(a.get("name") or "").lower().endswith(".zip")]
    def name(a):
        return str(a.get("name") or "").lower()
    portable = [a for a in zips
                if "源码" not in name(a) and "source" not in name(a)
                and any(k in name(a) for k in
                        ("windows便携版", "便携版", "portable", "windows"))]
    tag = str(release.get("tag_name") or "").strip().lower()
    if tag:
        for a in portable:
            if tag in name(a):
                return a
    for key in ("windows便携版", "便携版", "portable", "windows"):
        for a in portable:
            if key in name(a):
                return a
    return None


def check_update(data_root, opener=None):
    cfg = load_config(data_root)
    if not cfg["repo"]:
        raise ValidationError(
            "先填写 GitHub 仓库（用户名/仓库名），保存后再检查更新")
    url = f"https://api.github.com/repos/{cfg['repo']}/releases/latest"
    try:
        with _open(url, cfg, opener=opener) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise ValidationError(
                "没找到这个仓库的 Release：请确认仓库名正确、"
                "已发布至少一个 Release，私有仓库需填写 Token") from None
        raise ValidationError(f"GitHub 返回 {e.code}，检查更新失败") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ValidationError(f"连接 GitHub 失败：{e}") from None
    tag = str(release.get("tag_name") or "")
    latest = parse_version(tag)
    if latest is None:
        raise ValidationError(f"Release 标签不是版本号格式：{tag or '（空）'}")
    asset = select_asset(release)
    checksum = _asset_checksum(release, asset) if asset else ""
    result = {
        "current_version": VERSION_LABEL,
        "latest_version": "v" + ".".join(str(x) for x in latest),
        "has_update": latest > parse_version(VERSION),
        "notes": str(release.get("body") or "")[:8000],
        "published_at": release.get("published_at") or "",
        "html_url": release.get("html_url") or "",
        "asset_name": (asset or {}).get("name") or "",
        "asset_size": (asset or {}).get("size") or 0,
        "sha256": checksum,
        "can_install": bool(asset and checksum),
        "install_blocker": "" if asset and checksum else (
            "Release 里没有便携版 zip" if not asset else
            "Release 未提供 SHA256 校验值，为安全拒绝自动安装；"
            "请在 Release 说明中写明便携包的 SHA256"),
    }
    # 缓存检查结果供 install 使用（不含 Token）
    cache = Path(data_root) / "update_check.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(
        {**result, "_asset": asset or {}}, ensure_ascii=False),
        encoding="utf-8")
    return result


def _set_job(**kw):
    with _lock:
        _job.update(kw, updated_at=time.time())
        return dict(_job)


def job_status():
    with _lock:
        return dict(_job)


def status(data_root):
    root = software_root()
    pending = root / "update-pending.json"
    result_file = root / "update-result.json"
    auto = auto_state(data_root)
    if load_config(data_root).get("repo") == DEFAULT_REPO:
        auto["auth_required"] = False  # 默认仓库已公开，清除旧私有提示
    out = {"config": public_config(data_root), "job": job_status(),
           "auto": auto,
           "pending": None, "last_result": None}
    for key, p in (("pending", pending), ("last_result", result_file)):
        if p.is_file():
            try:
                out[key] = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                out[key] = {"error": "文件损坏"}
    out["root"] = str(root)
    out["summary"] = _status_summary(out)
    cache = Path(data_root) / "update_check.json"
    if cache.is_file():
        try:
            checked = json.loads(cache.read_text(encoding="utf-8"))
            checked.pop("_asset", None)
            out["last_check"] = checked
        except (OSError, ValueError):
            pass
    return out


def _status_summary(out):
    """更新状态白话汇总（界面横幅/设置区共用）。"""
    pending, result = out.get("pending"), out.get("last_result") or {}
    if pending:
        msg = f"新版 {pending.get('version','')} 已准备好，重启自动更新"
        if pending.get("attempts"):
            msg += f"（已重试 {pending['attempts']} 次）"
        if result.get("message") and not result.get("ok"):
            msg += "；上次未完成：" + str(result["message"])
        return {"state": "pending", "message": msg}
    if result and not result.get("ok"):
        return {"state": result.get("state") or "failed",
                "message": "更新未完成：" + str(
                    result.get("message") or "原因不明，请点检查更新重试")}
    if result and result.get("ok"):
        return {"state": result.get("state") or "ok",
                "message": str(result.get("message") or "更新完成")}
    return {"state": "idle", "message": "暂无待更新版本"}


def _download(asset, cfg, dest, opener=None):
    url = asset.get("browser_download_url") or ""
    if cfg.get("token") and asset.get("url"):
        url = asset["url"]  # 私有仓库走 API 资产地址
    total = int(asset.get("size") or 0)
    if total > MAX_DOWNLOAD_BYTES:
        raise ValidationError("更新包过大（超过 512MB），已拒绝下载")
    _set_job(status="downloading", stage="下载更新包", percent=1,
             message=f"正在下载 {asset.get('name') or ''}")
    got = 0
    with _open(url, cfg, accept="application/octet-stream",
               timeout=120, opener=opener) as resp, \
            open(dest, "wb") as fh:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            got += len(chunk)
            if got > MAX_DOWNLOAD_BYTES:
                raise ValidationError("更新包过大，已中止下载")
            fh.write(chunk)
            if total:
                _set_job(percent=min(90, 1 + int(got * 89 / total)),
                         message=f"已下载 {got // 1024} / "
                                 f"{total // 1024} KB")
    return got


def install_update(data_root, confirm=False, opener=None, root=None):
    """下载+校验+暂存，写 pending 清单；替换在重启时由启动器完成。"""
    if confirm is not True:
        raise ValidationError("更新前需要确认：请在界面点「下载并准备更新」")
    cfg = load_config(data_root)
    checked = check_update(data_root, opener=opener)
    if not checked["has_update"]:
        raise ValidationError("已经是最新版本，不用更新")
    if not checked["can_install"]:
        raise ValidationError(checked["install_blocker"])
    cache = json.loads((Path(data_root) / "update_check.json")
                       .read_text(encoding="utf-8"))
    asset = cache.get("_asset") or {}
    root = Path(root) if root else software_root()
    stage_dir = root / ".update"
    stage_dir.mkdir(parents=True, exist_ok=True)
    dest = stage_dir / f"update-{checked['latest_version']}.zip"
    tmp = dest.with_suffix(".zip.part")
    try:
        _download(asset, cfg, tmp, opener=opener)
        _set_job(status="verifying", stage="校验 SHA256", percent=92,
                 message="正在校验更新包完整性")
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if digest != checked["sha256"]:
            raise ValidationError(
                f"SHA256 校验失败（期望 {checked['sha256'][:16]}…，"
                f"实际 {digest[:16]}…），已拒绝安装")
        tmp.replace(dest)
        manifest = {
            "version": checked["latest_version"],
            "zip": f".update/{dest.name}",
            "sha256": digest,
            "repo": cfg["repo"],
            "staged_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "preserve": sorted(PRESERVE_DIRS),
            "attempts": 0, "last_error": "",
        }
        (root / "update-pending.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception as e:
        tmp.unlink(missing_ok=True)
        _set_job(status="failed", stage="更新失败", percent=0,
                 message="", error=str(e))
        raise
    return _set_job(
        status="restart_required", stage="准备完成", percent=100,
        version=checked["latest_version"], error="",
        message=f"新版 {checked['latest_version']} 已准备好，"
                "点横幅右侧「立即重启更新」，或下次启动自动完成；"
                "data 与 knowledge 原样保留，不用重新吸收。")


def install_update_async(data_root, confirm=False):
    if job_status()["status"] in ("downloading", "verifying"):
        raise ValidationError("更新正在进行中，请等它完成")
    _set_job(status="checking", stage="检查更新", percent=0,
             message="正在连接 GitHub…", error="")

    def run():
        try:
            install_update(data_root, confirm=confirm)
        except Exception:
            pass  # 状态已写入 job，界面轮询可见

    threading.Thread(target=run, daemon=True).start()
    return job_status()


def auto_check_once(data_root, opener=None, root=None, force=False,
                    now=None):
    """后台自动检查：有新版自动下载校验暂存，无需用户点任何按钮。

    auto_update 关时直接跳过；距上次检查不足间隔且非 force 时跳过；
    已有待重启更新时不重复下载。失败只记状态不抛错（后台不打扰），
    私有仓库无 Token 时标记 auth_required 供界面白话引导。
    """
    cfg = load_config(data_root)
    if not cfg.get("auto_update", True):
        return {"skipped": "auto_off"}
    now = time.time() if now is None else now
    state = auto_state(data_root)
    if not force and now - float(state.get("last_checked_at") or 0) \
            < AUTO_INTERVAL_SECONDS:
        return {"skipped": "throttled"}
    root_path = Path(root) if root else software_root()
    if (root_path / "update-pending.json").is_file():
        return {"skipped": "pending_restart"}
    if job_status()["status"] in ("checking", "downloading", "verifying"):
        return {"skipped": "busy"}
    _save_auto_state(data_root, last_checked_at=now)
    try:
        checked = check_update(data_root, opener=opener)
    except Exception as e:  # noqa: BLE001 后台检查失败不阻断使用
        msg = str(e).lower()
        auth = (not cfg.get("token") and cfg.get("repo") != DEFAULT_REPO
                and any(x in msg for x in ("401", "403", "404", "not found", "unauthorized", "没找到", "私有仓库")))
        _save_auto_state(data_root, last_result="check_failed",
                         last_error=str(e), auth_required=auth)
        _set_job(status="auth_required" if auth else "failed",
                 stage="自动更新需要授权" if auth else "自动检查失败",
                 percent=0, error=str(e),
                 message="私有仓库需要一次只读授权，授权后以后全自动。"
                         if auth else "")
        return {"error": str(e), "auth_required": auth}
    _save_auto_state(data_root, last_error="", auth_required=False,
                     latest_version=checked["latest_version"],
                     last_result="update_found" if checked["has_update"]
                     else "up_to_date")
    if not checked["has_update"]:
        _set_job(status="idle", stage="已是最新版本", percent=0,
                 version=checked["latest_version"], error="",
                 message=f"自动检查完成，{checked['latest_version']} 已是最新。")
        return {"checked": checked, "installed": False}
    if not checked["can_install"]:
        _set_job(status="blocked", stage="发现新版但无法自动安装",
                 percent=0, version=checked["latest_version"],
                 error=checked["install_blocker"], message="")
        _save_auto_state(data_root, last_result="blocked",
                         last_error=checked["install_blocker"])
        return {"checked": checked, "installed": False}
    try:
        job = install_update(data_root, confirm=True, opener=opener,
                             root=root_path)
    except Exception as e:  # noqa: BLE001 状态已写入 job
        _save_auto_state(data_root, last_result="install_failed",
                         last_error=str(e))
        return {"checked": checked, "installed": False, "error": str(e)}
    _save_auto_state(data_root, last_result="staged", last_error="")
    return {"checked": checked, "installed": True, "job": job}


_auto_thread = None
_auto_stop = threading.Event()


def start_auto_updater(data_root, interval=AUTO_INTERVAL_SECONDS,
                       initial_delay=8):
    """启动后台自动更新线程：启动后不久查一次，之后每 interval 查。"""
    global _auto_thread
    if os.environ.get("MLA_DISABLE_AUTO_UPDATE") == "1":
        return None
    if _auto_thread is not None and _auto_thread.is_alive():
        return _auto_thread
    _auto_stop.clear()

    def loop():
        if _auto_stop.wait(initial_delay):
            return
        while True:
            try:
                auto_check_once(data_root)
            except Exception:  # noqa: BLE001 后台线程永不崩
                pass
            if _auto_stop.wait(interval):
                return

    _auto_thread = threading.Thread(target=loop, daemon=True,
                                    name="auto-updater")
    _auto_thread.start()
    return _auto_thread


def request_restart(data_root, root=None):
    """一键重启更新：写重启请求，桌面启动器监视到后关窗重启应用更新。"""
    root_path = Path(root) if root else software_root()
    pending = root_path / "update-pending.json"
    if not pending.is_file():
        raise ValidationError("还没有准备好的新版，不用重启")
    try:
        version = json.loads(pending.read_text(encoding="utf-8")).get(
            "version", "")
    except (OSError, ValueError):
        version = ""
    req = {"version": version,
           "requested_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "requested_epoch": int(time.time())}
    target = root_path / "update-restart-request.json"
    try:
        # 原子写：启动器监视到文件时内容必完整，不读到半截。
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(req, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(target)
        if not target.is_file():
            raise OSError("重启请求文件未落盘")
    except OSError as e:
        raise ValidationError(
            "重启请求没写成功（%s）。请直接关闭软件窗口再重新打开，"
            "下次启动会自动完成更新，数据与知识库保留。" % e)
    return {"ok": True, "version": version,
            "message": "正在重启并自动更新，数据与知识库保留；"
                       "如 10 秒内窗口未自动重开，请关闭窗口再重新打开。"}


def safe_extract(zip_path, dest):
    """安全解压：拒绝绝对路径/越界/符号链接条目。返回顶层目录。"""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if name.startswith("/") or ".." in parts:
                raise ValidationError(f"更新包含越界路径，已拒绝：{name}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValidationError(f"更新包含符号链接，已拒绝：{name}")
            target = dest.joinpath(*parts) if parts else dest
            if name.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as fh:
                    shutil.copyfileobj(src, fh)
    entries = [p for p in dest.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest


REQUIRED_PROGRAM_FILES = (
    "智能办公室Agent.exe", "_internal/run.py",
    "_internal/app/version.py", "_internal/app/server.py",
    "_internal/runtime/pythonw.exe", "_internal/runtime/python312.dll",
    "_internal/runtime/python312.zip", "_internal/static/index.html",
)


def validate_program_tree(root, expect_version=""):
    """程序树完整性校验：缺关键文件拒绝替换，杜绝残缺程序。"""
    root = Path(root)
    for rel in REQUIRED_PROGRAM_FILES:
        f = root / rel
        if not f.is_file() or f.stat().st_size == 0:
            raise ValidationError(f"程序不完整，缺 {rel}，已拒绝替换")
    if expect_version:
        text = (root / "_internal/app/version.py").read_text(
            encoding="utf-8", errors="ignore")
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
        got = m.group(1) if m else ""
        if got != expect_version.lstrip("v"):
            raise ValidationError(
                f"更新包版本不一致：清单 {expect_version}，包内 {got}")
    return True


def apply_package(zip_path, target_root, backup_root=None,
                  expect_version=""):
    """把便携包应用到软件文件夹：先校验完整、备份程序、保留
    data/knowledge、失败整批回滚并校验旧版完整。

    启动器（Go）在重启时做同样的事；此函数供开发环境与测试验证。
    """
    target = Path(target_root)
    target.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = Path(backup_root) if backup_root else \
        target / ".update-backup" / stamp
    work = target / ".update" / f"extract-{stamp}"
    src = safe_extract(zip_path, work)
    try:
        validate_program_tree(src, expect_version)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    names = {"智能办公室Agent.exe", "_internal", "使用说明.txt"}
    names |= {p.name for p in src.iterdir()
              if p.name not in PRESERVE_DIRS
              and not p.name.startswith(".update")}
    moved = []
    try:
        backup.mkdir(parents=True, exist_ok=True)
        for name in sorted(names):
            item = target / name
            if item.exists():
                dst = backup / name
                shutil.move(str(item), str(dst))
                moved.append((item, dst))
        for name in sorted(names):
            staged = src / name
            if staged.exists():
                shutil.move(str(staged), str(target / name))
        validate_program_tree(target, expect_version)
    except Exception:
        for name in sorted(names):
            item = target / name
            if item.exists():
                shutil.rmtree(item) if item.is_dir() else item.unlink()
        for original, saved in moved:
            if saved.exists():
                shutil.move(str(saved), str(original))
        validate_program_tree(target)  # 回滚后旧版必须完整
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"backup": str(backup), "preserved": sorted(PRESERVE_DIRS)}
