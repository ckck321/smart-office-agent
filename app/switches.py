"""开关式体验：示例线开关 + 跨线交互开关。

用户原话：「线管理应该有示例，示例最右侧有打开旋钮，打开示例可以出来
示例的效果，新建线也是，需要跨线交互时，直接在跨线交互里把需要交互的
打开就行」。

语义：
- 示例开关打开 → 真实生成示例线（岗位/示例任务落库、线运行中），3D 办公室
  与线列表立刻能看到效果；任务如实标注「示例」，其中一条为人工执行中
  （manual），绝不假装智能体在执行。重复打开不重复建线（example_key 唯一）。
- 示例开关关闭 → 停用并移除示例线；若用户已在示例线里加了真实任务/
  成本/产物，先返回 needs_confirm，不误删，确认（force）后才移除。
- 跨线开关打开 → 用户人工授权该方向任务转交+共享素材，之后转交/共享
  直接生效（不再走审批单），开关动作本身记审计日志；关闭即隔离，
  转交/共享恢复走审批中心。发布/付款/外发/删除不受影响，仍走审批。
- 开关状态全部落库持久化；跨线默认全关（隔离）。
"""
from __future__ import annotations

import json

from . import charter as charter_mod
from . import guardrails, tasks as tasks_mod
from .errors import ValidationError

EXAMPLES = {
    "invoice_ocr": {
        "template": "invoice_ocr",
        "name": "示例 · 发票台账线",
        "title": "文档 / OCR 发票台账",
        "description": "导入票据 records 后本地校验，产出台账与异常清单。",
        "goal": "把票据整理成校验过的台账，异常单独列清单",
        "acceptance": "台账金额勾稽一致，异常（重复票号/税率缺失/金额不符）全部列出",
        "deliverables": ["发票台账（CSV/XLSX）", "异常清单"],
        "tasks": [
            ("示例：汇总今日进度与派单", "controller",
             "总控拆解目标、派单并汇总回执（示例任务，未接模型时为人工状态）",
             "子任务齐全且回执可追溯", False),
            ("示例：核对增值税税率口径", "research",
             "核查税率适用口径并附来源（示例任务）",
             "关键结论有可核查来源", False),
            ("示例：整理本月票据台账", "production",
             "导入票据 records，生成台账与异常清单（示例任务）",
             "台账勾稽一致、异常标黄列出", True),
            ("示例：审查上批异常清单", "review",
             "独立核对异常清单与台账（示例任务）",
             "审查意见具体、可执行", False),
        ],
    },
    "ecommerce_content": {
        "template": "ecommerce_content",
        "name": "示例 · 电商内容线",
        "title": "电商内容包",
        "description": "商品信息进，标题/卖点/详情文案包出，发布走审批。",
        "goal": "根据商品表批量产出可上架的标题与卖点文案",
        "acceptance": "文案无夸大宣传、无侵权词，发布前经审查",
        "deliverables": ["文案包（标题/卖点/详情）", "发布前检查清单"],
        "tasks": [
            ("示例：拆解本批商品并派单", "controller",
             "按类目拆批、派单并汇总（示例任务）",
             "批次齐全且回执可追溯", False),
            ("示例：调研同类商品卖点", "research",
             "收集同类商品卖点与禁用词（示例任务）",
             "卖点有来源、禁用词清单齐全", False),
            ("示例：生成标题与卖点文案", "production",
             "根据商品表生成一批标题与卖点文案（示例任务）",
             "文案包落盘且满足验收标准", True),
            ("示例：审查文案合规", "review",
             "核对夸大宣传与侵权风险（示例任务）",
             "审查结论通过或打回理由具体", False),
        ],
    },
    "research_report": {
        "template": "research_report",
        "name": "示例 · 研究报告线",
        "title": "研究报告",
        "description": "先定提纲与来源，再写带引用的报告，结论可追溯。",
        "goal": "围绕主题产出带引用的研究报告",
        "acceptance": "关键结论附可核查来源，事实/推断/未知分开标注",
        "deliverables": ["研究报告（带引用）", "来源清单"],
        "tasks": [
            ("示例：定提纲并派单", "controller",
             "拆解研究问题、派单并汇总（示例任务）",
             "提纲齐全且回执可追溯", False),
            ("示例：列待查来源清单", "research",
             "围绕主题列提纲与待查来源清单（示例任务）",
             "来源清单可核查", True),
            ("示例：撰写报告初稿", "production",
             "按提纲写带引用的报告初稿（示例任务）",
             "初稿落盘且引用齐全", False),
            ("示例：核查引用与结论", "review",
             "逐条核对引用支撑结论（示例任务）",
             "审查意见具体、可执行", False),
        ],
    },
}


def _example_line(store, key):
    with store.connect_global() as conn:
        row = conn.execute(
            "SELECT * FROM lines WHERE example_key=? ORDER BY created_at,id",
            (key,)).fetchone()
    return dict(row) if row else None


def list_examples(store):
    out = []
    for key, spec in EXAMPLES.items():
        row = _example_line(store, key)
        out.append({
            "key": key, "title": spec["title"],
            "description": spec["description"],
            "deliverables": spec["deliverables"],
            "roles": [r["name"] for r in
                      tasks_mod.default_roles(spec["template"])],
            "enabled": row is not None,
            "line_id": row["id"] if row else None,
            "line_name": row["name"] if row else None,
            "line_status": row["status"] if row else None,
        })
    return out


def enable_example(store, key):
    if key not in EXAMPLES:
        raise ValidationError(f"未知示例：{key}")
    existing = _example_line(store, key)
    if existing is not None:
        line = store.get_line(existing["id"])
        if line["status"] != "running":
            line = store.start_line(existing["id"])
        return {"key": key, "enabled": True, "created": False, "line": line}
    spec = EXAMPLES[key]
    tpl = charter_mod.TEMPLATE_CHARTERS.get(key, {}).get("charter", {})
    c = charter_mod.parse_charter({**tpl, "name": spec["name"],
                                   "goal": spec["goal"],
                                   "acceptance": spec["acceptance"]})
    line = store.create_line(
        name=spec["name"], goal=spec["goal"], template=spec["template"],
        acceptance=spec["acceptance"],
        charter=charter_mod.build_charter(c))
    line_id = line["id"]
    with store.connect_global() as conn:
        conn.execute(
            "UPDATE lines SET is_example=1, example_key=? WHERE id=?",
            (key, line_id))
        conn.commit()
    try:
        store.start_line(line_id)
        for title, role, goal, acceptance, manual in spec["tasks"]:
            task = tasks_mod.create_task(
                store, line_id, title=title, goal=goal, assignee_role=role,
                input={"example": True, "example_key": key,
                       "note": "示例任务：展示岗位与任务流转效果，"
                               "未接模型时不代表智能体正在执行"},
                acceptance=acceptance)
            if manual:
                tasks_mod.manual_start(store, line_id, task["id"])
    except Exception:
        # 建示例事务性：失败回滚整条示例线，不留半成品
        try:
            store.delete_line(line_id)
        except Exception:  # noqa: BLE001
            pass
        raise
    guardrails.log_event(store, line_id, "example_enabled",
                         input_summary=f"打开示例开关：{spec['title']}",
                         detail="示例线已生成（岗位+示例任务落库，"
                                "人工状态如实标注）")
    return {"key": key, "enabled": True, "created": True,
            "line": store.get_line(line_id)}


def _user_content(store, line_id):
    """示例线里用户后来加/改的真实内容（删除前须确认）。

    检测面：非示例任务、示例任务被改状态/回执、成本、产物、
    materials 资料、模型 Key/配置、岗位卡修改、线名/目标/预算/
    权限/验收被改。任一命中关闭开关都走 needs_confirm。
    """
    reasons = []
    row = store.require_line(line_id)
    spec = EXAMPLES.get(row.get("example_key") or "", {})
    for t in tasks_mod.list_tasks(store, line_id):
        inp = t.get("input") if isinstance(t.get("input"), dict) else {}
        if not inp.get("example"):
            reasons.append(f"有用户任务「{t['title']}」")
            break
        # 示例任务被推进/回执/审查过也算用户内容
        if t["status"] in ("review", "done", "rejected", "cancelled") or \
                t.get("summary") or t.get("artifacts"):
            reasons.append(f"示例任务「{t['title']}」已被处理/回执")
            break
    if store.spent_today(line_id) > 0 or store.unknown_costs_today(line_id):
        reasons.append("已有成本记录")
    line_dir = store.line_dir(line_id)
    artifacts = line_dir / "artifacts"
    if artifacts.is_dir() and any(p.is_file() for p in artifacts.rglob("*")):
        reasons.append("产物目录已有文件")
    materials = line_dir / "materials"
    if materials.is_dir() and any(p.is_file() for p in materials.rglob("*")):
        reasons.append("资料目录已有用户上传的资料")
    internal = store.get_line_config_internal(line_id)
    model = internal["model"]
    if model.get("api_key_set"):
        reasons.append("已填写模型 API Key")
    if model.get("base_url") or model.get("model"):
        reasons.append("已配置模型服务")
    if spec:
        if row["name"] != spec["name"]:
            reasons.append("线名称已被修改")
        if (row.get("goal") or "") != spec["goal"]:
            reasons.append("线目标已被修改")
        if (row.get("acceptance") or "") != spec["acceptance"]:
            reasons.append("验收标准已被修改")
        if float(row["budget_daily_cny"]) != 20.0:
            reasons.append("每日预算已被修改")
        # 岗位卡与模板默认对比（名称/标识/职责/提示词/交付物/能力包）
        defaults = tasks_mod.default_roles(spec["template"])
        current = tasks_mod.list_roles(store, line_id)
        def _role_sig(r):
            return (r.get("role"), r.get("name"), r.get("responsibility"),
                    r.get("prompt"), r.get("deliverable"),
                    r.get("acceptance"), r.get("scope_out"),
                    r.get("tools"), r.get("reports_to"))
        if len(current) != len(defaults) or \
                [_role_sig(r) for r in current] != \
                [_role_sig(r) for r in defaults]:
            reasons.append("岗位卡已被修改")
        elif any((r.get("capability_pack") or {}).get("open_source_packs")
                 or (r.get("capability_pack") or {}).get("mcp_servers")
                 for r in current):
            reasons.append("岗位已赋予能力包/MCP")
    return reasons


def disable_example(store, key, force=False):
    if key not in EXAMPLES:
        raise ValidationError(f"未知示例：{key}")
    row = _example_line(store, key)
    if row is None:
        return {"key": key, "enabled": False, "removed": False}
    line_id = row["id"]
    reasons = _user_content(store, line_id)
    if reasons and not force:
        return {"key": key, "enabled": True, "removed": False,
                "needs_confirm": True, "reasons": reasons,
                "line_id": line_id,
                "note": "示例线里已有你加的内容（" + "、".join(reasons) +
                        "），关闭开关会一并移除，请确认后再关闭"}
    guardrails.log_event(store, line_id, "example_disabled",
                         input_summary=f"关闭示例开关：{EXAMPLES[key]['title']}",
                         detail="示例线停用并移除" +
                                ("（用户已确认含自加内容）" if reasons else ""))
    store.stop_line(line_id, reason="example_disabled")
    store.delete_line(line_id)
    return {"key": key, "enabled": False, "removed": True,
            "line_id": line_id}


# ---------- 跨线交互开关 ----------

def cross_link_enabled(store, from_line, to_line):
    if not from_line or not to_line or from_line == to_line:
        return False
    with store.connect_global() as conn:
        row = conn.execute(
            "SELECT enabled FROM cross_links WHERE from_line=? AND to_line=?",
            (from_line, to_line)).fetchone()
    return bool(row and row["enabled"])


def list_cross_links(store):
    lines = store.list_lines()
    names = {l["id"]: l["name"] for l in lines}
    with store.connect_global() as conn:
        rows = conn.execute(
            "SELECT * FROM cross_links ORDER BY from_line,to_line").fetchall()
    links = []
    seen = set()
    for r in rows:
        if r["from_line"] not in names or r["to_line"] not in names:
            continue
        seen.add((r["from_line"], r["to_line"]))
        links.append({"from_line": r["from_line"], "to_line": r["to_line"],
                      "from_name": names[r["from_line"]],
                      "to_name": names[r["to_line"]],
                      "enabled": bool(r["enabled"]),
                      "updated_at": r["updated_at"]})
    for a in lines:
        for b in lines:
            if a["id"] == b["id"] or (a["id"], b["id"]) in seen:
                continue
            links.append({"from_line": a["id"], "to_line": b["id"],
                          "from_name": a["name"], "to_name": b["name"],
                          "enabled": False, "updated_at": ""})
    links.sort(key=lambda x: (x["from_name"], x["to_name"]))
    return {"lines": [{"id": l["id"], "name": l["name"],
                        "is_example": l.get("is_example", False),
                        "status": l["status"]} for l in lines],
            "links": links}


def set_cross_link(store, from_line, to_line, enabled):
    if not isinstance(enabled, bool):
        raise ValidationError("enabled 必须是 true/false")
    if not from_line or not to_line:
        raise ValidationError("from_line 与 to_line 必填")
    if from_line == to_line:
        raise ValidationError("不能把线与自己设跨线交互")
    src = store.require_line(from_line)
    dst = store.require_line(to_line)
    from .store import _now
    with store.connect_global() as conn:
        conn.execute(
            "INSERT INTO cross_links(from_line,to_line,enabled,updated_at)"
            " VALUES(?,?,?,?) ON CONFLICT(from_line,to_line) DO UPDATE SET"
            " enabled=excluded.enabled, updated_at=excluded.updated_at",
            (from_line, to_line, 1 if enabled else 0, _now()))
        conn.commit()
    action = "cross_link_enabled" if enabled else "cross_link_disabled"
    detail = ("用户打开跨线开关（人工授权）：该方向任务转交与共享素材"
              "直接生效；发布/付款/外发/删除仍走审批" if enabled else
              "用户关闭跨线开关：恢复隔离，转交/共享需走审批")
    guardrails.log_event(store, from_line, action,
                         input_summary=f"{src['name']} → {dst['name']} "
                                       f"跨线交互{'打开' if enabled else '关闭'}",
                         detail=detail)
    guardrails.log_event(store, to_line, action,
                         input_summary=f"{src['name']} → {dst['name']} "
                                       f"跨线交互{'打开' if enabled else '关闭'}",
                         detail=detail)
    return {"from_line": from_line, "to_line": to_line,
            "from_name": src["name"], "to_name": dst["name"],
            "enabled": enabled}
