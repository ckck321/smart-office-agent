"""自动安装模式（v1.3.1）：岗位技能/MCP 自动装好，不用用户手动装。

边界（安全优先，如实标注）：
- 能力包：只自动安装目录内已核实来源的内置工具型包（pip 隔离目录
  + 样品测试）；知识型内置即用；重型软件只引导不自动下载；
  用户自定义包不自动安装，须手动确认。
- MCP：建线按业务自动推荐并分配岗位；精选低风险项自动安装并
  连通测试；中/高权限项（文件系统/Git/GitHub/浏览器等）停在
  「待确认」，用户确认权限后才安装。
- 设置里可关自动安装（默认开）；关掉后回到手动一键安装。
- 安装进度/日志落库可查；失败如实报错并给手动命令；可一键卸载。
- 任务执行前检查岗位技能/MCP 是否装好：缺失自动触发安装并
  明确报错等待，绝不假装可用。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import capabilities as cap_mod
from . import integrations as int_mod
from . import security as security_mod
from .errors import ValidationError

_lock = threading.Lock()
_worker_started = False
_store_ref = None

# 测试可注入的安装器（默认走真实安装）
pack_installer = None   # fn(root, pack_id) -> dict
mcp_installer = None    # fn(root, server) -> dict
mcp_prober = None       # fn(root, server_id) -> dict

STATUS_LABEL = {
    "queued": "排队等待安装", "installing": "安装中",
    "installed": "已安装", "failed": "安装失败",
    "needs_confirm": "待确认权限", "guide": "需官方下载",
    "ready": "内置即用", "not_installed": "未安装",
    "uninstalled": "已卸载",
}

# MCP 自动推荐关键词 → 精选目录 id（只推荐精选已核实项）
_MCP_KEYWORDS = [
    ("io.modelcontextprotocol/filesystem",
     "文件 资料 文档 目录 标书 方案 采购 台账", "制作"),
    ("io.modelcontextprotocol/git",
     "git 代码 软件 开发 程序 仓库", "制作"),
    ("io.github.github/github-mcp-server",
     "github 开源 仓库 issue", "制作"),
    ("io.modelcontextprotocol/fetch",
     "网页 调研 抓取 搜索 资料收集 竞品", "研究"),
    ("com.microsoft/playwright",
     "浏览器 网页操作 自动填表 截图 上架", "制作"),
    ("io.modelcontextprotocol/memory",
     "记忆 长期 客户偏好 知识库", "总控"),
    ("io.modelcontextprotocol/sequential-thinking",
     "分析 方案 策划 决策 规划", "总控"),
    ("io.modelcontextprotocol/time",
     "排期 日程 时间 时区 截止", "总控"),
]


def auto_install_enabled(root):
    return bool(int_mod.settings(root).get("auto_install", True))


def _state_path(root):
    return Path(root) / "autoinstall.json"


def _load(root):
    # 损坏 JSON 隔离备份（.corrupt-*）后按空任务处理，不覆盖原文件
    d = security_mod.load_json_file(_state_path(root), None)
    if isinstance(d, dict):
        d.setdefault("jobs", [])
        if not isinstance(d["jobs"], list):
            d["jobs"] = []
        return d
    return {"jobs": []}


def _save(root, data):
    security_mod.atomic_write_json(_state_path(root), data)


def job_hash(job):
    """完整任务哈希：确认/重试/执行前核对，状态文件被篡改
    （换包/换服务器/换权限说明）后原确认不再有效。"""
    payload = {k: job.get(k) for k in
               ("kind", "item_id", "name", "line_id", "role",
                "manual_command", "license", "permissions", "server")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _verify_job(job):
    recorded = job.get("job_hash")
    if not recorded or recorded != job_hash(job):
        raise ValidationError(
            "安装任务内容与创建时不一致（完整任务哈希校验失败），"
            "已拒绝执行；请重新触发安装并重新确认权限")


def recover_jobs(root):
    """启动恢复：上次进程留下的 installing 任务转 failed 可重试；
    queued 任务重新拉起 worker。"""
    changed = 0
    with _lock:
        data = _load(root)
        for j in data["jobs"]:
            if j.get("status") == "installing":
                j["status"] = "failed"
                j["message"] = ("软件重启时安装中断，已标记失败，"
                                "可点重试重新安装")
                _log(j, j["message"])
                changed += 1
        if changed:
            _save(root, data)
    if _next_queued(root) is not None:
        _ensure_worker(root)
    return {"recovered_installing": changed}


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _log(job, line):
    job.setdefault("log", []).append(f"{_now()} {line}")
    job["log"] = job["log"][-30:]
    job["updated_at"] = _now()


def jobs_view(root, line_id=""):
    data = _load(root)
    jobs = [dict(j) for j in data["jobs"]
            if not line_id or j.get("line_id") == line_id]
    for j in jobs:
        j["status_label"] = STATUS_LABEL.get(j["status"], j["status"])
    return {"auto_install": auto_install_enabled(root),
            "jobs": jobs[-60:],
            "active": sum(1 for j in jobs
                          if j["status"] in ("queued", "installing")),
            "boundary": "自动安装只装目录内已核实来源：工具型能力包与"
                        "精选低风险 MCP 自动装；重型软件只引导；"
                        "中/高权限 MCP 与自定义包须你确认后安装。"}


def _upsert_job(root, job):
    with _lock:
        data = _load(root)
        for i, j in enumerate(data["jobs"]):
            if (j["kind"] == job["kind"] and j["item_id"] == job["item_id"]
                    and j.get("line_id") == job.get("line_id")
                    and j.get("role") == job.get("role")
                    and j["status"] in ("queued", "installing",
                                        "needs_confirm")):
                return j, False
        data["jobs"].append(job)
        data["jobs"] = data["jobs"][-200:]
        _save(root, data)
        return job, True


def _update_job(root, job_id, **fields):
    with _lock:
        data = _load(root)
        for j in data["jobs"]:
            if j["id"] == job_id:
                j.update(fields)
                j["updated_at"] = _now()
                _save(root, data)
                return j
    return None


def _new_job(kind, item_id, name, line_id, role, status, message="",
             manual="", server=None, license_="", permissions=""):
    job = {"id": uuid.uuid4().hex[:12], "kind": kind,
           "item_id": item_id, "name": name, "line_id": line_id or "",
           "role": role or "", "status": status, "message": message,
           "manual_command": manual, "license": license_,
           "permissions": permissions,
           "created_at": _now(), "updated_at": _now(), "log": []}
    if server is not None:
        job["server"] = server
    job["job_hash"] = job_hash(job)
    _log(job, message or STATUS_LABEL.get(status, status))
    return job


# ---------- 触发：能力包 ----------
def trigger_pack_installs(store, line_id, selections):
    """建线/赋予后触发：工具型内置包自动后台安装。"""
    global _store_ref
    _store_ref = store
    root = store.root
    created = []
    if not auto_install_enabled(root):
        return {"auto_install": False, "jobs": [],
                "message": "自动安装已关闭：工具型能力包请到能力包库"
                           "手动一键安装"}
    for sel in selections or []:
        try:
            pack = cap_mod.get_pack(root, sel.get("pack_id", ""))
        except ValidationError:
            continue
        role = sel.get("role") or ""
        st = cap_mod.install_status(root, pack)
        if pack["tier"] == "knowledge" or st["status"] == "installed":
            continue
        if pack["tier"] == "heavy":
            job = _new_job("pack", pack["id"], pack["name"], line_id, role,
                           "guide",
                           f"重型软件不自动下载，请到官方下载："
                           f"{pack['source_url']}（{pack['size']}）",
                           license_=pack["license"])
        elif any(k in str(pack.get("license") or "").upper()
                 for k in ("AGPL", "GPL")):
            # AGPL/GPL 类绝不自动安装：许可证义务须用户确认后手动装
            job = _new_job("pack", pack["id"], pack["name"], line_id, role,
                           "needs_confirm",
                           f"许可证 {pack['license']} 含开源传染性义务，"
                           "不自动安装；确认义务后到能力包库手动安装",
                           license_=pack["license"])
        elif not pack.get("builtin", False):
            job = _new_job("pack", pack["id"], pack["name"], line_id, role,
                           "needs_confirm",
                           "自定义能力包来源未经目录核实，不自动安装，"
                           "请确认后手动安装",
                           license_=pack["license"])
        else:
            manual = "pip install " + " ".join(pack.get("pip") or [])
            job = _new_job("pack", pack["id"], pack["name"], line_id, role,
                           "queued",
                           f"自动安装排队：{pack['install']}，许可证 "
                           f"{pack['license']}，来源 {pack['source_url']}",
                           manual=manual, license_=pack["license"])
        job, is_new = _upsert_job(root, job)
        if is_new:
            created.append(job)
    if created:
        _ensure_worker(root)
    return {"auto_install": True,
            "jobs": [{**j, "status_label": STATUS_LABEL[j["status"]]}
                     for j in created],
            "message": (f"已触发 {len(created)} 项自动安装/引导，"
                        "进度在能力包库与岗位详情查看" if created
                        else "无需安装：所选能力包已就绪")}


# ---------- 触发：MCP 自动推荐 ----------
def recommend_mcp(text, roles=None):
    text = (text or "").lower()
    role_names = [r.get("name", "") for r in (roles or [])
                  if isinstance(r, dict)]
    by_id = {s["id"]: s for s in int_mod.MCP_CURATED}
    out = []
    # 原 8 个用内置触发词；扩充目录用其自带中文关键词自动推荐
    _kw_rows = list(_MCP_KEYWORDS) + [
        (s["id"], s.get("keywords", ""),
         (s.get("roles") or ["制作"])[0])
        for s in int_mod.MCP_CURATED
        if s["id"] not in {r[0] for r in _MCP_KEYWORDS}]
    for sid, keywords, default_role in _kw_rows:
        hits = [k for k in keywords.split() if k.lower() in text]
        if not hits:
            continue
        srv = by_id[sid]
        role = next((r for r in role_names if default_role in r), None) \
            or (role_names[0] if role_names else default_role)
        out.append({
            "server_id": sid, "name": srv["name"], "role": role,
            "risk_level": srv["risk_level"],
            "risk_label": int_mod._RISK_LABEL.get(srv["risk_level"], ""),
            "license": srv["license"], "permissions": srv["permissions"],
            "reason": "业务描述命中「" + "、".join(hits[:3]) + "」",
            "auto": srv["risk_level"] == "low" and not any(
                k in str(srv.get("license") or "").upper()
                for k in ("AGPL", "GPL")),
            "server": srv})
    return out


def trigger_mcp_for_line(store, line_id, text, roles=None):
    global _store_ref
    _store_ref = store
    root = store.root
    recs = recommend_mcp(text, roles)
    created = []
    for rec in recs:
        installed = rec["server_id"] in int_mod._load(root)["mcp_installed"]
        if installed:
            try:
                int_mod.assign_mcp(store, rec["server_id"], line_id,
                                   rec["role"])
            except ValidationError:
                pass
            continue
        if not auto_install_enabled(root):
            status, msg = "needs_confirm", "自动安装已关闭，请到 MCP 市场手动安装"
        elif rec["auto"]:
            status, msg = "queued", (
                f"低风险精选 MCP 自动安装排队：{rec['reason']}，"
                f"许可证 {rec['license']}，权限：{rec['permissions']}")
        else:
            status, msg = "needs_confirm", (
                f"{rec['risk_label']}权限 MCP 须你确认后安装："
                f"{rec['reason']}。权限：{rec['permissions']}。"
                f"许可证 {rec['license']}")
        job = _new_job("mcp", rec["server_id"], rec["name"], line_id,
                       rec["role"], status, msg, server=rec["server"],
                       license_=rec["license"],
                       permissions=rec["permissions"])
        job, is_new = _upsert_job(root, job)
        if is_new:
            created.append(job)
    if created:
        _ensure_worker(root)
    return {"recommendations": [
                {k: v for k, v in r.items() if k != "server"}
                for r in recs],
            "jobs": [{**j, "status_label": STATUS_LABEL[j["status"]]}
                     for j in created]}


# ---------- 后台执行 ----------
def _ensure_worker(root):
    global _worker_started
    with _lock:
        if _worker_started:
            return
        _worker_started = True
    t = threading.Thread(target=_worker_loop, args=(root,), daemon=True,
                         name="autoinstall-worker")
    t.start()


def _worker_loop(root):
    global _worker_started
    try:
        while True:
            job = _next_queued(root)
            if job is None:
                return
            run_job(root, job["id"])
    finally:
        with _lock:
            _worker_started = False
        # 退出竞态：若又有新排队任务，重新拉起
        if _next_queued(root) is not None:
            _ensure_worker(root)


def _next_queued(root):
    for j in _load(root)["jobs"]:
        if j["status"] == "queued":
            return j
    return None


def run_job(root, job_id):
    """执行单个安装任务（后台线程调用；测试可同步调用）。"""
    job = next((j for j in _load(root)["jobs"] if j["id"] == job_id), None)
    if job is None or job["status"] not in ("queued", "needs_confirm"):
        return job
    try:
        _verify_job(job)
    except ValidationError as e:
        return _update_job(root, job_id, status="failed",
                           message=str(e))
    _update_job(root, job_id, status="installing",
                message="正在自动安装到隔离目录…")
    try:
        if job["kind"] == "pack":
            fn = pack_installer or (
                lambda r, pid: cap_mod.install_pack(r, pid, confirm=True))
            result = fn(root, job["item_id"])
        else:
            fn = mcp_installer or (
                lambda r, srv: int_mod.install_mcp(r, srv, confirm=True))
            result = fn(root, job.get("server") or {"id": job["item_id"]})
            if result.get("ok"):
                probe = (mcp_prober or int_mod.probe_mcp)(
                    root, job["item_id"])
                result = {**result,
                          "message": result.get("message", "") + "；连通测试："
                                     + probe.get("message", ""),
                          "probe_ok": bool(probe.get("ok"))}
                if _store_ref is not None and job.get("line_id"):
                    try:
                        int_mod.assign_mcp(_store_ref, job["item_id"],
                                           job["line_id"], job["role"])
                    except ValidationError as e:
                        result["message"] += f"；赋予岗位失败：{e}"
    except Exception as e:  # 安装器异常如实落为失败，不假装
        result = {"ok": False, "status": "failed",
                  "message": f"自动安装异常：{type(e).__name__}: {e}"}
    ok = bool(result.get("ok"))
    if ok and job["kind"] == "mcp" and result.get("probe_ok") is False:
        # 装上了但握手失败不算可用：如实标失败可重试，不假装就绪
        ok = False
        result = {**result, "message": result.get("message", "")
                  + "；连通测试未通过，未标记可用，请检查后重试"}
    fields = {"status": "installed" if ok else "failed",
              "message": result.get("message", "")}
    if not ok and job.get("manual_command"):
        fields["message"] += f"。可手动执行：{job['manual_command']}"
    updated = _update_job(root, job_id, **fields)
    if updated is not None:
        with _lock:
            data = _load(root)
            for j in data["jobs"]:
                if j["id"] == job_id:
                    _log(j, fields["message"])
            _save(root, data)
    return updated


def confirm_job(root, job_id):
    """用户确认高权限/自定义项后排队安装。"""
    job = next((j for j in _load(root)["jobs"] if j["id"] == job_id), None)
    if job is None:
        raise ValidationError("安装任务不存在")
    if job["status"] != "needs_confirm":
        return {**job, "status_label": STATUS_LABEL[job["status"]],
                "message": "该任务不在待确认状态"}
    _verify_job(job)  # 确认绑定完整任务哈希，内容变了须重新确认
    _update_job(root, job_id, status="queued",
                message="已确认权限，排队自动安装")
    _ensure_worker(root)
    job = next(j for j in _load(root)["jobs"] if j["id"] == job_id)
    return {**job, "status_label": STATUS_LABEL[job["status"]]}


def retry_job(root, job_id):
    job = next((j for j in _load(root)["jobs"] if j["id"] == job_id), None)
    if job is None:
        raise ValidationError("安装任务不存在")
    if job["status"] not in ("failed", "uninstalled"):
        return {**job, "status_label": STATUS_LABEL[job["status"]]}
    _verify_job(job)
    _update_job(root, job_id, status="queued", message="重新排队安装")
    _ensure_worker(root)
    job = next(j for j in _load(root)["jobs"] if j["id"] == job_id)
    return {**job, "status_label": STATUS_LABEL[job["status"]]}


# ---------- 卸载 ----------
def uninstall(root, kind, item_id):
    if kind == "pack":
        pack = cap_mod.get_pack(root, item_id)
        if not security_mod.is_safe_path_segment(pack["id"]):
            raise ValidationError(f"能力包 id 不合法：{pack['id']}")
        target = Path(root) / "capability_env" / pack["id"]
        if target.is_symlink() or target.parent.is_symlink():
            raise ValidationError("能力包隔离目录含符号链接，已拒绝卸载删除")
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        state = cap_mod._load(root)
        state["installed"].pop(pack["id"], None)
        cap_mod._save(root, state)
        msg = f"已卸载能力包「{pack['name']}」的隔离安装目录"
    elif kind == "mcp":
        if not int_mod._valid_mcp_id(item_id):
            raise ValidationError(f"MCP 服务器 id 不合法：{str(item_id)[:80]}")
        data = int_mod._load(root)
        rec = data["mcp_installed"].pop(item_id, None)
        if rec and rec.get("env_dir"):
            # env_dir 必须在 mcp_env 隔离根内，状态文件篡改指向
            # 任意目录时绝不 rmtree
            env_dir = Path(rec["env_dir"])
            mcp_root = (Path(root) / "mcp_env").resolve()
            if mcp_root in env_dir.resolve().parents \
                    and not env_dir.is_symlink():
                shutil.rmtree(env_dir, ignore_errors=True)
        int_mod._save(root, data)
        msg = f"已卸载 MCP「{item_id}」的隔离安装目录"
    else:
        raise ValidationError("kind 只能是 pack/mcp")
    with _lock:
        data = _load(root)
        for j in data["jobs"]:
            if j["kind"] == kind and j["item_id"] == item_id \
                    and j["status"] == "installed":
                j["status"] = "uninstalled"
                _log(j, msg)
        _save(root, data)
    return {"ok": True, "message": msg}


# ---------- 岗位状态与执行前检查 ----------
def _job_overlay(root, kind, item_id, line_id):
    jobs = [j for j in _load(root)["jobs"]
            if j["kind"] == kind and j["item_id"] == item_id
            and (not line_id or j.get("line_id") == line_id)]
    if not jobs:
        return None
    j = jobs[-1]
    return {"job_id": j["id"], "status": j["status"],
            "status_label": STATUS_LABEL.get(j["status"], j["status"]),
            "message": j.get("message", ""),
            "manual_command": j.get("manual_command", "")}


def role_install_status(store, line_id):
    """岗位详情：每岗技能/MCP 安装状态（已装/安装中/失败/待确认）。"""
    from . import tasks as tasks_mod
    root = store.root
    roles = tasks_mod.list_roles(store, line_id)
    mcp_installed = int_mod._load(root)["mcp_installed"]
    out = []
    for r in roles:
        cp = r.get("capability_pack") or {}
        items = []
        for p in cp.get("open_source_packs", []):
            try:
                pack = cap_mod.get_pack(root, p["id"])
                st = cap_mod.install_status(root, pack)
            except ValidationError:
                st = {"status": "not_installed", "label": "未安装"}
            job = _job_overlay(root, "pack", p["id"], line_id)
            if job and st["status"] not in ("installed", "ready"):
                st = {"status": job["status"], "label": job["status_label"],
                      "detail": job["message"]}
            items.append({"kind": "pack", "id": p["id"], "name": p["name"],
                          "status": st["status"], "label": st["label"],
                          "detail": st.get("detail", ""),
                          "job": job})
        for s in cp.get("mcp_servers", []):
            installed = s["id"] in mcp_installed
            job = _job_overlay(root, "mcp", s["id"], line_id)
            if installed:
                st = {"status": "installed", "label": "已安装"}
            elif job:
                st = {"status": job["status"], "label": job["status_label"]}
            else:
                st = {"status": "not_installed", "label": "未安装"}
            items.append({"kind": "mcp", "id": s["id"], "name": s["name"],
                          "status": st["status"], "label": st["label"],
                          "detail": (job or {}).get("message", ""),
                          "job": job})
        # 待确认的 MCP 推荐（尚未赋予岗位）也显示在对应岗位下
        for j in _load(root)["jobs"]:
            if j["kind"] == "mcp" and j.get("line_id") == line_id \
                    and j.get("role") == r["name"] \
                    and j["status"] == "needs_confirm" \
                    and not any(i["id"] == j["item_id"] for i in items):
                items.append({"kind": "mcp", "id": j["item_id"],
                              "name": j["name"], "status": "needs_confirm",
                              "label": "待确认权限",
                              "detail": j.get("message", ""),
                              "job": {"job_id": j["id"],
                                      "status": j["status"],
                                      "status_label": "待确认权限",
                                      "message": j.get("message", "")}})
        out.append({"role": r["name"], "items": items})
    return {"auto_install": auto_install_enabled(root), "roles": out}


def ensure_ready_for_task(store, line_id, role_name):
    """执行前检查：缺失自动触发安装并返回阻断说明；就绪返回 None。"""
    status = role_install_status(store, line_id)
    blockers = []
    for r in status["roles"]:
        if role_name and r["role"] != role_name:
            continue
        for item in r["items"]:
            if item["status"] in ("installed", "ready", "guide"):
                continue
            blockers.append(item)
    if not blockers:
        return None
    # 自动触发缺失的工具型包安装（MCP 待确认不自动越权）
    if auto_install_enabled(store.root):
        sels = [{"pack_id": b["id"], "role": role_name}
                for b in blockers if b["kind"] == "pack"
                and b["status"] in ("not_installed", "failed",
                                    "uninstalled")]
        if sels:
            trigger_pack_installs(store, line_id, sels)
    names = "、".join(f"{b['name']}（{b['label']}）" for b in blockers)
    return {"error": f"岗位技能/MCP 未就绪，任务未执行：{names}。"
                     "自动安装已触发或待你确认权限，装好后再运行"
                     "（进度见岗位详情/能力包库，不假装可用）",
            "blockers": blockers}
