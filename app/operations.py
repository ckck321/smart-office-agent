"""v1.5 运营中心：诊断 / 首次向导 / 成本看板 / 结果预览 /
定时任务 / 自动备份 / 线健康度。

口径：全部真实数据（本机记账、真实文件、真实状态），不伪造
余额、不假装执行。定时任务只建任务单（派活），执行仍走既有
门禁与审批；备份不含 API Key，恢复为导入新线（不覆盖现有）。
"""
from __future__ import annotations

import importlib.util
import json
import mimetypes
import os
import shutil
import sys
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from . import approvals, guardrails, knowledge as kb, model_pool as pool_mod
from . import sandbox as sandbox_mod
from . import tasks as tasks_mod
from .errors import ValidationError

ONBOARDING_KEY = "v150_onboarding"
SCHEDULES_KEY = "v150_schedules"
BACKUP_KEY = "v150_backup"
_lock = threading.Lock()

PREVIEW_KINDS = {
    ".md": "document", ".txt": "document", ".html": "document",
    ".htm": "document", ".docx": "document", ".doc": "document",
    ".pdf": "pdf",
    ".csv": "table", ".tsv": "table", ".xlsx": "table", ".xls": "table",
    ".json": "document", ".log": "document",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".webp": "image", ".svg": "image", ".bmp": "image",
    ".mp4": "video", ".webm": "video", ".mov": "video", ".m4v": "video",
    ".mp3": "audio", ".wav": "audio",
}
TEXT_PREVIEW_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".log",
                     ".html", ".htm"}
MAX_PREVIEW_BYTES = 64 * 1024
MAX_FILE_SERVE_BYTES = 200 * 1024 * 1024


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _today():
    return date.today().isoformat()


# ---------- 线健康度 ----------

def line_health(store, line):
    """规则评分（非 AI）：状态/模型/预算/打回/失败/待审批/质量。"""
    lid = line["id"]
    task_list = tasks_mod.list_tasks(store, lid)
    counts = {}
    for t in task_list:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    failed = sum(1 for t in task_list
                 if t["status"] == "pending" and t.get("error"))
    budget = guardrails.budget_status(store, lid)
    pending_appr = sum(
        1 for a in approvals.list_approvals(store, status="pending")
        if (a.get("payload") or {}).get("line_id") == lid)
    qualities = [t["quality"]["score"] for t in task_list
                 if isinstance(t.get("quality"), dict)
                 and isinstance(t["quality"].get("score"), (int, float))]
    score, reasons = 100, []
    if line["status"] != "running":
        score -= 15
        reasons.append("线已停止")
    if not line.get("model_verified"):
        score -= 15
        reasons.append("模型未验证连通")
    if budget["over_budget"]:
        score -= 25
        reasons.append("今日超预算已停线")
    elif budget["budget_daily_cny"] and budget["spent_today_cny"] >= \
            budget["budget_daily_cny"] * 0.8:
        score -= 8
        reasons.append("预算已用超 80%")
    if counts.get("rejected"):
        score -= min(20, counts["rejected"] * 7)
        reasons.append(f"{counts['rejected']} 个任务被打回待改")
    if failed:
        score -= min(20, failed * 10)
        reasons.append(f"{failed} 个任务执行失败待重试")
    if pending_appr:
        score -= min(10, pending_appr * 3)
        reasons.append(f"{pending_appr} 个审批待处理")
    if budget["has_unknown_costs"]:
        score -= 5
        reasons.append("有未知成本未记账")
    if qualities:
        avg_q = sum(qualities) / len(qualities)
        if avg_q < 70:
            score -= 10
            reasons.append(f"产出质量均分 {avg_q:.0f} 偏低")
    else:
        avg_q = None
    score = max(0, min(100, score))
    level = "健康" if score >= 85 else "关注" if score >= 65 else "风险"
    return {"line_id": lid, "name": line["name"], "score": score,
            "level": level, "reasons": reasons or ["运行正常"],
            "task_counts": counts, "failed": failed,
            "pending_approvals": pending_appr,
            "spent_today_cny": budget["spent_today_cny"],
            "budget_daily_cny": budget["budget_daily_cny"],
            "avg_quality": round(avg_q, 1) if avg_q is not None else None,
            "source": "规则评分（真实状态推导，非 AI 判断）"}


def health_board(store):
    items = [line_health(store, l) for l in store.list_lines()]
    avg = round(sum(i["score"] for i in items) / len(items), 1) \
        if items else None
    return {"lines": items, "avg_score": avg,
            "risk_count": sum(1 for i in items if i["level"] == "风险")}


# ---------- 首次运行 3 分钟向导 ----------

def onboarding(store):
    saved = store.get_global_setting(ONBOARDING_KEY, {}) or {}
    lines = store.list_lines()
    real_lines = [l for l in lines if not l.get("is_example")]
    pool = pool_mod.public_pool(store.root)
    kb_stats = kb.list_docs(store.root, limit=1)["stats"]
    task_total = sum(len(tasks_mod.list_tasks(store, l["id"]))
                     for l in lines)
    sandbox = sandbox_mod.public_settings(store.get_sandbox_settings())
    backups = list_backups(store)["backups"]
    steps = [
        {"id": "sandbox", "title": "确认沙箱模式",
         "detail": "本地沙箱不用装 Docker，勾选确认风险后解锁执行",
         "done": bool(sandbox.get("ready")),
         "view": "setup", "minutes": 0.5},
        {"id": "model", "title": "填模型 Key（免费优先）",
         "detail": "模型池先填免费额度，主力 DeepSeek 兜底；或给一条线填 Key 并检测",
         "done": bool(pool["entries"]) or any(
             l.get("model_verified") for l in lines),
         "view": "operations", "ops_tab": "costs", "minutes": 1},
        {"id": "line", "title": "建第一条业务线",
         "detail": "说白话目标，软件自动生成岗位与技能；示例线不算",
         "done": bool(real_lines), "view": "lines", "minutes": 1},
        {"id": "knowledge", "title": "放资料进知识库",
         "detail": "拖拽文件或授权文件夹吸收，岗位自动检索引用",
         "done": kb_stats["docs"] > 0, "view": "knowledge",
         "minutes": 0.5},
        {"id": "dispatch", "title": "派第一个活",
         "detail": "点「＋ 派活」选岗位写目的，可语音、可传资料",
         "done": task_total > 0, "view": "office", "minutes": 0.5},
        {"id": "backup", "title": "做一次备份",
         "detail": "一键备份到本机（不含 Key），以后自动提醒",
         "done": bool(backups), "view": "operations",
         "ops_tab": "backup", "minutes": 0.5},
    ]
    done = sum(1 for s in steps if s["done"])
    return {"steps": steps, "done": done, "total": len(steps),
            "dismissed": bool(saved.get("dismissed")),
            "complete": done == len(steps),
            "note": "约 3 分钟走完；每步完成状态按真实数据判定"}


def save_onboarding(store, body):
    body = body or {}
    saved = store.get_global_setting(ONBOARDING_KEY, {}) or {}
    if "dismissed" in body:
        if not isinstance(body["dismissed"], bool):
            raise ValidationError("dismissed 必须是 true/false")
        saved["dismissed"] = body["dismissed"]
    store.set_global_setting(ONBOARDING_KEY, saved)
    return onboarding(store)


# ---------- 一键诊断中心 ----------

def _dep_ok(module):
    try:
        return importlib.util.find_spec(module) is not None
    except Exception:  # noqa: BLE001
        return False


def diagnostics(store, project_root, setup):
    items = []

    def add(id_, name, level, detail, fix="", view="", ops_tab=""):
        items.append({"id": id_, "name": name, "level": level,
                      "ok": level == "ok", "detail": detail,
                      "fix": fix, "view": view, "ops_tab": ops_tab})

    for c in setup["checks"]:
        add(c["id"], c["name"], "ok" if c["ok"] else "bad",
            c["detail"], c.get("fix", ""), "setup")
    pool = pool_mod.public_pool(store.root)
    free = [e for e in pool["entries"] if e["kind"] == "free"]
    main = [e for e in pool["entries"] if e["kind"] == "main"]
    if main and free:
        add("model_pool", "模型池", "ok",
            f"免费 {len(free)} 家 + 主力 {len(main)} 家，免费优先自动切换",
            "", "operations", "costs")
    elif pool["entries"]:
        add("model_pool", "模型池", "warn",
            f"已有 {len(pool['entries'])} 个条目，"
            + ("缺主力兜底" if not main else "缺免费层省钱"),
            "在成本看板按免费清单注册，或补主力 Key",
            "operations", "costs")
    else:
        add("model_pool", "模型池", "warn", "尚未配置模型池条目",
            "按免费清单注册一家免费的，再填主力兜底",
            "operations", "costs")
    kb_stats = kb.list_docs(store.root, limit=1)["stats"]
    add("knowledge", "知识库",
        "ok" if kb_stats["docs"] else "warn",
        f"已吸收 {kb_stats['docs']} 份资料（图片 {kb_stats['images']}、"
        f"待 OCR/无文本 {kb_stats['no_text']}）",
        "" if kb_stats["docs"] else "到知识库拖拽资料或授权文件夹吸收",
        "knowledge")
    deps = [("pip", "能力包自动安装"), ("rapidocr_onnxruntime", "图片 OCR"),
            ("pypdf", "PDF 深度提取"), ("docx", "Word 生成"),
            ("openpyxl", "Excel 台账")]
    missing = [label for mod, label in deps if not _dep_ok(mod)]
    add("dependencies", "本地依赖",
        "ok" if not missing else "warn",
        "常用依赖齐全" if not missing
        else "未装：" + "、".join(missing) + "（用时可在能力包库一键安装）",
        "" if not missing else "到能力包库安装对应工具包（隔离目录）",
        "capabilities")
    node = shutil.which("node")
    ffmpeg = shutil.which("ffmpeg")
    add("external_tools", "外部工具",
        "ok" if node and ffmpeg else "warn",
        f"Node.js {'已装' if node else '未装（MCP npm 类需要）'}；"
        f"FFmpeg {'已装' if ffmpeg else '未装（视频剪辑需要）'}",
        "按需到官网安装，或用能力包库的工具型包替代",
        "capabilities")
    try:
        free_gb = shutil.disk_usage(store.root).free / 1024 ** 3
        add("disk", "磁盘空间", "ok" if free_gb > 2 else "warn",
            f"数据盘剩余 {free_gb:.1f} GB",
            "" if free_gb > 2 else "清理磁盘或把软件移到空间更大的盘",
            "operations", "backup")
    except OSError as e:
        add("disk", "磁盘空间", "warn", f"无法检测：{e}", "", "operations")
    backup = backup_status(store)
    add("backup", "备份",
        "ok" if backup["backups"] and not backup["reminder_due"]
        else "warn",
        backup["detail"],
        "" if backup["backups"] and not backup["reminder_due"]
        else "到备份页一键备份（不含 Key）",
        "operations", "backup")
    sched = list_schedules(store)
    add("schedules", "定时任务", "ok",
        f"已启用 {sum(1 for s in sched if s['enabled'])} / 共 {len(sched)} 个",
        "", "operations", "schedules")
    health = health_board(store)
    add("line_health", "线健康度",
        "ok" if not health["risk_count"] else "warn",
        f"平均 {health['avg_score']} 分，风险线 {health['risk_count']} 条"
        if health["lines"] else "尚无业务线",
        "看健康度看板逐线处理" if health["risk_count"] else "",
        "operations", "health")
    bad = sum(1 for i in items if i["level"] == "bad")
    warn = sum(1 for i in items if i["level"] == "warn")
    return {"items": items, "bad": bad, "warn": warn,
            "ok": len(items) - bad - warn, "checked_at": _now(),
            "ready": setup["ready"],
            "note": "逐项真实检测；红色项会锁定智能体执行，黄色项不阻断"}


# ---------- 成本余额看板 ----------

def cost_board(store, days=7):
    days = max(1, min(90, int(days or 7)))
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    pool = pool_mod.public_pool(store.root)
    by_line, by_role, by_model, by_date = [], {}, {}, {}
    total, unknown = 0.0, 0
    for line in store.list_lines():
        tasks = {t["id"]: t for t in tasks_mod.list_tasks(store, line["id"])}
        line_total, line_unknown = 0.0, 0
        with store.connect_line(line["id"]) as conn:
            rows = conn.execute(
                "SELECT * FROM costs WHERE date>=? "
                "AND COALESCE(entry_kind,'actual')<>'reservation'",
                (since,)).fetchall()
        for r in rows:
            if not r["cost_known"]:
                unknown += 1
                line_unknown += 1
                continue
            amt = float(r["amount_cny"] or 0)
            total += amt
            line_total += amt
            by_date[r["date"]] = by_date.get(r["date"], 0) + amt
            model = r["model"] or "未标注模型"
            by_model[model] = by_model.get(model, 0) + amt
            task = tasks.get(r["task_id"]) or {}
            role = task.get("assignee_role") or "未分配/系统"
            by_role[role] = by_role.get(role, 0) + amt
        budget = guardrails.budget_status(store, line["id"])
        by_line.append({"line_id": line["id"], "name": line["name"],
                        "cost_cny": round(line_total, 4),
                        "unknown": line_unknown,
                        "spent_today_cny": budget["spent_today_cny"],
                        "budget_daily_cny": budget["budget_daily_cny"]})
    entries = []
    for e in pool["entries"]:
        u = e["usage_today"]
        entries.append({**{k: e[k] for k in
                           ("id", "name", "kind", "model", "enabled",
                            "daily_request_cap", "daily_token_cap",
                            "remaining_requests_est", "last_error")},
                        "usage_today": u})
    free_today = sum(e["usage_today"]["cost_cny"] for e in entries
                     if e["kind"] == "free")
    main_today = sum(e["usage_today"]["cost_cny"] for e in entries
                     if e["kind"] == "main")
    return {
        "days": days, "since": since,
        "total_cny": round(total, 4), "unknown_count": unknown,
        "by_line": sorted(by_line, key=lambda x: -x["cost_cny"]),
        "by_role": [{"role": k, "cost_cny": round(v, 4)}
                    for k, v in sorted(by_role.items(),
                                       key=lambda x: -x[1])],
        "by_model": [{"model": k, "cost_cny": round(v, 4)}
                     for k, v in sorted(by_model.items(),
                                        key=lambda x: -x[1])],
        "by_date": [{"date": d, "cost_cny": round(by_date.get(d, 0), 4)}
                    for d in [(date.today() - timedelta(days=i)).isoformat()
                              for i in range(days - 1, -1, -1)]],
        "pool_entries": entries,
        "pool_today": {"free_cost_cny": round(free_today, 4),
                       "main_cost_cny": round(main_today, 4)},
        "note": "本机真实记账汇总；免费额度剩余为按本机用量估算，"
                "以各平台控制台为准；未知成本单独计数不冒充 0",
    }


# ---------- 结果文件预览 ----------

def _kind_of(name):
    return PREVIEW_KINDS.get(Path(name).suffix.lower(), "other")


def list_results(store, limit=200):
    items = []
    for line in store.list_lines():
        for t in tasks_mod.list_tasks(store, line["id"]):
            for a in tasks_mod.list_artifacts(store, line["id"], t["id"]):
                if not a["exists"]:
                    continue
                item = {"line_id": line["id"], "line_name": line["name"],
                        "task_id": t["id"], "task_title": t["title"],
                        "task_status": t["status"],
                        "name": a["name"], "size": a["size"],
                        "modified_at": a["modified_at"],
                        "kind": _kind_of(a["name"])}
                if Path(a["name"]).suffix.lower() in TEXT_PREVIEW_EXTS \
                        and (a["size"] or 0) <= MAX_PREVIEW_BYTES * 4:
                    try:
                        text = Path(a["path"]).read_bytes()[:MAX_PREVIEW_BYTES]
                        item["preview_text"] = text.decode(
                            "utf-8", "replace")
                        item["preview_truncated"] = \
                            (a["size"] or 0) > MAX_PREVIEW_BYTES
                    except OSError:
                        item["preview_text"] = ""
                items.append(item)
    items.sort(key=lambda x: x["modified_at"] or "", reverse=True)
    return {"items": items[:limit], "total": len(items),
            "note": "只列本线任务产物目录内真实文件；文档/表格/图片/"
                    "视频/PDF 可在软件内预览，其余可下载"}


def result_file(store, line_id, task_id, name):
    """返回 (bytes, content_type, filename)；只允许产物清单内文件。"""
    safe = Path(str(name or "")).name
    if not safe or safe != str(name):
        raise ValidationError("文件名不合法")
    for a in tasks_mod.list_artifacts(store, line_id, task_id):
        if a["name"] == safe and a["exists"]:
            p = Path(a["path"])
            if p.stat().st_size > MAX_FILE_SERVE_BYTES:
                raise ValidationError("文件过大（>200MB），请到产物目录打开")
            ctype = mimetypes.guess_type(safe)[0] \
                or "application/octet-stream"
            return p.read_bytes(), ctype, safe
    raise ValidationError("结果文件不存在或不在产物清单内")


# ---------- 定时任务（自动派活） ----------

def _schedules(store):
    # global_settings 只回 dict，列表包装存储
    data = store.get_global_setting(SCHEDULES_KEY, {}) or {}
    items = data.get("items") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _save_schedules(store, items):
    store.set_global_setting(SCHEDULES_KEY, {"items": items})


def _next_run(freq, at_time, weekday, after=None):
    after = after or datetime.now()
    hh, mm = (int(x) for x in at_time.split(":"))
    cand = after.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if freq == "daily":
        if cand <= after:
            cand += timedelta(days=1)
    else:  # weekly, weekday 0=周一
        delta = (int(weekday) - cand.weekday()) % 7
        cand += timedelta(days=delta)
        if cand <= after:
            cand += timedelta(days=7)
    return cand.isoformat(timespec="seconds")


def list_schedules(store):
    return sorted(_schedules(store), key=lambda s: s.get("next_run", ""))


def save_schedule(store, body):
    body = body or {}
    line_id = str(body.get("line_id") or "").strip()
    store.require_line(line_id)
    title = str(body.get("title") or "").strip()
    if not title:
        raise ValidationError("定时任务标题必填")
    freq = str(body.get("freq") or "daily")
    if freq not in ("daily", "weekly"):
        raise ValidationError("freq 只能是 daily/weekly")
    at_time = str(body.get("at_time") or "09:00").strip()
    try:
        hh, mm = (int(x) for x in at_time.split(":"))
        assert 0 <= hh <= 23 and 0 <= mm <= 59
        at_time = f"{hh:02d}:{mm:02d}"
    except (ValueError, AssertionError):
        raise ValidationError("at_time 须为 HH:MM") from None
    weekday = body.get("weekday", 0)
    if not isinstance(weekday, int) or not 0 <= weekday <= 6:
        raise ValidationError("weekday 须为 0-6（0=周一）")
    role = str(body.get("assignee_role") or "").strip()
    if role and tasks_mod.find_role(store, line_id, role) is None:
        raise ValidationError(f"本线没有岗位「{role}」")
    with _lock:
        items = _schedules(store)
        sid = str(body.get("id") or "").strip()
        existing = next((s for s in items if s["id"] == sid), None)
        if sid and existing is None:
            raise ValidationError("定时任务不存在")
        item = existing or {"id": "sched-" + uuid.uuid4().hex[:10],
                            "created_at": _now(), "last_run": "",
                            "last_task_id": "", "run_count": 0}
        item.update({
            "line_id": line_id,
            "line_name": store.get_line(line_id)["name"],
            "title": title[:200],
            "goal": str(body.get("goal") or "")[:5000],
            "assignee_role": role, "freq": freq, "at_time": at_time,
            "weekday": weekday,
            "enabled": body.get("enabled", True) is not False,
            "deliverable": str(body.get("deliverable") or "")[:500],
        })
        item["next_run"] = _next_run(freq, at_time, weekday)
        if existing is None:
            items.append(item)
        _save_schedules(store, items)
    return {"schedules": list_schedules(store), "saved": item}


def delete_schedule(store, sid):
    with _lock:
        items = _schedules(store)
        kept = [s for s in items if s["id"] != sid]
        if len(kept) == len(items):
            raise ValidationError("定时任务不存在")
        _save_schedules(store, kept)
    return {"schedules": list_schedules(store)}


def run_schedule_now(store, sid):
    with _lock:
        items = _schedules(store)
        item = next((s for s in items if s["id"] == sid), None)
        if item is None:
            raise ValidationError("定时任务不存在")
        task = tasks_mod.create_task(
            store, item["line_id"], title=item["title"],
            goal=item.get("goal", ""),
            assignee_role=item.get("assignee_role", ""),
            input={"scheduled": True, "schedule_id": sid,
                   "note": "定时任务自动派活；执行走既有门禁/审批"},
            deliverable=item.get("deliverable", ""))
        item["last_run"] = _now()
        item["last_task_id"] = task["id"]
        item["run_count"] = int(item.get("run_count") or 0) + 1
        item["next_run"] = _next_run(item["freq"], item["at_time"],
                                     item.get("weekday", 0))
        _save_schedules(store, items)
    guardrails.log_event(store, item["line_id"], "schedule_dispatch",
                         input_summary=item["title"],
                         detail=f"定时派活 -> 任务 {task['id']}")
    return {"task": task, "schedule": item,
            "note": "已建任务单（派活）；执行仍走门禁，未就绪时排队不假装"}


def run_due_schedules(store, now=None):
    now = now or datetime.now()
    created = []
    for s in list_schedules(store):
        if not s.get("enabled"):
            continue
        try:
            due = datetime.fromisoformat(s.get("next_run") or "")
        except ValueError:
            continue
        if due <= now:
            try:
                created.append(run_schedule_now(store, s["id"])["task"]["id"])
            except Exception:  # noqa: BLE001 单个失败不拖垮调度
                continue
    return created


_scheduler_started = set()


def start_scheduler(store):
    key = str(store.root)
    with _lock:
        if key in _scheduler_started:
            return
        _scheduler_started.add(key)

    def loop():
        while True:
            time.sleep(30)
            try:
                run_due_schedules(store)
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=loop, daemon=True,
                     name="mla-scheduler").start()


# ---------- 自动备份提醒与一键恢复 ----------

def _backup_dir(store):
    d = Path(store.root) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_backups(store):
    d = _backup_dir(store)
    items = []
    for p in sorted(d.glob("backup-*.json"), reverse=True):
        if p.is_symlink() or not p.is_file():
            continue
        items.append({"name": p.name, "size": p.stat().st_size,
                      "created_at": datetime.fromtimestamp(
                          p.stat().st_mtime).isoformat(timespec="seconds")})
    return {"backups": items}


def backup_status(store):
    saved = store.get_global_setting(BACKUP_KEY, {}) or {}
    reminder_days = int(saved.get("reminder_days") or 7)
    items = list_backups(store)["backups"]
    last = items[0]["created_at"] if items else ""
    age_days = None
    if last:
        age_days = (datetime.now()
                    - datetime.fromisoformat(last)).days
    due = not items or (age_days is not None and age_days >= reminder_days)
    detail = (f"最近备份 {last}（{age_days} 天前），共 {len(items)} 份"
              if items else "尚无备份")
    if due and items:
        detail += f"，已超 {reminder_days} 天提醒周期"
    return {"backups": items, "last_backup_at": last,
            "age_days": age_days, "reminder_days": reminder_days,
            "reminder_due": due, "detail": detail,
            "note": "备份不含 API Key；恢复为导入新线，不覆盖现有数据"}


def create_backup(store):
    data = store.export_backup()
    name = "backup-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
    path = _backup_dir(store) / name
    if path.is_symlink():
        raise ValidationError("备份路径为符号链接，已拒绝")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {"created": name, **backup_status(store)}


def restore_backup(store, body):
    body = body or {}
    name = Path(str(body.get("name") or "")).name
    if body.get("confirm") is not True:
        raise ValidationError("恢复需 confirm=true 确认（导入为新线，不覆盖）")
    path = _backup_dir(store) / name
    if not name.startswith("backup-") or not path.is_file() \
            or path.is_symlink():
        raise ValidationError("备份文件不存在")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ValidationError("备份文件损坏（非 JSON）") from None
    result = store.import_backup(data)
    return {"restored_from": name, **result}


def save_backup_settings(store, body):
    body = body or {}
    days = body.get("reminder_days")
    if not isinstance(days, int) or not 1 <= days <= 90:
        raise ValidationError("reminder_days 须为 1-90 的整数")
    saved = store.get_global_setting(BACKUP_KEY, {}) or {}
    saved["reminder_days"] = days
    store.set_global_setting(BACKUP_KEY, saved)
    return backup_status(store)


# ---------- 顶栏状态中心 / 总览 ----------

def overview(store, setup):
    lines = store.list_lines()
    running = review = 0
    for l in lines:
        for t in tasks_mod.list_tasks(store, l["id"]):
            if t["status"] == "running":
                running += 1
            elif t["status"] == "review":
                review += 1
    kb_stats = kb.list_docs(store.root, limit=1)["stats"]
    health = health_board(store)
    return {
        "ready": setup["ready"],
        "missing": [c["name"] for c in setup["checks"] if not c["ok"]],
        "running_tasks": running, "review_tasks": review,
        "pending_approvals": approvals.pending_count(store),
        "spent_today_cny": round(
            sum(l["spent_today_cny"] for l in lines), 4),
        "knowledge_docs": kb_stats["docs"],
        "knowledge_images": kb_stats["images"],
        "line_count": len(lines),
        "health_avg": health["avg_score"],
        "health_risk": health["risk_count"],
        "onboarding": onboarding(store),
        "backup": backup_status(store),
        "schedules_enabled": sum(1 for s in list_schedules(store)
                                 if s["enabled"]),
    }
