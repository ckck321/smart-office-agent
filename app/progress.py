"""任务真实阶段进度推导（v1.3.2）。

只用任务状态、心跳、审查历史、产物与线日志推导，绝不伪造完成百分比：
进度条是「阶段刻度」（排队→执行→审查→完成共 4 段），界面明示。
无细粒度事件时给阶段+已用时+当前动作，动作来自真实日志/状态。
"""
from __future__ import annotations

from datetime import datetime

STAGES = [
    {"key": "queued", "label": "排队"},
    {"key": "executing", "label": "执行"},
    {"key": "review", "label": "审查"},
    {"key": "done", "label": "完成"},
]
_STAGE_INDEX = {s["key"]: i for i, s in enumerate(STAGES)}

_ACTION_LABELS = {
    "task_submitted_to_deerflow": "已提交智能体执行",
    "task_manual_start": "人工开始执行",
    "task_run_failed": "执行失败",
    "task_cancelled": "任务已取消",
    "material_uploaded": "资料已上传",
    "invoice_ledger_run": "台账本地校验",
}


def _parse(ts):
    try:
        return datetime.strptime(str(ts or ""), "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return None


def _elapsed(task, now=None):
    start = _parse(task.get("heartbeat_at")) or _parse(task.get("created_at"))
    if not start:
        return None
    end = now or datetime.now()
    if task.get("status") in ("done", "cancelled"):
        end = _parse(task.get("updated_at")) or end
    secs = max(0, int((end - start).total_seconds()))
    if secs < 60:
        return f"{secs} 秒"
    if secs < 3600:
        return f"{secs // 60} 分 {secs % 60} 秒"
    return f"{secs // 3600} 小时 {(secs % 3600) // 60} 分"


def task_progress(task, logs=None, now=None):
    """返回单任务进度：stage/阶段刻度/当前动作/已用时/事件时间线。"""
    status = task.get("status") or "pending"
    error = (task.get("error") or "").strip()
    if status == "pending" and error:
        stage, label, action = "executing", "执行失败待重试", error[:120]
    elif status == "pending":
        stage, label = "queued", "排队等待执行"
        action = "等待岗位开始处理"
    elif status == "running":
        stage, label = "executing", "执行中"
        action = "人工执行中" if task.get("receipt_manual") or task.get("manual") \
            else "智能体执行中"
    elif status == "review":
        stage, label, action = "review", "待审查", "产物已提交，等待审查岗验收"
    elif status == "done":
        stage, label, action = "done", "已完成", "审查通过，任务完成"
    elif status == "rejected":
        stage, label = "executing", "已打回待修改"
        action = (task.get("review_comment") or "审查打回，等待修改重交")[:120]
    elif status == "cancelled":
        stage, label, action = "queued", "已取消", "任务已取消，不再执行"
    else:
        stage, label, action = "queued", status, ""
    idx = _STAGE_INDEX[stage]
    # 阶段刻度：当前段半亮用 segments 状态表达，不换算成完成百分比
    segments = []
    for i, s in enumerate(STAGES):
        if status == "done":
            state = "done"
        elif status == "cancelled":
            state = "cancelled" if i == 0 else "todo"
        elif i < idx:
            state = "done"
        elif i == idx:
            state = "failed" if (status == "pending" and error) else \
                ("rejected" if status == "rejected" else "current")
        else:
            state = "todo"
        segments.append({**s, "state": state})
    events = _events(task, logs)
    if status == "running":
        log_events = [e for e in events if e.get("kind") in _ACTION_LABELS]
        if log_events:
            action = log_events[-1]["label"]
    return {
        "stage": stage, "stage_label": label, "status": status,
        "stage_index": idx, "stage_total": len(STAGES),
        "segments": segments, "current_action": action,
        "elapsed": _elapsed(task, now),
        "heartbeat_at": task.get("heartbeat_at") or "",
        "events": events,
        "note": "阶段进度（排队→执行→审查→完成），非完成百分比",
    }


def _events(task, logs=None):
    events = []
    if task.get("created_at"):
        events.append({"ts": task["created_at"], "kind": "created",
                       "label": "任务创建，进入队列"})
    title = task.get("title") or ""
    for log in logs or []:
        summary = log.get("input_summary") or ""
        if title and title not in summary and task.get("id") not in summary:
            continue
        label = _ACTION_LABELS.get(log.get("action"), "")
        if label:
            events.append({"ts": log.get("ts") or log.get("created_at") or "",
                           "kind": log.get("action"), "label": label})
    for h in task.get("review_history") or []:
        if not isinstance(h, dict):
            continue
        approved = h.get("approved")
        events.append({
            "ts": h.get("ts") or h.get("at") or "",
            "kind": "review",
            "label": ("审查通过" if approved else "审查打回")
                     + (f"：{h.get('comment')}" if h.get("comment") else ""),
        })
    artifacts = task.get("artifacts") or []
    if artifacts and task.get("status") in ("review", "done", "rejected"):
        events.append({"ts": task.get("updated_at") or "", "kind": "artifact",
                       "label": f"产物已生成（{len(artifacts)} 个文件）"})
    if task.get("status") == "done":
        events.append({"ts": task.get("updated_at") or "", "kind": "done",
                       "label": "任务完成"})
    if task.get("status") == "cancelled":
        events.append({"ts": task.get("updated_at") or "", "kind": "cancelled",
                       "label": "任务取消"})
    if task.get("error") and task.get("status") == "pending":
        events.append({"ts": task.get("updated_at") or "", "kind": "failed",
                       "label": "执行失败：" + str(task["error"])[:120]})
    events.sort(key=lambda e: e.get("ts") or "")
    return events[-20:]


def line_flow(roles, tasks):
    """线内流程图数据：岗位节点（当前任务数/状态）+ 流向（按岗位顺序与打回）。"""
    nodes = []
    for i, role in enumerate(roles or []):
        keys = {role.get("role"), role.get("name"), role.get("id"),
                role.get("role_id")}
        keys.discard(None); keys.discard("")
        mine = [t for t in tasks or []
                if t.get("assignee_role") in keys]
        running = [t for t in mine if t.get("status") == "running"]
        review = [t for t in mine if t.get("status") == "review"]
        rejected = [t for t in mine if t.get("status") == "rejected"]
        state = ("busy" if running else "attention" if (review or rejected)
                 else "idle")
        current = (running or review or rejected or [None])[0]
        nodes.append({
            "role_id": role.get("id") or role.get("role_id") or "",
            "name": role.get("name") or role.get("role") or f"岗位{i+1}",
            "state": state, "task_total": len(mine),
            "current_task": current.get("title") if current else "",
            "current_status": current.get("status") if current else "",
        })
    edges = []
    for i in range(len(nodes) - 1):
        active = nodes[i]["state"] == "busy" or \
            nodes[i + 1]["state"] in ("busy", "attention")
        edges.append({"from": i, "to": i + 1, "kind": "handoff",
                      "active": bool(active)})
    # 打回回流：有 rejected 任务时，审查岗→制作岗（或任务所属岗）回流边
    review_idx = next((i for i, n in enumerate(nodes)
                       if "审查" in n["name"]), None)
    rejected_tasks = [t for t in tasks or [] if t.get("status") == "rejected"]
    if review_idx is not None and rejected_tasks:
        target = 0
        for i, role in enumerate(roles or []):
            keys = {role.get("role"), role.get("name"), role.get("id"),
                    role.get("role_id")}
            if rejected_tasks[0].get("assignee_role") in keys:
                target = i
                break
        if target != review_idx:
            edges.append({"from": review_idx, "to": target,
                          "kind": "reject", "active": True})
    return {"nodes": nodes, "edges": edges}
