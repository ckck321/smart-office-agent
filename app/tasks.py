"""岗位卡模板、任务单、回执、审查状态流转、中间产物落盘。

状态机：pending → running → review → done / rejected
- 回执只允许 running 状态提交；人工回执必须显式 manual=true 并在任务上
  标记 receipt_type=manual / receipt_manual=true，与智能体回执区分。
- 人工执行先经 manual_start（pending/rejected → running），再交人工回执。
- 打回（rejected）后可经 resubmit 重新提交回执（manual=true），
  打回理由保存在 review_comment 与 review_history 中可查。
- 所有状态迁移用原子 UPDATE ... WHERE status=旧值 + rowcount 校验，
  并发重复执行/回执/审查只能成功一次。
- 回执产物路径必须位于本线目录内且真实存在，拒绝 /etc/passwd 等越界
  与 config.json/line.db 等敏感文件登记。
- 产出质量门禁：回执（submit/resubmit）时按本线宪章 quality_tier
  档位（缺省 premium 高级）规则评分真实产物并落库 tasks.quality；
  审查通过时若评分未达阈值拒绝放行并说明问题，打回保留评分供整改
  对照；旧任务无 quality 记录时兼容放行（不追溯拦截）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import quality as quality_mod
from . import security as security_mod
from .errors import ConflictError, ValidationError

TASK_STATUSES = ("pending", "running", "review", "done", "rejected",
                 "cancelled")
TASK_PRIORITIES = ("high", "normal", "low")
PRIORITY_LABELS = {"high": "高", "normal": "中", "low": "低"}
_LOCK = threading.Lock()

_BASE_ROLES = [
    {"role": "controller", "name": "总控",
     "responsibility": "拆解目标、派单、汇总回执、把控预算与审批",
     "inputs": "线目标、任务单", "outputs": "子任务单、汇总报告",
     "acceptance": "子任务齐全且回执可追溯",
     "prompt": "你是总控岗位：先拆解目标与验收标准，再派单；汇总回执时核对产物与成本，未经审批不跨线、不外发、不删除。",
     "deliverable": "子任务单与汇总报告；验收：子任务齐全且回执可追溯",
     "avatar": {"style": "commander", "color": "#2f5fd0"}},
    {"role": "research", "name": "研究",
     "responsibility": "调研资料、核查事实与来源",
     "inputs": "研究问题、素材", "outputs": "研究笔记（附来源）",
     "acceptance": "关键结论有可核查来源",
     "prompt": "你是研究岗位：结论必须附可核查来源，区分事实、推断与未知，不编造数据。",
     "deliverable": "研究笔记（附来源）；验收：关键结论有可核查来源",
     "avatar": {"style": "scholar", "color": "#1d9e75"}},
    {"role": "production", "name": "制作",
     "responsibility": "按任务单产出交付物与中间产物",
     "inputs": "任务单、研究笔记", "outputs": "交付物文件、回执",
     "acceptance": "产物落盘且满足任务单验收标准",
     "prompt": "你是制作岗位：严格按任务单与验收标准产出，产物落盘到本线 artifacts 目录，回执写明产物路径与自检结果。",
     "deliverable": "交付物文件与回执；验收：产物落盘且满足任务单验收标准",
     "avatar": {"style": "maker", "color": "#f08c2e"}},
    {"role": "review", "name": "审查",
     "responsibility": "独立审查产物质量、风险与合规",
     "inputs": "回执、产物", "outputs": "审查结论（通过/打回及理由）",
     "acceptance": "审查意见具体、可执行",
     "prompt": "你是审查岗位：独立核对产物与验收标准，发现问题打回并写明具体理由，不放行样品数据冒充真实交付。",
     "deliverable": "审查结论（通过/打回及理由）；验收：意见具体、可执行",
     "avatar": {"style": "inspector", "color": "#d6455b"}},
]

_TEMPLATE_HINTS = {
    "blank": "",
    "invoice_ocr": "（发票台账线：票据识别、台账校验、异常清单）",
    "ecommerce_content": "（电商内容线：商品素材、文案、图片与上架前审查）",
    "research_report": "（研究报告线：资料调研、报告撰写、引用核查）",
}

_ROLE_FIELDS = ("name", "role", "responsibility", "inputs", "outputs",
                "acceptance", "prompt", "deliverable")


_ROLE_EXTRAS = {
    "controller": {"scope_out": "不亲自做具体交付物；不绕过审批跨线/外发/删除",
                   "tools": "任务单、审批中心、预算与日志",
                   "reports_to": "用户（老板）"},
    "research": {"scope_out": "不下无来源的结论；不直接对外发布",
                 "tools": "网页检索、素材库、引用核查",
                 "reports_to": "总控"},
    "production": {"scope_out": "不自验收自己的交付物；不直接发布/付款",
                   "tools": "文档/表格处理、本地校验引擎、产物目录",
                   "reports_to": "总控"},
    "review": {"scope_out": "不替制作改交付物；不放行样品冒充真实交付",
               "tools": "验收标准、异常清单、产物核对",
               "reports_to": "总控"},
}
_DEFAULT_BOUNDARY = {"publish": True, "payment": True,
                     "send_external": True, "delete": True}


def default_roles(template="blank"):
    hint = _TEMPLATE_HINTS.get(template, "")
    roles = []
    for i, r in enumerate(_BASE_ROLES):
        role = dict(r)
        if hint:
            role["responsibility"] = role["responsibility"] + hint
            role["prompt"] = role["prompt"] + hint
        role.update(_ROLE_EXTRAS.get(role["role"], {}))
        role["boundary"] = dict(_DEFAULT_BOUNDARY)
        role["id"] = f"role-{i + 1}"
        role["sort"] = i
        role["system_prompt"] = role["prompt"]
        roles.append(role)
    return roles


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _require_str(value, field, max_len=5000, allow_empty=True):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    if len(value) > max_len:
        raise ValidationError(f"{field} 过长（最多 {max_len} 字）")
    if not allow_empty and not value.strip():
        raise ValidationError(f"{field} 不能为空")
    return value


# ---------- 岗位卡 ----------

# ---------- 岗位形象（3D 办公室动态生成用，岗位数不固定） ----------
AVATAR_STYLES = ("auto", "commander", "scholar", "maker", "inspector",
                 "headset", "glasses", "cap", "scarf", "bow", "visor",
                 "bun", "spiky")
import re as _re
_HEX_COLOR = _re.compile(r"^#[0-9a-fA-F]{6}$")


def normalize_boundary(value):
    """权限边界：发布/付款/外发/删除默认需审批，只能显式改。"""
    out = dict(_DEFAULT_BOUNDARY)
    if value in (None, ""):
        return out
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return out
    if not isinstance(value, dict):
        raise ValidationError("岗位权限边界 boundary 必须是对象")
    for k in out:
        if k in value:
            if not isinstance(value[k], bool):
                raise ValidationError(f"权限边界 {k} 必须是 true/false")
            out[k] = value[k]
    return out


def normalize_avatar(value):
    """校验岗位形象配置，只保留白名单 style 与 #RRGGBB 颜色。"""
    if value in (None, ""):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    if not isinstance(value, dict):
        raise ValidationError("岗位形象 avatar 必须是对象")
    style = value.get("style", "auto")
    if style not in AVATAR_STYLES:
        raise ValidationError(f"岗位形象 style 不合法：{style}")
    color = value.get("color", "")
    if color and not _HEX_COLOR.match(str(color)):
        raise ValidationError("岗位形象 color 必须是 #RRGGBB 格式")
    out = {"style": style}
    if color:
        out["color"] = str(color).lower()
    return out



def list_roles(store, line_id):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT id,name,responsibility,inputs,outputs,acceptance,sort,"
            "role,prompt,deliverable,avatar,scope_out,tools,reports_to,boundary,capability "
            "FROM roles ORDER BY sort,id").fetchall()
    roles = []
    for r in rows:
        d = dict(r)
        try:
            d["avatar"] = normalize_avatar(d.get("avatar") or {})
        except ValidationError:
            d["avatar"] = {}
        try:
            d["boundary"] = normalize_boundary(d.get("boundary") or {})
        except ValidationError:
            d["boundary"] = dict(_DEFAULT_BOUNDARY)
        try:
            d["capability_pack"] = json.loads(d.get("capability") or "{}")
        except (ValueError, TypeError):
            d["capability_pack"] = {}
        cp = d.get("capability_pack") or {}
        d["why"] = cp.get("why", {})
        d["why_text"] = cp.get("why_text", "")
        d["builtin_skills"] = cp.get("builtin_skills", {})
        d["system_prompt"] = d.get("prompt", "")
        roles.append(d)
    return roles


def _merge_role_meta(r):
    cp = dict(r.get("capability_pack")) if isinstance(
        r.get("capability_pack"), dict) else {}
    if isinstance(r.get("why"), dict) and r["why"]:
        cp["why"] = r["why"]
    if r.get("why_text"):
        cp["why_text"] = r["why_text"]
    if isinstance(r.get("builtin_skills"), dict) and r["builtin_skills"]:
        merged = dict(cp.get("builtin_skills") or {})
        for k, v in r["builtin_skills"].items():
            if isinstance(v, list):
                cur = list(merged.get(k) or [])
                for item in v:
                    if item not in cur: cur.append(item)
                merged[k] = cur
            elif v:
                merged[k] = v
        cp["builtin_skills"] = merged
    return cp

def validate_roles(roles):
    """岗位卡全量校验并返回清洗结果（不落库，供建线事务预校验）。"""
    if not isinstance(roles, list):
        raise ValidationError("岗位卡必须是列表")
    if len(roles) > 24:
        raise ValidationError(
            f"一条线最多 24 个岗位（当前 {len(roles)} 个），请合并或拆线")
    # 先预扫描重复 id（冲突优先于字段完整性校验，返回 409）
    _ids = [r.get("id") for r in roles if isinstance(r, dict) and r.get("id")]
    if len(_ids) != len(set(_ids)):
        raise ConflictError("岗位卡 id 重复，请修改后重试")
    cleaned = []
    seen_ids = set()
    seen_role_keys = set()
    seen_names = set()
    for i, r in enumerate(roles):
        if not isinstance(r, dict):
            raise ValidationError(f"第 {i + 1} 张岗位卡必须是对象")
        name = _require_str(r.get("name", ""), f"第 {i + 1} 张岗位卡名称",
                            100, allow_empty=False).strip()
        role_id = r.get("id") or f"role-{uuid.uuid4().hex[:8]}"
        if not isinstance(role_id, str) or len(role_id) > 100:
            raise ValidationError(f"第 {i + 1} 张岗位卡 id 无效")
        if role_id in seen_ids:
            raise ConflictError(f"岗位卡 id 重复：{role_id}，请修改后重试")
        seen_ids.add(role_id)
        role_key = str(r.get("role", r.get("key", "")) or "").strip()
        if not role_key:
            raise ValidationError(
                f"岗位「{name}」标识 role 不能为空（任务按标识分配，"
                "空标识会导致状态误报）")
        if role_key in seen_role_keys:
            raise ConflictError(f"岗位标识重复：{role_key}，请修改后重试")
        seen_role_keys.add(role_key)
        if name in seen_names:
            raise ConflictError(f"岗位名称重复：{name}，请改名后重试")
        seen_names.add(name)
        sort = r.get("sort", i)
        if isinstance(sort, bool) or not isinstance(sort, int):
            raise ValidationError(f"第 {i + 1} 张岗位卡 sort 必须是整数")
        prompt = r.get("prompt", r.get("system_prompt", r.get("instructions", "")))
        deliverable = r.get("deliverable", "")
        acceptance = r.get("acceptance", "")
        # 正式岗位必须有交付物与验收标准，缺一不许保存（明确指出缺什么）
        missing = []
        if not str(deliverable or "").strip():
            missing.append("输出交付物")
        if not str(acceptance or "").strip():
            missing.append("验收标准")
        if missing:
            raise ValidationError(
                f"岗位「{name}」缺少{'、'.join(missing)}，"
                "不能保存为正式岗位；请补齐后再保存")
        cleaned.append({
            "id": role_id, "name": name,
            "role": _require_str(r.get("role", r.get("key", "")), "岗位标识", 100),
            "responsibility": _require_str(
                r.get("responsibility", r.get("duty", "")), "岗位职责"),
            "inputs": _require_str(r.get("inputs", ""), "岗位输入"),
            "outputs": _require_str(r.get("outputs", ""), "岗位输出"),
            "acceptance": _require_str(acceptance, "岗位验收"),
            "prompt": _require_str(prompt, "岗位系统提示词", 10000),
            "deliverable": _require_str(deliverable, "交付物与验收"),
            "avatar": json.dumps(normalize_avatar(r.get("avatar")),
                                 ensure_ascii=False),
            "scope_out": _require_str(r.get("scope_out", ""), "不负责什么"),
            "tools": _require_str(r.get("tools", ""), "可用工具/技能"),
            "reports_to": _require_str(r.get("reports_to", ""), "汇报对象", 100),
            "boundary": json.dumps(normalize_boundary(r.get("boundary")),
                                   ensure_ascii=False),
            "capability": json.dumps(_merge_role_meta(r),
                                     ensure_ascii=False)[:30000],
            "sort": sort,
        })
    return cleaned


def save_roles(store, line_id, roles):
    """整体保存岗位卡（含 prompt/deliverable/role 真实落库）。
    重复 id 返回 409 冲突，不再 500。"""
    store.require_line(line_id)
    cleaned = validate_roles(roles)
    with _LOCK, store.connect_line(line_id) as conn:
        try:
            conn.execute("DELETE FROM roles")
            conn.executemany(
                "INSERT INTO roles(id,name,responsibility,inputs,outputs,"
                "acceptance,sort,role,prompt,deliverable,avatar,scope_out,"
                "tools,reports_to,boundary,capability) "
                "VALUES(:id,:name,:responsibility,:inputs,:outputs,"
                ":acceptance,:sort,:role,:prompt,:deliverable,:avatar,"
                ":scope_out,:tools,:reports_to,:boundary,:capability)",
                cleaned)
            conn.commit()
        except sqlite3.IntegrityError as e:
            conn.rollback()
            raise ConflictError(f"岗位卡保存冲突：{e}") from None
    return list_roles(store, line_id)


def add_role(store, line_id, role):
    roles = list_roles(store, line_id)
    role = dict(role)
    if not str(role.get("role") or "").strip():
        role["role"] = "custom_" + uuid.uuid4().hex[:8]
    roles.append(role)
    return save_roles(store, line_id, roles)[-1]


def update_role(store, line_id, role_id, fields):
    roles = list_roles(store, line_id)
    for r in roles:
        if r["id"] == role_id:
            r.update({k: v for k, v in fields.items() if k != "id"})
            save_roles(store, line_id, roles)
            return [x for x in list_roles(store, line_id) if x["id"] == role_id][0]
    raise KeyError(f"岗位卡不存在：{role_id}")


def delete_role(store, line_id, role_id):
    roles = [r for r in list_roles(store, line_id) if r["id"] != role_id]
    save_roles(store, line_id, roles)
    return roles


# 通用岗位名 → 标识：向导/能力包用「制作」等通用名时，
# 能对应到自定义命名的 production 岗；真不存在仍报错
ROLE_ALIASES = {"总控": "controller", "研究": "research",
                "制作": "production", "审查": "review"}


def find_role(store, line_id, assignee_role):
    """按岗位标识/名称/id 匹配岗位卡（通用名可别名到标识）。"""
    if not assignee_role:
        return None
    roles = list_roles(store, line_id)
    for r in roles:
        if assignee_role in (r.get("role"), r.get("name"), r.get("id")):
            return r
    alias = ROLE_ALIASES.get(str(assignee_role).strip())
    if alias:
        for r in roles:
            if r.get("role") == alias:
                return r
    return None


# ---------- 任务单 ----------

def _task_dict(row):
    d = dict(row)
    for key in ("input", "artifacts", "review_history", "quality",
                "model_dispatch"):
        raw = d.get(key)
        if raw and isinstance(raw, str):
            try:
                d[key] = json.loads(raw)
            except (ValueError, TypeError):
                pass
    if not isinstance(d.get("review_history"), list):
        d["review_history"] = []
    if not isinstance(d.get("artifacts"), list):
        d["artifacts"] = []
    # 质量评分：旧任务/未回执任务为 None（未评估），与低分区分
    if not isinstance(d.get("quality"), dict) or not d["quality"]:
        d["quality"] = None
    if not isinstance(d.get("model_dispatch"), dict) \
            or not d["model_dispatch"]:
        d["model_dispatch"] = None
    d["manual"] = bool(d.get("receipt_manual"))
    return d


def record_model_dispatch(store, line_id, task_id, info):
    """记录本次任务实际使用的模型与调配理由（任务详情展示）。"""
    get_task(store, line_id, task_id)
    with _LOCK, store.connect_line(line_id) as conn:
        conn.execute(
            "UPDATE tasks SET model_dispatch=?, updated_at=? WHERE id=?",
            (json.dumps(info or {}, ensure_ascii=False), _now(), task_id))
        conn.commit()
    return get_task(store, line_id, task_id)


def create_task(store, line_id, title, goal="", assignee_role="",
                input=None, acceptance="", priority="normal",
                deliverable=""):
    row = store.require_line(line_id)
    title = _require_str(title, "任务单标题", 200, allow_empty=False).strip()
    goal = _require_str(goal, "任务目标")
    assignee_role = _require_str(assignee_role, "负责岗位", 100)
    acceptance = _require_str(acceptance, "任务验收标准")
    deliverable = _require_str(deliverable, "交付物要求")
    priority = _require_str(priority or "normal", "优先级", 20).strip() or "normal"
    if priority not in TASK_PRIORITIES:
        raise ValidationError(
            f"优先级只能是 {'/'.join(TASK_PRIORITIES)}（高/中/低），收到：{priority}")
    if assignee_role.strip():
        # 派活岗位必须真实存在（标识/名称/id 任一匹配），
        # 否则任务会变成无主任务、状态误报——直接报错不派活
        found = find_role(store, line_id, assignee_role.strip())
        if found is None:
            names = "、".join(r["name"] for r in list_roles(store, line_id))
            raise ValidationError(
                f"本线没有岗位「{assignee_role.strip()}」，不能派活；"
                f"现有岗位：{names or '（无）'}。请先在岗位卡中制定该岗位")
        # 通用名别名命中时规范化为岗位标识，办公室状态能正确归属
        if assignee_role.strip() not in (found.get("role"),
                                         found.get("name"),
                                         found.get("id")):
            assignee_role = found.get("role") or found.get("name")
        else:
            assignee_role = assignee_role.strip()
    if not acceptance:
        # 任务未写验收时继承线验收标准，真实生效而非空转
        acceptance = row.get("acceptance", "") or ""
    task_id = "task-" + uuid.uuid4().hex[:10]
    now = _now()
    with store.connect_line(line_id) as conn:
        conn.execute(
            "INSERT INTO tasks(id,title,goal,assignee_role,input,acceptance,"
            "status,summary,review_comment,error,artifacts,created_at,updated_at,"
            "priority,deliverable)"
            " VALUES(?,?,?,?,?,?, 'pending','','','', '[]',?,?,?,?)",
            (task_id, title, goal, assignee_role,
             json.dumps(input, ensure_ascii=False) if input is not None else "",
             acceptance, now, now, priority, deliverable))
        conn.commit()
    return get_task(store, line_id, task_id)


def list_tasks(store, line_id):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY CASE priority WHEN 'high' THEN 0 "
            "WHEN 'low' THEN 2 ELSE 1 END, created_at,id").fetchall()
    return [_task_dict(r) for r in rows]


def get_task(store, line_id, task_id):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id=?",
                           (task_id,)).fetchone()
    if row is None:
        raise KeyError(f"任务不存在：{task_id}")
    return _task_dict(row)


def transition_task(store, line_id, task_id, from_statuses, to_status,
                    **fields):
    """原子状态迁移：UPDATE ... WHERE status IN (旧值)，rowcount 校验。
    抢不到（并发/状态不符）抛 ConflictError，绝不重复执行。"""
    if to_status not in TASK_STATUSES:
        raise ValidationError(f"非法任务状态：{to_status}")
    get_task(store, line_id, task_id)
    allowed = {"summary", "review_comment", "error", "receipt_type"}
    sets = ["status=?", "updated_at=?"]
    params = [to_status, _now()]
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            params.append(str(v or ""))
        elif k == "artifacts":
            sets.append("artifacts=?")
            params.append(json.dumps(v, ensure_ascii=False))
        elif k == "receipt_manual":
            sets.append("receipt_manual=?")
            params.append(1 if v else 0)
        elif k == "review_history":
            sets.append("review_history=?")
            params.append(json.dumps(v, ensure_ascii=False))
        elif k == "quality":
            sets.append("quality=?")
            params.append(json.dumps(v, ensure_ascii=False)
                          if isinstance(v, dict) else "")
    if to_status == "running":
        sets.append("heartbeat_at=?")
        params.append(_now())
    placeholders = ",".join("?" for _ in from_statuses)
    params.extend([task_id, *from_statuses])
    with _LOCK, store.connect_line(line_id) as conn:
        cur = conn.execute(
            f"UPDATE tasks SET {','.join(sets)} WHERE id=? "
            f"AND status IN ({placeholders})", params)
        conn.commit()
        if cur.rowcount != 1:
            current = get_task(store, line_id, task_id)
            raise ConflictError(
                f"任务当前状态为 {current['status']}，不能转为 {to_status}"
                f"（需 {'/'.join(from_statuses)}；并发重复操作已被拦截）")
    return get_task(store, line_id, task_id)


def set_task_status(store, line_id, task_id, status, **fields):
    """内部/测试用无条件迁移（产品路径请用 transition_task）。"""
    if status not in TASK_STATUSES:
        raise ValidationError(f"非法任务状态：{status}")
    task = get_task(store, line_id, task_id)
    return transition_task(store, line_id, task_id, (task["status"],),
                           status, **fields)


def touch_heartbeat(store, line_id, task_id):
    """执行心跳：长任务运行期间定期刷新，启动恢复据此回收僵死任务。"""
    try:
        with store.connect_line(line_id) as conn:
            conn.execute(
                "UPDATE tasks SET heartbeat_at=? WHERE id=? "
                "AND status='running'", (_now(), task_id))
            conn.commit()
    except Exception:  # noqa: BLE001 心跳失败不打断执行
        pass


def claim_for_run(store, line_id, task_id):
    """执行抢占：pending/rejected → running，原子且只成功一次。"""
    return transition_task(store, line_id, task_id,
                           ("pending", "rejected"), "running", error="")


def manual_start(store, line_id, task_id):
    """人工执行开始：pending/rejected → running，标记人工执行。"""
    return transition_task(store, line_id, task_id,
                           ("pending", "rejected"), "running",
                           error="", receipt_type="manual",
                           receipt_manual=True)


def cancel_task(store, line_id, task_id):
    """取消任务：待处理/已打回/待审查可取消；执行中与已完成不能取消
    （执行中取消会与真实执行竞态，如实拒绝而非假装停掉）。"""
    return transition_task(store, line_id, task_id,
                           ("pending", "rejected", "review"), "cancelled")


def reassign_task(store, line_id, task_id, assignee_role):
    """转派：把待处理/已打回任务改派给本线另一个岗位（总控手动派发用）。
    目标岗位必须真实存在于本线岗位卡，状态保持不变、仍在队列排队。"""
    assignee_role = _require_str(assignee_role, "负责岗位", 100,
                                 allow_empty=False).strip()
    role = find_role(store, line_id, assignee_role)
    if role is None:
        raise ValidationError(
            f"本线没有岗位「{assignee_role}」，请先在岗位卡中制定该岗位再转派")
    task = get_task(store, line_id, task_id)
    if task["status"] not in ("pending", "rejected"):
        raise ConflictError(
            f"任务当前状态为 {task['status']}，只有待处理/已打回任务可转派")
    value = role.get("role") or role.get("name") or assignee_role
    with _LOCK, store.connect_line(line_id) as conn:
        cur = conn.execute(
            "UPDATE tasks SET assignee_role=?, updated_at=? WHERE id=? "
            "AND status IN ('pending','rejected')",
            (value, _now(), task_id))
        conn.commit()
        if cur.rowcount != 1:
            raise ConflictError("任务状态已变化，转派未生效，请刷新后重试")
    return get_task(store, line_id, task_id)


# ---------- 回执产物校验 ----------

_SENSITIVE_NAMES = {"config.json", "line.db", "line.db-wal", "line.db-shm",
                    "global.db"}


def validate_artifact_paths(store, line_id, artifacts, task_id=None):
    """产物路径只允许本线 artifacts/<任务id>/ 任务目录内真实文件。

    - 给了 task_id 时必须落在该任务自己的产物目录（防登记别线/
      别任务/materials/config 等文件冒充交付物）；
    - 未给 task_id 时至少必须在 artifacts/ 内；
    - 路径任一组件是符号链接直接拒绝（防软链换走目录后越界）。
    返回绝对路径列表。
    """
    if artifacts is None:
        return []
    if not isinstance(artifacts, list):
        raise ValidationError("artifacts 必须是路径列表")
    if task_id is not None and not security_mod.is_safe_path_segment(task_id):
        raise ValidationError(f"非法任务 id：{task_id}")
    line_dir = store.line_dir(line_id)
    artifacts_root = line_dir / "artifacts"
    allowed_root = artifacts_root / task_id if task_id else artifacts_root
    cleaned = []
    for entry in artifacts:
        raw = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError("产物路径必须是非空文本")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = line_dir / candidate
        # 先按未解析路径查软链组件，再解析查归属（双保险）
        try:
            rel = candidate.absolute().relative_to(line_dir.absolute())
            lexical = line_dir / rel
        except ValueError:
            lexical = candidate
        if security_mod.reject_symlink_components(line_dir, lexical):
            raise ValidationError(
                f"产物路径含符号链接，已拒绝（防软链越界）：{raw}")
        resolved = candidate.resolve()
        allowed_resolved = allowed_root.resolve()
        if allowed_resolved not in resolved.parents:
            where = (f"本任务产物目录 artifacts/{task_id}/"
                     if task_id else "本线 artifacts/ 目录")
            raise ValidationError(
                f"产物路径越界（只允许{where}内文件）：{raw}")
        if resolved.name in _SENSITIVE_NAMES:
            raise ValidationError(
                f"不允许把敏感文件登记为产物：{raw}")
        if not resolved.is_file():
            raise ValidationError(f"产物文件不存在：{raw}")
        cleaned.append(str(resolved))
    return cleaned


def quality_tier_for_line(store, line_id):
    """本线质量档位：读线宪章 quality_tier（或 quality_gate.tier），
    无宪章/未设置时缺省 premium（高级，阈值 75）。"""
    try:
        row = store.require_line(line_id)
        charter = store.charter_of(row) \
            if hasattr(store, "charter_of") else None
    except Exception:
        charter = None
    if isinstance(charter, dict):
        gate = charter.get("quality_gate")
        tier = charter.get("quality_tier") or \
            (gate.get("tier") if isinstance(gate, dict) else None)
        return quality_mod.normalize_tier(tier)
    return quality_mod.DEFAULT_TIER


def _evaluate_receipt_quality(store, line_id, task_id, summary, paths):
    """回执时规则评分真实产物（失败也落低分记录，门禁不裸奔）。"""
    task = get_task(store, line_id, task_id)
    tier = quality_tier_for_line(store, line_id)
    try:
        return quality_mod.evaluate_task_output(
            {**task, "summary": summary}, paths, tier)
    except Exception as e:  # 评估异常不能让回执丢失，但也不能假装达标
        info = quality_mod.tier_info(tier)
        return {"score": 0, "threshold": info["threshold"],
                "passed": False, "grade": "差",
                "issues": [f"质量评估异常：{e}，请检查产物后重新提交回执"],
                "checks": [], "type": "other", "type_label": "其他",
                "tier": tier, "tier_label": info["label"],
                "artifact_digest": quality_mod.artifact_digest_for(paths),
                "source": quality_mod.QUALITY_SOURCE}


def _record_quality_learning(store, line_id, task):
    """质量未达标 → 自学习样本（接口联动，失败不影响回执本身）。"""
    quality = task.get("quality") or {}
    if quality.get("passed", True):
        return
    try:
        from . import learning as learning_mod
        learning_mod.record_quality_issues(
            store, line_id, quality, role=task.get("assignee_role", ""),
            task_id=task["id"], title=task.get("title", ""))
    except Exception:
        pass


def submit_receipt(store, line_id, task_id, summary, artifacts=None,
                   manual=False, receipt_type=None):
    """回执：仅 running → review。
    - 人工回执必须显式 manual=True，标记 receipt_type=manual。
    - 内部智能体/本地引擎回执传 receipt_type='agent'/'local_invoice'。
    未声明来源的回执一律拒绝，防伪造完成。
    回执同时按本线质量档位规则评分产物并落库（tasks.quality）。"""
    if receipt_type is None:
        if manual is not True:
            raise ValidationError(
                "人工回执必须显式传 manual=true（并先经 manual-start "
                "进入 running）；智能体回执由执行引擎内部提交")
        receipt_type = "manual"
    summary = _require_str(summary, "回执摘要", 10000)
    paths = validate_artifact_paths(store, line_id, artifacts or [],
                                    task_id=task_id)
    quality = _evaluate_receipt_quality(store, line_id, task_id,
                                        summary, paths)
    task = transition_task(
        store, line_id, task_id, ("running",), "review",
        summary=summary,
        artifacts=paths, error="",
        receipt_type=receipt_type,
        receipt_manual=(receipt_type == "manual"),
        quality=quality)
    _record_quality_learning(store, line_id, task)
    return task


def resubmit_receipt(store, line_id, task_id, summary, artifacts=None,
                     manual=False):
    """打回后重新提交回执：rejected → review（必须 manual=true 显式标记），
    保留 review_comment 与 review_history 供查打回理由；
    质量评分按新产物重新评估并覆盖落库。"""
    if manual is not True:
        raise ValidationError("打回后重新提交回执必须显式传 manual=true")
    summary = _require_str(summary, "回执摘要", 10000)
    paths = validate_artifact_paths(store, line_id, artifacts or [],
                                    task_id=task_id)
    quality = _evaluate_receipt_quality(store, line_id, task_id,
                                        summary, paths)
    task = transition_task(
        store, line_id, task_id, ("rejected",), "review",
        summary=summary,
        artifacts=paths, error="",
        receipt_type="manual", receipt_manual=True,
        quality=quality)
    _record_quality_learning(store, line_id, task)
    return task


def _review_recheck_quality(store, line_id, task):
    """审查通过前复评 + 产物哈希绑定（防回执后替换产物）。

    - 已有 quality 记录时，按当前本线档位对磁盘上的真实产物复评；
    - 回执评分绑定的 artifact_digest 与当前产物哈希不一致（被替换/
      被删/被改），拒绝放行，必须重新提交回执重新评分；
    - 复评未达阈值拒绝放行并说明问题；
    - 旧任务无 quality 记录时兼容放行（返回 None 不刷新评分）。
    返回复评后的 quality dict（放行时落库刷新），或 None。"""
    quality = task.get("quality")
    if not isinstance(quality, dict) or not quality:
        return None
    paths = []
    for entry in task.get("artifacts") or []:
        raw = entry.get("path") if isinstance(entry, dict) else entry
        if raw:
            paths.append(str(raw))
    tier = quality_tier_for_line(store, line_id)
    fresh = _evaluate_receipt_quality(
        store, line_id, task["id"], task.get("summary", ""), paths)
    stored_digest = quality.get("artifact_digest")
    if stored_digest and fresh.get("artifact_digest") != stored_digest:
        raise ValidationError(
            "质量门禁：产物已变更，不能按回执时的评分审查通过"
            "（产物哈希与回执评分绑定不一致，疑似回执后替换/修改产物）。"
            f"回执评分 {quality.get('score')} 分，当前产物复评 "
            f"{fresh.get('score')} 分。请重新提交回执重新评分，"
            "或打回并写明理由。")
    threshold = fresh.get("threshold")
    if not isinstance(threshold, (int, float)):
        threshold = quality_mod.tier_info(tier)["threshold"]
    score = fresh.get("score")
    if not isinstance(score, (int, float)) or score < threshold:
        issues = fresh.get("issues") or []
        detail = "；".join(str(x) for x in issues[:5])
        raise ValidationError(
            f"质量门禁未达标，不能审查通过：本线档位"
            f"「{fresh.get('tier_label') or tier}」"
            f"要求 ≥{threshold:g} 分，审查复评 {score} 分"
            f"（{fresh.get('type_label') or fresh.get('type') or '交付物'}）。"
            f"问题：{detail or '见任务质量评分明细'}。"
            "请按问题清单整改后重新提交回执，或打回并写明理由。")
    return fresh


def review_task(store, line_id, task_id, approved, comment=""):
    """审查：review → done/rejected。打回必须写理由，历史可查。
    质量门禁：通过时复评真实产物并核对回执评分绑定的产物哈希，
    未达档位阈值或产物已被替换时拒绝放行并说明问题（先整改重交）；
    打回不受门禁影响且保留评分；旧任务无 quality 记录时兼容放行。"""
    if not isinstance(approved, bool):
        raise ValidationError("approved 必须是 true/false")
    comment = _require_str(comment, "审查意见", 5000)
    if not approved and not comment.strip():
        raise ValidationError("打回必须填写理由（review comment）")
    task = get_task(store, line_id, task_id)
    fresh_quality = None
    if approved and task["status"] == "review":
        fresh_quality = _review_recheck_quality(store, line_id, task)
    history = list(task.get("review_history") or [])
    entry = {"approved": approved, "comment": comment,
             "ts": _now(),
             "receipt_type": task.get("receipt_type", ""),
             "manual": bool(task.get("receipt_manual"))}
    if fresh_quality is not None:
        entry["quality_score"] = fresh_quality.get("score")
        entry["artifact_digest"] = fresh_quality.get("artifact_digest")
    history.append(entry)
    fields = {}
    if fresh_quality is not None:
        fields["quality"] = fresh_quality
    return transition_task(
        store, line_id, task_id, ("review",),
        "done" if approved else "rejected",
        review_comment=comment, review_history=history, **fields)


# ---------- 中间产物 ----------

def task_artifacts_dir(store, line_id, task_id):
    if not security_mod.is_safe_path_segment(task_id):
        raise ValidationError(f"非法任务 id：{task_id}")
    line_dir = store.line_dir(line_id)
    d = line_dir / "artifacts" / task_id
    if security_mod.reject_symlink_components(line_dir, d):
        raise ValidationError(
            "产物目录含符号链接，已拒绝（防软链把产物写到线目录外）")
    d.mkdir(parents=True, exist_ok=True)
    if security_mod.reject_symlink_components(line_dir, d):
        raise ValidationError(
            "产物目录含符号链接，已拒绝（防软链把产物写到线目录外）")
    try:
        os.chmod(str(d), 0o700)
    except OSError:
        pass
    return d


def write_artifact(store, line_id, task_id, filename, content):
    get_task(store, line_id, task_id)
    safe = os.path.basename(str(filename)) or "artifact.txt"
    path = task_artifacts_dir(store, line_id, task_id) / safe
    if path.is_symlink():
        raise ValidationError("产物文件是符号链接，已拒绝写入（防软链越界）")
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(str(content), encoding="utf-8")
    return str(path)


def list_artifacts(store, line_id, task_id):
    """产物清单：只统计本线目录内文件，越界登记不探测元数据。"""
    task = get_task(store, line_id, task_id)
    line_dir = store.line_dir(line_id).resolve()
    items = {}
    candidates = []
    base = store.line_dir(line_id) / "artifacts" / task_id
    if base.is_dir() and not base.is_symlink():
        candidates += [p for p in base.rglob("*")
                       if p.is_file() and not p.is_symlink()]
    recorded = task.get("artifacts") or []
    if isinstance(recorded, list):
        for entry in recorded:
            p = entry.get("path") if isinstance(entry, dict) else entry
            if p:
                candidates.append(Path(str(p)))
    for p in candidates:
        if p.is_symlink():
            continue  # 软链登记不回显、不探测
        resolved = p.resolve() if p.is_absolute() else (line_dir / p).resolve()
        if base.resolve() not in resolved.parents:
            continue  # 只统计本任务产物目录，历史越界登记不回显、不探测
        key = str(resolved)
        if key in items:
            continue
        exists = resolved.is_file()
        modified = (datetime.fromtimestamp(resolved.stat().st_mtime)
                    .isoformat(timespec="seconds") if exists else None)
        items[key] = {
            "name": resolved.name, "path": key,
            "size": resolved.stat().st_size if exists else None,
            "modified_at": modified, "created_at": modified,
            "exists": exists,
        }
    return sorted(items.values(), key=lambda x: x["path"])
