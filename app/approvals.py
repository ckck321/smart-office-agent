"""审批单与跨线交互：批准后才执行对应动作（原子迁移，只执行一次）。

类型：publish | payment | send_external | delete | cross_line | share
      | permission_change（关闭跨线/外发审批开关本身需审批）
      | sandbox_access（本地沙箱：任务声明的目录外访问/命令请求，
        批准前任务不执行，批准后一次性放行同一请求）
- 直创审批单与 request_* 走同一套类型/目标存在性校验，无法绕过。
- publish/payment/send_external 无外部执行器：批准后状态为
  approved_pending_manual，如实说明未自动执行，等待人工凭授权操作。
- share 只允许来源线 artifacts/（不含 artifacts/shared 回流）与
  materials/ 下文件；config.json/line.db/线目录根部敏感文件一律拒绝，
  软链逃逸经 resolve 后同样拦截。
- approve 用原子 UPDATE ... WHERE status IN ('pending','failed') 抢占
  processing + 锁，并发重复批准只能成功一次；执行失败转 failed
  并保存原因，可重试（执行动作幂等）或拒绝关闭，不卡死 pending。
- 审批单带可读 summary（删哪条线、从哪线共享什么到哪线等）。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import math
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import guardrails, security as security_mod, tasks as tasks_mod
from .errors import ConflictError, PermissionDeniedError, ValidationError

APPROVAL_TYPES = ("publish", "payment", "send_external",
                  "delete", "cross_line", "share", "permission_change",
                  "sandbox_access")
EXTERNAL_TYPES = ("publish", "payment", "send_external")
_LOCK = threading.Lock()


class ApprovalExecutionError(Exception):
    """批准后执行失败：审批单已转 failed 可重试。"""
    status_code = 409

    def __init__(self, message, approval=None):
        super().__init__(message)
        self.approval = approval


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _dict(store, row):
    d = dict(row)
    for key in ("payload", "result"):
        raw = d.get(key)
        if raw:
            try:
                d[key] = json.loads(raw)
            except (ValueError, TypeError):
                pass
        elif key == "payload":
            d[key] = {}
    payload = d.get("payload") if isinstance(d.get("payload"), dict) else {}
    d["from_line"] = payload.get("from_line") or payload.get("line_id")
    d["to_line"] = payload.get("to_line")
    if not d.get("summary"):
        try:
            d["summary"] = _make_summary(store, d["type"], payload)
        except Exception:
            d["summary"] = d["type"]
    d["title"] = d["summary"]
    return d


def _line_name(store, line_id):
    try:
        return store.require_line(line_id)["name"]
    except Exception:
        return str(line_id)


def _make_summary(store, type, payload):
    if type == "delete":
        lid = payload.get("line_id")
        return (f"删除线「{_line_name(store, lid)}」（{lid}）：将删除其目录、"
                "任务、成本、日志、岗位卡与模型配置（含本机 Key），不可恢复")
    if type == "cross_line":
        return (f"跨线转交：线「{_line_name(store, payload.get('from_line'))}」"
                f"→ 线「{_line_name(store, payload.get('to_line'))}」，"
                f"任务「{payload.get('task_title', '')}」")
    if type == "share":
        return (f"共享素材：线「{_line_name(store, payload.get('from_line'))}」"
                f"→ 线「{_line_name(store, payload.get('to_line'))}」，"
                f"文件 {payload.get('path', '')}")
    if type == "permission_change":
        return (f"关闭审批开关：线「{_line_name(store, payload.get('line_id'))}」"
                f"的 {', '.join((payload.get('changes') or {}).keys())}"
                " 将改为不需审批（删除审批仍锁定）")
    if type == "sandbox_access":
        kind_label = {"command": "执行命令",
                      "file_outside": "访问线目录外文件"}.get(
                          payload.get("kind"), payload.get("kind", ""))
        return (f"本地沙箱越界申请：线「{_line_name(store, payload.get('line_id'))}」"
                f"请求{kind_label}：{payload.get('target', '')}"
                f"（{payload.get('reason', '')}）；批准前任务不执行，"
                "批准后仅放行这一次同一请求")
    labels = {"publish": "发布", "payment": "付款", "send_external": "对外发送"}
    extra = ""
    if type == "payment" and payload.get("amount_cny") is not None:
        extra = f"，金额 {payload['amount_cny']} 元"
    line_part = ""
    if payload.get("line_id"):
        line_part = f"线「{_line_name(store, payload['line_id'])}」"
    return (f"{labels.get(type, type)}授权申请{line_part}："
            f"{payload.get('summary', '')}{extra}"
            "（批准仅记录授权，不自动执行，需人工操作）")


# ---------- 校验 ----------

def _require_str(value, field, max_len=1000):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} 不能为空且必须是文本")
    if len(value) > max_len:
        raise ValidationError(f"{field} 过长（最多 {max_len} 字）")
    return value.strip()


def _resolve_share_source(store, from_line, path):
    """共享源白名单：artifacts/（除 shared/ 回流）与 materials/ 下文件。"""
    if not isinstance(path, str) or not path.strip():
        raise ValidationError("共享素材路径不能为空")
    line_dir = store.line_dir(from_line)
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = line_dir / candidate
    # 任一组件是符号链接直接拒绝（即使指向线内：目标可被事后换走，
    # 批准时与执行时看到的就不是同一个文件）
    if security_mod.reject_symlink_components(line_dir, candidate):
        raise ValidationError(
            "共享素材路径含符号链接，已拒绝（防软链指向线外敏感文件）")
    line_dir = line_dir.resolve()
    resolved = candidate.resolve()  # 软链逃逸在此暴露
    allowed_roots = [line_dir / "artifacts", line_dir / "materials"]
    if not any(root in resolved.parents for root in allowed_roots):
        raise ValidationError(
            "共享素材只允许来源线 artifacts/ 与 materials/ 下文件；"
            "config.json、line.db 及线目录根部文件禁止共享")
    shared_dir = line_dir / "artifacts" / "shared"
    if shared_dir in resolved.parents or resolved.parent == shared_dir:
        raise ValidationError("不允许把已共享收到的素材再次转共享（artifacts/shared）")
    if not resolved.is_file():
        raise ValidationError(f"共享素材不存在或不是文件：{path}")
    return resolved


def _validate_payload(store, type, payload):
    """直创与 request_* 共用校验，返回规范化 payload。"""
    if type not in APPROVAL_TYPES:
        raise ValidationError(
            f"未知审批类型：{type}（可选 {', '.join(APPROVAL_TYPES)}）")
    if not isinstance(payload, dict):
        raise ValidationError("审批 payload 必须是对象")
    payload = dict(payload)
    if type == "delete":
        line_id = payload.get("line_id")
        store.require_line(line_id)  # 不存在 → KeyError 404
        return {"line_id": line_id}
    if type == "cross_line":
        from_line, to_line = payload.get("from_line"), payload.get("to_line")
        store.require_line(from_line)
        store.require_line(to_line)
        if from_line == to_line:
            raise ValidationError("跨线转交的来源线与目标线不能相同")
        perms = store.permissions_of(from_line)
        if not perms["allow_cross_line_request"]:
            raise PermissionDeniedError(
                "来源线权限已关闭跨线请求（allow_cross_line_request=false）")
        inner = payload.get("payload") or {}
        if not isinstance(inner, dict):
            raise ValidationError("转交 payload 必须是对象")
        # 跨线 payload 白名单：只允许任务单字段，拒绝夹带
        # _approval_id/sample/sandbox_requests/records/密钥等
        # 内部或越权字段（目标线任务 input 由此构造）
        allowed = {"goal", "acceptance", "assignee_role", "deliverable",
                   "priority", "note", "text", "deadline",
                   "deliverable_format", "budget_cny", "materials",
                   "links"}
        unknown = set(inner) - allowed
        if unknown:
            raise ValidationError(
                "跨线转交 payload 含不允许的字段："
                + "、".join(sorted(str(k) for k in unknown))
                + f"（只允许 {', '.join(sorted(allowed))}）")
        clean_inner = {}
        for key in ("goal", "acceptance", "assignee_role", "deliverable",
                    "note", "text", "deadline", "deliverable_format"):
            if inner.get(key) is not None:
                clean_inner[key] = _require_str(
                    inner[key], f"转交 payload.{key}", 5000) \
                    if str(inner[key]).strip() else ""
        if inner.get("priority") is not None:
            if inner["priority"] not in tasks_mod.TASK_PRIORITIES:
                raise ValidationError("转交 payload.priority 无效")
            clean_inner["priority"] = inner["priority"]
        if inner.get("budget_cny") is not None:
            budget = inner["budget_cny"]
            if isinstance(budget, bool) or \
                    not isinstance(budget, (int, float)) or \
                    not math.isfinite(float(budget)) or float(budget) <= 0:
                raise ValidationError("转交 payload.budget_cny 必须是有限正数")
            clean_inner["budget_cny"] = float(budget)
        for key in ("materials", "links"):
            if inner.get(key) is not None:
                value = inner[key]
                if not isinstance(value, list) or len(value) > 20 or \
                        not all(isinstance(x, str) and len(x) <= 1000
                                for x in value):
                    raise ValidationError(
                        f"转交 payload.{key} 必须是文本列表（最多 20 项）")
                clean_inner[key] = list(value)
        assignee = clean_inner.get("assignee_role", "")
        if assignee and tasks_mod.find_role(store, to_line, assignee) is None:
            raise ValidationError(
                f"目标线没有岗位「{assignee}」，跨线转交已拒绝；"
                "请改派目标线已有岗位")
        return {"from_line": from_line, "to_line": to_line,
                "task_title": _require_str(payload.get("task_title"),
                                           "转交任务标题", 200),
                "payload": clean_inner}
    if type == "share":
        from_line, to_line = payload.get("from_line"), payload.get("to_line")
        store.require_line(from_line)
        store.require_line(to_line)
        if from_line == to_line:
            raise ValidationError("共享素材的来源线与目标线不能相同")
        perms = store.permissions_of(from_line)
        if not perms["allow_cross_line_request"]:
            raise PermissionDeniedError(
                "来源线权限已关闭跨线请求（allow_cross_line_request=false）")
        source = _resolve_share_source(store, from_line, payload.get("path", ""))
        return {"from_line": from_line, "to_line": to_line,
                "path": str(source)}
    if type == "permission_change":
        line_id = payload.get("line_id")
        store.require_line(line_id)
        changes = payload.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise ValidationError("permission_change 缺少 changes")
        allowed = {"require_approval_cross_line", "require_approval_external"}
        for k, v in changes.items():
            if k not in allowed or v is not False:
                raise ValidationError(
                    "permission_change 只允许关闭跨线/外发审批开关"
                    "（删除审批不可关闭）")
        return {"line_id": line_id, "changes": dict(changes)}
    if type == "sandbox_access":
        line_id = payload.get("line_id")
        store.require_line(line_id)
        kind = payload.get("kind")
        if kind not in ("command", "file_outside"):
            raise ValidationError(
                "sandbox_access kind 必须是 command 或 file_outside")
        target = _require_str(payload.get("target"), "越界请求目标", 1000)
        reason = _require_str(payload.get("reason") or "任务声明需要",
                              "越界请求理由", 500)
        clean = {"line_id": line_id, "kind": kind, "target": target,
                 "reason": reason}
        clean["fingerprint"] = sandbox_fingerprint(clean)
        return clean
    # publish / payment / send_external
    summary = _require_str(payload.get("summary") or payload.get("title"),
                           "审批摘要（说明发布/付款/外发什么）")
    clean = {"summary": summary}
    line_id = payload.get("line_id")
    if line_id:
        store.require_line(line_id)
        perms = store.permissions_of(line_id)
        if not perms["allow_external_request"]:
            raise PermissionDeniedError(
                "该线权限已关闭外发/发布/付款请求（allow_external_request=false）")
        clean["line_id"] = line_id
    if type == "payment":
        amount = payload.get("amount_cny")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) \
                or not math.isfinite(float(amount)) or float(amount) <= 0:
            raise ValidationError("付款审批必须填写有限正数 amount_cny（元）")
        clean["amount_cny"] = float(amount)
        if payload.get("recipient"):
            clean["recipient"] = _require_str(payload["recipient"], "收款方", 200)
    for key in ("channel", "target"):
        if payload.get(key):
            clean[key] = _require_str(payload[key], key, 500)
    return clean


def _approval_not_required(store, type, payload):
    """权限开关已关闭对应审批时（关闭动作本身经审批），申请可直接生效。
    删除与 permission_change 永远需要审批。"""
    if type in ("cross_line", "share"):
        from . import switches as switches_mod
        if switches_mod.cross_link_enabled(
                store, payload["from_line"], payload["to_line"]):
            return True  # 用户已打开跨线开关 = 人工授权，直接生效
        perms = store.permissions_of(payload["from_line"])
        return not perms["require_approval_cross_line"]
    if type in EXTERNAL_TYPES and payload.get("line_id"):
        perms = store.permissions_of(payload["line_id"])
        return not perms["require_approval_external"]
    return False


def dedupe_key_for(type, payload):
    """请求去重键：同类型+同规范化 payload 的待处理单只保留一条
    （DB 部分唯一索引兜底并发）。外发类含金额/摘要，内容不同不合并。"""
    raw = json.dumps({"type": type, "payload": payload},
                     ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def create_approval(store, type, payload=None):
    payload = _validate_payload(store, type, payload or {})
    approval_id = "appr-" + uuid.uuid4().hex[:10]
    summary = _make_summary(store, type, payload)
    dedupe = dedupe_key_for(type, payload)
    try:
        with store.connect_global() as conn:
            conn.execute(
                "INSERT INTO approvals(id,type,status,payload,created_at,"
                "summary,dedupe_key) VALUES(?,?,'pending',?,?,?,?)",
                (approval_id, type, json.dumps(payload, ensure_ascii=False),
                 _now(), summary, dedupe))
            conn.commit()
    except sqlite3.IntegrityError:
        # 并发/重复请求撞唯一约束：返回已有的待处理单，不重复建单
        with store.connect_global() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE dedupe_key=? AND status IN "
                "('pending','processing','failed') ORDER BY created_at,id",
                (dedupe,)).fetchone()
        if row is None:
            raise
        existing = _dict(store, row)
        existing["deduplicated"] = True
        return existing
    approval = get_approval(store, approval_id)
    if _approval_not_required(store, type, payload):
        # 已由权限开关（经审批关闭）授权：立即执行并留痕，状态如实标注
        approval = approve(store, approval_id)
        approval["approval_skipped_by_permission"] = True
    return approval


def get_approval(store, approval_id):
    with store.connect_global() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?",
                           (approval_id,)).fetchone()
    if row is None:
        raise KeyError(f"审批单不存在：{approval_id}")
    return _dict(store, row)


def list_approvals(store, status=None):
    sql = "SELECT * FROM approvals"
    params = []
    if status:
        sql += " WHERE status=?"
        params.append(status)
    sql += " ORDER BY created_at,id"
    with store.connect_global() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_dict(store, r) for r in rows]


def pending_count(store):
    with store.connect_global() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM approvals WHERE status='pending'"
        ).fetchone()
    return int(row["c"])


def failed_count(store):
    with store.connect_global() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM approvals WHERE status='failed'"
        ).fetchone()
    return int(row["c"])


# ---------- 具体申请（与直创同一校验） ----------

def request_delete_line(store, line_id):
    store.require_line(line_id)
    for status in ("pending", "failed"):
        for a in list_approvals(store, status=status):
            if a["type"] == "delete" and a["payload"].get("line_id") == line_id:
                return a
    return create_approval(store, "delete", {"line_id": line_id})


def request_transfer(store, from_line, to_line, task_title, payload=None):
    return create_approval(store, "cross_line", {
        "from_line": from_line, "to_line": to_line,
        "task_title": task_title, "payload": payload or {}})


def request_share(store, from_line, to_line, path):
    return create_approval(store, "share", {
        "from_line": from_line, "to_line": to_line, "path": path})


def request_permission_change(store, line_id, changes):
    approval = create_approval(store, "permission_change",
                               {"line_id": line_id, "changes": changes})
    guardrails.log_event(store, line_id, "permission_change_requested",
                         input_summary=approval["summary"],
                         detail=f"approval={approval['id']}")
    return approval


def sandbox_fingerprint(payload):
    raw = json.dumps({k: payload.get(k, "") for k in
                      ("line_id", "kind", "target")},
                     ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def request_sandbox_access(store, line_id, kind, target, reason=""):
    """本地沙箱越界申请：同一请求已有 pending 单则复用，不重复建单。"""
    payload = _validate_payload(store, "sandbox_access", {
        "line_id": line_id, "kind": kind, "target": target,
        "reason": reason or "任务声明需要"})
    for a in list_approvals(store, status="pending"):
        if a["type"] == "sandbox_access" and \
                a["payload"].get("fingerprint") == payload["fingerprint"]:
            return a
    return create_approval(store, "sandbox_access", payload)


def consume_sandbox_authorization(store, line_id, kind, target):
    """查同一请求的一次性批准授权并原子消费；无授权返回 None。

    单条 UPDATE ... WHERE status='approved' AND consumed_at IS NULL
    + rowcount 校验：并发消费同一授权只能成功一次。
    授权只对同一线/同类/同一目标（指纹）有效，消费后不可复用。
    """
    fp = sandbox_fingerprint(
        {"line_id": line_id, "kind": kind, "target": target})
    with store.connect_global() as conn:
        rows = conn.execute(
            "SELECT id FROM approvals WHERE type='sandbox_access' "
            "AND status='approved' "
            "AND json_extract(payload,'$.fingerprint')=? "
            "ORDER BY created_at,id", (fp,)).fetchall()
    for row in rows:
        approval_id = row["id"]
        with store.connect_global() as conn:
            cur = conn.execute(
                "UPDATE approvals SET result=json_set("
                "CASE WHEN result='' OR result IS NULL THEN '{}' "
                "ELSE result END, '$.consumed_at', ?, "
                "'$.consumed_by_line', ?) "
                "WHERE id=? AND type='sandbox_access' "
                "AND status='approved' "
                "AND json_extract(payload,'$.fingerprint')=? "
                "AND (result='' OR result IS NULL OR "
                "json_extract(result,'$.consumed_at') IS NULL)",
                (_now(), line_id, approval_id, fp))
            conn.commit()
            if cur.rowcount != 1:
                continue  # 已被并发消费，试下一条
        guardrails.log_event(
            store, line_id, "sandbox_access_authorized",
            input_summary=f"{kind}: {target}"[:200],
            detail=f"approval={approval_id} 一次性授权已消费")
        return get_approval(store, approval_id)
    return None


def list_shares(store, to_line=None):
    sql = "SELECT * FROM shares"
    params = []
    if to_line:
        sql += " WHERE to_line=?"
        params.append(to_line)
    sql += " ORDER BY created_at,id"
    with store.connect_global() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


# ---------- 批准 / 拒绝（原子迁移） ----------

def _execute(store, approval):
    """执行动作（幂等，可重试）。失败抛错，审批单转 failed。"""
    type, payload = approval["type"], approval["payload"]
    if type == "delete":
        return store.delete_line(payload["line_id"])
    if type == "permission_change":
        line = store.apply_permissions(payload["line_id"], payload["changes"])
        return {"executed": True, "line_id": payload["line_id"],
                "permissions": line["permissions"]}
    if type == "cross_line":
        to_line = payload["to_line"]
        # 幂等：重试时若已为本审批建过任务，直接返回已有任务
        for t in tasks_mod.list_tasks(store, to_line):
            inp = t.get("input")
            if isinstance(inp, dict) and inp.get("_approval_id") == approval["id"]:
                return {"executed": True, "task_id": t["id"],
                        "to_line": to_line, "task": t, "already_existed": True}
        inner = dict(payload.get("payload") or {})
        inner["_approval_id"] = approval["id"]
        inner["_from_line"] = payload.get("from_line")
        task = tasks_mod.create_task(
            store, to_line, title=payload["task_title"],
            goal=str(inner.get("goal", "") or ""),
            assignee_role=str(inner.get("assignee_role", "") or ""),
            input=inner,
            acceptance=str(inner.get("acceptance", "") or ""),
            priority=str(inner.get("priority") or "normal"),
            deliverable=str(inner.get("deliverable", "") or ""))
        guardrails.log_event(
            store, to_line, "cross_line_transfer_received",
            input_summary=f"来自线 {payload.get('from_line')} 的转交任务：{task['title']}",
            detail=f"approval={approval['id']} task={task['id']}")
        return {"executed": True, "task_id": task["id"],
                "to_line": to_line, "task": task}
    if type == "share":
        from_line, to_line = payload["from_line"], payload["to_line"]
        with store.connect_global() as conn:
            existing = conn.execute(
                "SELECT * FROM shares WHERE approval_id=?",
                (approval["id"],)).fetchone()
        if existing:
            return {"executed": True, "share_id": existing["id"],
                    "shared_path": existing["shared_path"],
                    "from_line": from_line, "to_line": to_line,
                    "already_existed": True}
        source = _resolve_share_source(store, from_line, payload.get("path", ""))
        if source.stat().st_size > 100 * 1024 * 1024:
            raise ValidationError("共享素材过大（上限 100MB），已拒绝")
        to_dir = store.line_dir(to_line)
        dest_dir = to_dir / "artifacts" / "shared"
        if security_mod.reject_symlink_components(to_dir, dest_dir):
            raise ValidationError(
                "目标线共享目录含符号链接，已拒绝（防写到线目录外）")
        dest_dir.mkdir(parents=True, exist_ok=True)
        if security_mod.reject_symlink_components(to_dir, dest_dir):
            raise ValidationError(
                "目标线共享目录含符号链接，已拒绝（防写到线目录外）")
        dest = dest_dir / source.name
        if dest.is_symlink():
            raise ValidationError("共享目标文件是符号链接，已拒绝覆盖")
        tmp = dest_dir / f".share-{uuid.uuid4().hex[:8]}.tmp"
        # O_NOFOLLOW 打开源文件：校验后被换成软链也读不到目标外文件
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        src_fd = os.open(str(source), flags)
        try:
            with os.fdopen(src_fd, "rb") as src_fh, \
                    open(tmp, "wb") as dst_fh:
                shutil.copyfileobj(src_fh, dst_fh)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        tmp.replace(dest)
        share_id = "share-" + uuid.uuid4().hex[:10]
        with store.connect_global() as conn:
            conn.execute(
                "INSERT INTO shares(id,from_line,to_line,source_path,shared_path,"
                "approval_id,created_at) VALUES(?,?,?,?,?,?,?)",
                (share_id, from_line, to_line, str(source), str(dest),
                 approval["id"], _now()))
            conn.commit()
        guardrails.log_event(
            store, to_line, "shared_material_received",
            input_summary=f"来自线 {from_line} 的共享素材：{source.name}",
            artifacts=[str(dest)], detail=f"approval={approval['id']}")
        return {"executed": True, "share_id": share_id,
                "shared_path": str(dest),
                "from_line": from_line, "to_line": to_line}
    if type == "sandbox_access":
        # 只记录一次性授权；真正放行发生在下一次运行同一任务时消费，
        # 本审批动作本身不执行命令、不访问目录外文件。
        return {"authorized": True, "executed": False,
                "one_time": True, "type": type,
                "fingerprint": payload.get("fingerprint", ""),
                "note": "已批准本地沙箱越界请求；下一次运行同一任务时"
                        "凭此放行一次，之后需重新申请。"}
    # publish / payment / send_external：只记录授权，未自动执行
    result = {"authorized": True, "executed": False,
              "manual_execution_required": True, "type": type,
              "note": "已人工批准并记录授权；系统未自动发布/付款/发送，"
                      "请人工凭此授权到对应平台操作，完成后自行留痕。"}
    line_id = payload.get("line_id")
    if line_id and store.line_exists(line_id):
        guardrails.log_event(
            store, line_id, f"approval_granted_{type}",
            input_summary=str(payload.get("summary", ""))[:200],
            detail=f"approval={approval['id']} 未自动执行，待人工操作")
    return result


def _claim(store, approval_id, to_status, from_statuses):
    placeholders = ",".join("?" for _ in from_statuses)
    with store.connect_global() as conn:
        cur = conn.execute(
            f"UPDATE approvals SET status=? WHERE id=? "
            f"AND status IN ({placeholders})",
            (to_status, approval_id, *from_statuses))
        conn.commit()
        return cur.rowcount == 1


def approve(store, approval_id):
    """原子抢占 pending/failed → processing 后执行，只成功一次。
    执行失败转 failed（保存原因）并抛 ApprovalExecutionError，可重试。"""
    with _LOCK:
        approval = get_approval(store, approval_id)
        if not _claim(store, approval_id, "processing",
                      ("pending", "failed")):
            current = get_approval(store, approval_id)
            raise ConflictError(
                f"审批单当前状态为 {current['status']}，不能重复审批"
                "（并发重复批准已被拦截）")
        try:
            result = _execute(store, approval)
        except Exception as e:
            failure = {"executed": False, "error": f"{type(e).__name__}: {e}",
                       "retryable": True,
                       "note": "执行失败，审批单已标记 failed，可重试批准或拒绝关闭"}
            with store.connect_global() as conn:
                conn.execute(
                    "UPDATE approvals SET status='failed', result=? WHERE id=?",
                    (json.dumps(failure, ensure_ascii=False), approval_id))
                conn.commit()
            raise ApprovalExecutionError(
                f"审批执行失败（可重试）：{e}",
                approval=get_approval(store, approval_id)) from None
        final_status = ("approved_pending_manual"
                        if approval["type"] in EXTERNAL_TYPES else "approved")
        with store.connect_global() as conn:
            conn.execute(
                "UPDATE approvals SET status=?, result=?, decided_at=? WHERE id=?",
                (final_status,
                 json.dumps(result, ensure_ascii=False, default=str),
                 _now(), approval_id))
            conn.commit()
        return get_approval(store, approval_id)


def reject(store, approval_id, comment=""):
    with _LOCK:
        get_approval(store, approval_id)
        if not _claim(store, approval_id, "rejected",
                      ("pending", "failed")):
            current = get_approval(store, approval_id)
            raise ConflictError(
                f"审批单当前状态为 {current['status']}，不能重复审批")
        with store.connect_global() as conn:
            conn.execute(
                "UPDATE approvals SET result=?, decided_at=? WHERE id=?",
                (json.dumps({"rejected": True, "executed": False,
                             "comment": str(comment or "")},
                            ensure_ascii=False), _now(), approval_id))
            conn.commit()
        return get_approval(store, approval_id)
