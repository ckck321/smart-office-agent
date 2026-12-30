"""线宪章与防跑偏体系：建线质量评分、岗位方案校验、任务偏离检测。

方法论来源（内置技能沉淀）：
- agent_working_system：按交付物定岗、制作者不验收自己、中间结果落盘
  可核对、结论先行、纠错沉淀规则、交付前按原始要求自检；
- goals：目标澄清——最终交付什么、给谁、什么算成功；
- 用户原话（2026-12-29）：「比较重要的是新建线，如果线建不好，就会
  达不到效果，而且容易跑偏」。

评分全部为规则评分（确定性、可解释），如实标注来源，不假装 AI 判断。
宪章落库后每任务执行前注入上下文；偏离检测只警告不拦截（老板有权
派临时活，但软件必须把跑偏风险说在前面）。
"""
from __future__ import annotations

import re

from . import quality as quality_mod
from .errors import ValidationError

SCORE_SOURCE = "规则评分（软件内置检查项，确定性计算，非 AI 判断）"

# 模糊词：目标里出现说明没说清交付物
_VAGUE = ("做好", "搞好", "提升一下", "优化一下", "处理一下", "弄一下",
          "相关工作", "各种", "等等", "之类", "大概", "差不多", "尽量",
          "高质量", "高水平", "专业一点", "高级一点")
# 交付物形态词
_DELIVERABLE_WORDS = ("表", "清单", "报告", "文档", "文件", "文案", "图片",
                      "视频", "Excel", "excel", "CSV", "csv", "PDF", "pdf",
                      "台账", "方案", "脚本", "数据", "记录", "结论",
                      "链接", "包", "稿", "图", "页")
# 可量化验收词
_QUANT_WORDS = ("全部", "每", "至少", "不超过", "不低于", "%", "％",
                "一致", "可追溯", "附来源", "标出", "列出", "核对",
                "勾稽", "无", "零", "100", "通过", "打回")
_STOP_BIGRAMS = {"这个", "那个", "一个", "我们", "你们", "他们", "可以",
                 "需要", "进行", "通过", "以及", "或者", "如果", "然后",
                 "已经", "没有", "什么", "怎么", "任务", "工作", "完成",
                 "处理", "相关", "内容", "要求", "标准", "交付", "目标"}


def _s(v, limit=4000):
    return str(v or "").strip()[:limit]


def _list(v, limit=30):
    if isinstance(v, list):
        return [_s(x, 500) for x in v if _s(x, 500)][:limit]
    if isinstance(v, str):
        return [p.strip(" \t-•·") for p in re.split(r"[\n；;]+", v)
                if p.strip(" \t-•·")][:limit]
    return []


def parse_charter(body):
    """从请求体解析宪章字段（兼容旧字段名）。"""
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    steps = _list(body.get("process_steps") or body.get("steps"))
    if not steps and body.get("process"):
        steps = _list(body.get("process"))
    checks = _list(body.get("acceptance_checks"))
    acceptance = _s(body.get("acceptance"))
    if not checks and acceptance:
        checks = _list(acceptance)
    budget = body.get("budget_daily_cny")
    boundary = body.get("approval_boundary")
    if not isinstance(boundary, dict):
        boundary = {}
    return {
        "name": _s(body.get("name"), 100),
        "goal": _s(body.get("goal")),
        "deliverable": _s(body.get("deliverable") or body.get("goal")),
        "audience": _s(body.get("audience"), 500),
        "success": _s(body.get("success") or body.get("success_criteria")),
        "description": _s(body.get("description")),
        "inputs": _s(body.get("inputs")),
        "channel": _s(body.get("channel"), 500),
        "process_steps": steps,
        "forbidden": _s(body.get("forbidden")),
        "not_do": _list(body.get("not_do")) or _list(body.get("forbidden")),
        "budget_daily_cny": budget,
        "approval_boundary": {
            k: boundary.get(k) is not False
            for k in ("publish", "payment", "send_external", "delete",
                      "cross_line")},
        "acceptance": acceptance,
        "acceptance_checks": checks,
        "template_key": _s(body.get("template_key"), 60),
        # 产出质量档位：standard 标准 / premium 高级（缺省）/ flagship 旗舰
        "quality_tier": quality_mod.normalize_tier(
            body.get("quality_tier") or body.get("qualityTier")),
    }


def _dim(key, name, score, max_score, findings, suggestions):
    return {"key": key, "name": name, "score": max(0, min(max_score, score)),
            "max": max_score, "findings": findings,
            "suggestions": suggestions}


def _sug(dim, issue, suggestion, apply=None):
    return {"dimension": dim, "issue": issue, "suggestion": suggestion,
            "apply": apply}


def score_charter(c, roles=None):
    """五维建线质量评分（每维 20 分，总分 100）。规则评分，如实标注。"""
    dims = []

    # ① 目标清晰度
    score, findings, sugs = 0, [], []
    goal = c["goal"] or c["deliverable"]
    if len(goal) >= 8:
        score += 8
    elif goal:
        score += 3
        findings.append("目标太短，没说清最终交付什么")
        sugs.append(_sug("goal_clarity", "目标太短",
                         "把目标写成「交付 X 给 Y」：例如「交付校验过的"
                         "发票台账 Excel 与异常清单给客户财务」"))
    else:
        findings.append("没有填写目标，线容易变成空壳")
        sugs.append(_sug("goal_clarity", "目标为空",
                         "先写清最终交付什么，这是整条线的锚"))
    vague = [w for w in _VAGUE if w in goal + c["description"]]
    if vague:
        findings.append(f"含模糊词「{'、'.join(vague[:3])}」，岗位无法据此验收")
        sugs.append(_sug("goal_clarity", "目标含模糊词",
                         "把模糊词换成具体交付物与数量/格式"))
    else:
        score += 4
    if c["audience"] and "待确认" not in c["audience"]:
        score += 4
    elif c["audience"]:
        findings.append("交付对象还是「待确认」，确认后才计分")
        sugs.append(_sug("goal_clarity", "交付对象待确认",
                         "把待确认改成真实交付对象（客户/自己/具体平台）"))
    else:
        findings.append("没写交付给谁（客户/自己/平台）")
        sugs.append(_sug("goal_clarity", "未写交付对象",
                         "补上交付对象，口径和格式才有依据",
                         {"field": "audience", "value": "客户（交付前由我确认）"}))
    if len(c["success"]) >= 6:
        score += 4
    else:
        findings.append("没写什么算成功")
        sugs.append(_sug("goal_clarity", "未写成功标准",
                         "写一句可判断的成功标准，如「异常全部列出、"
                         "金额可追溯到原票」"))
    dims.append(_dim("goal_clarity", "目标清晰度", score, 20, findings, sugs))

    # ② 交付物明确性
    score, findings, sugs = 0, [], []
    dv = c["deliverable"]
    if len(dv) >= 6:
        score += 8
    elif dv:
        score += 3
        findings.append("交付物描述太简略")
    else:
        findings.append("没有明确交付物，岗位不知道交什么货")
        sugs.append(_sug("deliverable", "交付物为空",
                         "按交付物定岗：先定最终交什么，再拆岗位"))
    if any(w in dv for w in _DELIVERABLE_WORDS):
        score += 6
    elif dv:
        findings.append("交付物没写形态（表格/报告/文案包等）")
        sugs.append(_sug("deliverable", "交付物形态不明",
                         "补上形态与格式，如 Excel 台账+异常清单、"
                         "标题/卖点文案包"))
    if c["inputs"]:
        score += 6
    else:
        findings.append("没写输入材料，岗位开工时会反复追问")
        sugs.append(_sug("deliverable", "未写输入材料",
                         "写清岗位开工需要什么材料、从哪来",
                         {"field": "inputs",
                          "value": "任务单 + 我上传的资料（materials 目录）"}))
    dims.append(_dim("deliverable", "交付物明确性", score, 20, findings, sugs))

    # ③ 流程完整性
    score, findings, sugs = 0, [], []
    steps = c["process_steps"]
    if len(steps) >= 3:
        score += 10
    elif len(steps) == 2:
        score += 6
        findings.append("流程只有 2 步，中间环节可能漏岗")
    elif len(steps) == 1:
        score += 3
        findings.append("流程只有 1 步，无法一步一岗")
        sugs.append(_sug("process", "流程步骤太少",
                         "把流程拆到每步能独立交一份阶段产物，"
                         "通常 3-5 步"))
    else:
        findings.append("没写流程步骤，岗位只能按模板推断")
        sugs.append(_sug("process", "未写流程步骤",
                         "按顺序写流程：收集→制作→校验→交付，"
                         "每行一步"))
    if steps and all(len(s) >= 4 for s in steps):
        score += 5
    elif steps:
        findings.append("有步骤写得太短，看不出这步交什么")
    if c["channel"]:
        score += 5
    else:
        findings.append("没写平台/渠道，交付口径可能跑偏")
        sugs.append(_sug("process", "未写渠道",
                         "补上渠道（闲鱼/微信/自用等），合规口径随之确定",
                         {"field": "channel", "value": "自用（不对外发布）"}))
    dims.append(_dim("process", "流程完整性", score, 20, findings, sugs))

    # ④ 验收可量化
    score, findings, sugs = 0, [], []
    checks = c["acceptance_checks"]
    if len(checks) >= 3:
        score += 10
    elif len(checks) == 2:
        score += 7
    elif len(checks) == 1:
        score += 4
        findings.append("验收检查项只有 1 条，容易漏检")
        sugs.append(_sug("acceptance", "验收项太少",
                         "拆成可逐条打勾的检查项：完整性、准确性、"
                         "合规各一条"))
    else:
        findings.append("没有验收标准，做完无法判断对不对")
        sugs.append(_sug("acceptance", "无验收标准",
                         "写可逐条核对的检查项，审查岗照此打回/放行"))
    acc_text = c["acceptance"] + "；".join(checks)
    if any(w in acc_text for w in _QUANT_WORDS):
        score += 6
    elif acc_text:
        findings.append("验收标准不可量化，像「做好就行」")
        sugs.append(_sug("acceptance", "验收不可量化",
                         "加量化词：全部/每条/不超过/附来源/可追溯"))
    if roles:
        makers = [r for r in roles if r.get("role") not in
                  ("controller", "review")]
        if makers and all(_s(r.get("acceptance")) for r in makers):
            score += 4
        else:
            findings.append("有执行岗位缺自己的验收标准")
    elif checks:
        score += 4
    dims.append(_dim("acceptance", "验收可量化", score, 20, findings, sugs))

    # ⑤ 护栏齐全
    score, findings, sugs = 0, [], []
    if c["not_do"] or c["forbidden"]:
        score += 7
    else:
        findings.append("没写不做清单，岗位容易自作主张扩范围")
        sugs.append(_sug("guardrails", "无不做清单",
                         "写清不能碰什么，如不改原始数据、不承诺效果、"
                         "不绕过审批",
                         {"field": "forbidden",
                          "value": "不改原始数据；不承诺包过/保证效果；"
                                   "发布、付款、外发、删除一律走审批"}))
    budget = c["budget_daily_cny"]
    if isinstance(budget, (int, float)) and not isinstance(budget, bool) \
            and budget > 0:
        score += 6
    else:
        findings.append("没设每日预算上限，成本无护栏")
        sugs.append(_sug("guardrails", "未设预算",
                         "设每日预算上限，超限自动停线",
                         {"field": "budget_daily_cny", "value": 20}))
    boundary = c["approval_boundary"]
    if all(boundary.get(k) for k in
           ("publish", "payment", "send_external", "delete")):
        score += 7
    else:
        findings.append("有对外动作未设审批，跑偏代价大")
        sugs.append(_sug("guardrails", "审批边界不全",
                         "发布/付款/外发/删除默认全部需你审批"))
    dims.append(_dim("guardrails", "护栏齐全", score, 20, findings, sugs))

    total = sum(d["score"] for d in dims)
    if total >= 85:
        grade, verdict = "优", "线建得扎实，可以启用"
    elif total >= 70:
        grade, verdict = "良", "基本可用，建议补齐低分项再启用"
    elif total >= 50:
        grade, verdict = "中", "容易跑偏，先按建议补齐再启用"
    else:
        grade, verdict = "差", "先别启用，目标/交付物/验收至少补齐两项"
    suggestions = [s for d in dims for s in d["suggestions"]]
    return {"total": total, "max": 100, "grade": grade, "verdict": verdict,
            "dimensions": dims, "suggestions": suggestions,
            "source": SCORE_SOURCE,
            "completeness": round(total)}


def validate_roles_plan(roles):
    """岗位方案强制校验：问题清单（errors 拒绝创建，warnings 提示）。

    规则：每岗六件事齐全（职责/不负责/输入/交付物/验收/汇报对象）；
    必须有总控与独立审查；制作者不验收自己；汇报关系不能成环/自报。
    """
    errors, warnings = [], []
    if not isinstance(roles, list) or not roles:
        return {"ok": False, "errors": ["岗位方案为空"], "warnings": []}
    names = [_s(r.get("name")) for r in roles if isinstance(r, dict)]
    keys = [_s(r.get("role")) for r in roles if isinstance(r, dict)]
    if len(set(names)) != len(names):
        errors.append("岗位名称重复")
    if len(set([k for k in keys if k])) != len([k for k in keys if k]):
        errors.append("岗位标识重复")
    controllers = [r for r in roles if isinstance(r, dict) and
                   (r.get("role") == "controller" or
                    _s(r.get("name")) == "总控")]
    reviewers = [r for r in roles if isinstance(r, dict) and
                 (r.get("role") == "review" or
                  "审查" in _s(r.get("name")))]
    has_controller = bool(controllers)
    has_review = bool(reviewers)
    # 总控与审查必须是不同岗位（同一岗兼任=假独立审查）
    if controllers and reviewers and all(
            c is r for c in controllers for r in reviewers):
        errors.append("总控与审查是同一个岗位：审查必须独立，"
                      "制作者/总控不能验收自己")
    if len(roles) < 3:
        errors.append("岗位少于 3 个：至少总控+制作+独立审查，"
                      "否则无人制作或无人独立验收")
    if not has_controller:
        errors.append("缺少总控岗位：没人拆目标、派单、汇总，线会散")
    if not has_review:
        errors.append("缺少独立审查岗位：制作者不能验收自己，"
                      "必须有人独立核对交付物")
    for r in roles:
        if not isinstance(r, dict):
            errors.append("岗位条目不是对象")
            continue
        name = _s(r.get("name")) or "（未命名）"
        for field, label in (("responsibility", "职责"),
                             ("scope_out", "不负责什么"),
                             ("inputs", "输入材料"),
                             ("deliverable", "交付物"),
                             ("acceptance", "验收标准"),
                             ("reports_to", "汇报对象")):
            value = _s(r.get(field))
            if not value:
                errors.append(f"岗位「{name}」缺{label}")
            elif field in ("responsibility", "deliverable",
                           "acceptance") and len(value) < 4:
                errors.append(f"岗位「{name}」{label}太简略"
                              f"（「{value}」），写清具体内容")
        acc = _s(r.get("acceptance"))
        if re.search(r"自行验收|自己验收|自验收|本人验收|自己检查|"
                     r"自行检查|自己核对|自行核对|自己把关", acc):
            errors.append(f"岗位「{name}」验收标准写了自验收，"
                          "制作者不验收自己")
        reports_to = _s(r.get("reports_to"))
        if reports_to == name:
            errors.append(f"岗位「{name}」汇报对象是自己，汇报关系成环")
        elif reports_to and reports_to not in names and not any(
                k in reports_to for k in ("用户", "老板", "我")):
            errors.append(f"岗位「{name}」汇报对象「{reports_to}」"
                          "不存在（须是现有岗位或用户）")
        boundary = r.get("boundary")
        if isinstance(boundary, dict) and any(
                boundary.get(k) is False for k in
                ("publish", "payment", "send_external", "delete")):
            warnings.append(f"岗位「{name}」有对外动作免审批，"
                            "确认这是你有意放开的")
    # 汇报成环检测（按名称链）
    reports = {_s(r.get("name")): _s(r.get("reports_to"))
               for r in roles if isinstance(r, dict)}
    for start in reports:
        seen, cur = set(), start
        while cur in reports and cur not in seen:
            seen.add(cur)
            cur = reports[cur]
        if cur == start and len(seen) > 1:
            errors.append(f"汇报关系成环（从「{start}」出发绕回自己）")
            break
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def build_charter(c, roles=None):
    """组装落库宪章（结构化 + 注入文本）。"""
    score = score_charter(c, roles)
    charter = {
        "version": 1,
        "name": c["name"], "goal": c["goal"],
        "deliverable": c["deliverable"], "audience": c["audience"],
        "success": c["success"], "description": c["description"],
        "inputs": c["inputs"], "channel": c["channel"],
        "process_steps": c["process_steps"],
        "not_do": c["not_do"] or _list(c["forbidden"]),
        "budget_daily_cny": c["budget_daily_cny"],
        "approval_boundary": c["approval_boundary"],
        "acceptance_checks": c["acceptance_checks"],
        "acceptance": c["acceptance"] or "；".join(c["acceptance_checks"]),
        "template_key": c["template_key"],
        "quality_tier": quality_mod.normalize_tier(c.get("quality_tier")),
        "quality_gate": {
            **quality_mod.tier_info(c.get("quality_tier")),
            "tier": quality_mod.normalize_tier(c.get("quality_tier")),
            "note": "回执提交时按档位阈值规则评分真实产物，"
                    "未达阈值审查不能通过，须按问题清单整改后重交",
            "source": quality_mod.QUALITY_SOURCE,
        },
        "quality": {"total": score["total"], "grade": score["grade"],
                    "source": score["source"]},
        "methodology": ["按交付物定岗", "制作者不验收自己",
                        "中间结果落盘可核对", "结论先行",
                        "纠错沉淀规则"],
    }
    charter["injection_text"] = charter_text(charter)
    return charter


def charter_text(charter):
    """每任务执行前注入的宪章文本（防跑偏锚点）。"""
    if not charter:
        return ""
    lines = ["【线宪章 · 防跑偏锚点】本任务必须服务于以下宪章，"
             "与宪章无关或冲突时停下在回执中说明，不得自行扩范围。"]
    if charter.get("goal"):
        lines.append(f"线目标：{charter['goal']}")
    if charter.get("deliverable"):
        lines.append(f"最终交付物：{charter['deliverable']}")
    if charter.get("audience"):
        lines.append(f"交付对象：{charter['audience']}")
    if charter.get("success"):
        lines.append(f"成功标准：{charter['success']}")
    if charter.get("process_steps"):
        lines.append("流程：" + " → ".join(charter["process_steps"]))
    if charter.get("not_do"):
        lines.append("不做清单：" + "；".join(charter["not_do"]))
    checks = charter.get("acceptance_checks") or []
    if checks:
        lines.append("验收检查项（逐条自检，中间结果落盘可核对）：")
        lines += [f"  {i + 1}. {x}" for i, x in enumerate(checks)]
    elif charter.get("acceptance"):
        lines.append(f"验收标准：{charter['acceptance']}")
    if charter.get("budget_daily_cny"):
        lines.append(f"每日预算上限：{charter['budget_daily_cny']} 元，"
                     "超限停线")
    tier = quality_mod.tier_info(charter.get("quality_tier"))
    lines.append(
        f"质量门禁：本线产出质量档位为「{tier['label']}」"
        f"（{tier['key']}），交付物规则评分须达到 {tier['threshold']} 分"
        "才可审查通过；回执时按交付物类型检查真实文件（文档查标题"
        "层级/目录/表格/页码/图表，软件查 README/测试/错误处理/安全，"
        "图纸查标题栏/比例/单位/图层，视频查字幕封面/分辨率），"
        "未达阈值先按问题清单整改再重交，不要指望审查放行。"
        f"{tier['cost_hint']}。")
    lines.append("审批边界：发布、付款、对外发送、删除一律停下等待"
                 "人工审批；制作者不验收自己，交付须经审查岗独立核对。")
    lines.append("回执要求：结论先行；写明产物路径与逐条自检结果；"
                 "发现宪章与任务冲突先报告，不自行改目标。")
    return "\n".join(lines)


def _tokens(text):
    text = _s(text, 8000).lower()
    toks = set(re.findall(r"[a-z0-9]{2,}", text))
    han = re.findall(r"[\u4e00-\u9fff]+", text)
    for seg in han:
        for i in range(len(seg) - 1):
            bg = seg[i:i + 2]
            if bg not in _STOP_BIGRAMS:
                toks.add(bg)
    return toks


def deviation_check(charter, title, goal=""):
    """任务偏离检测：与宪章关键词零重叠时警告（不拦截派活）。"""
    if not charter:
        return {"level": "none", "warning": "",
                "detail": "本线无宪章，未做偏离检测"}
    anchor = " ".join([
        charter.get("goal", ""), charter.get("deliverable", ""),
        charter.get("description", ""), charter.get("inputs", ""),
        " ".join(charter.get("process_steps") or []),
        charter.get("channel", "")])
    anchor_toks = _tokens(anchor)
    task_toks = _tokens(f"{title} {goal}")
    if not anchor_toks or not task_toks:
        return {"level": "none", "warning": "",
                "detail": "宪章或任务文本太短，未做偏离检测"}
    overlap = anchor_toks & task_toks
    ratio = len(overlap) / max(1, min(len(task_toks), 40))
    forbidden_hit = [x for x in (charter.get("not_do") or [])
                     if _tokens(x) & task_toks and
                     len(_tokens(x) & task_toks) >= 2]
    if forbidden_hit:
        return {"level": "high", "overlap": sorted(overlap)[:10],
                "warning": "⚠ 任务可能触碰不做清单：" +
                           "；".join(forbidden_hit[:2]) +
                           "。请确认是否确要派，或改派到其他线。",
                "detail": "命中不做清单关键词"}
    if not overlap:
        return {"level": "high", "overlap": [],
                "warning": "⚠ 任务与本线目标看不出关系，可能跑偏："
                           f"本线目标是「{charter.get('goal') or charter.get('deliverable')}」。"
                           "确认无误可继续派活；临时活建议注明原因。",
                "detail": "任务与宪章关键词零重叠"}
    if ratio < 0.08:
        return {"level": "medium", "overlap": sorted(overlap)[:10],
                "warning": "任务与本线目标关联较弱，派活前请确认"
                           "它服务于线目标。",
                "detail": f"关键词重叠率 {ratio:.0%}"}
    return {"level": "none", "overlap": sorted(overlap)[:10],
            "warning": "", "detail": f"与宪章关键词重叠 {len(overlap)} 个"}


# ---------- 模板库（完整宪章示例，改几个字段就能建线） ----------

TEMPLATE_CHARTERS = {
    "invoice_ocr": {
        "key": "invoice_ocr", "title": "文档 / OCR 发票台账",
        "description": "导入票据后本地校验，产出台账与异常清单。",
        "charter": {
            "name": "发票台账线",
            "goal": "把客户每月票据整理成校验过的台账，异常单独列清单",
            "deliverable": "发票台账 Excel/CSV + 异常清单",
            "audience": "客户财务",
            "success": "金额勾稽一致，异常全部列出且可追溯到原票",
            "description": "客户把每月票据发来，识别字段、校验金额与"
                           "税率、整理成台账，异常单独列清单交付",
            "inputs": "客户票据图片/PDF、销项清单",
            "channel": "微信/闲鱼接单",
            "process_steps": ["收集票据并登记", "识别票据字段",
                              "校验金额与税率勾稽", "整理台账与异常清单"],
            "forbidden": "不改原始金额；不替客户做账务结论；"
                         "票据不上传第三方",
            "budget_daily_cny": 20,
            "acceptance_checks": [
                "台账金额与票据逐笔勾稽一致",
                "重复票号、税率缺失、金额不符全部列入异常清单",
                "每行可追溯到原始票据编号",
                "异常不擅自改数，只标黄提示"],
            "template_key": "invoice_ocr", "quality_tier": "premium",
        },
    },
    "ecommerce_content": {
        "key": "ecommerce_content", "title": "电商内容包",
        "description": "商品信息进，标题/卖点/详情文案包出，发布走审批。",
        "charter": {
            "name": "电商内容线",
            "goal": "根据商品表批量产出可上架的标题、卖点与详情文案包",
            "deliverable": "文案包（标题/卖点/详情）+ 发布前检查清单",
            "audience": "店铺运营（上架前由我确认）",
            "success": "文案无夸大宣传与侵权词，逐条通过合规审查",
            "description": "商品表进来，先调研同类卖点与禁用词，"
                           "再批量写标题卖点，审查合规后打包交付",
            "inputs": "商品表（名称/参数/图片）、店铺类目与禁用词",
            "channel": "闲鱼/淘宝店铺",
            "process_steps": ["整理商品信息并分类", "调研同类卖点与禁用词",
                              "撰写标题与卖点文案", "详情页排版与合规检查"],
            "forbidden": "不夸大功效；不用侵权品牌词；不直接发布上架",
            "budget_daily_cny": 20,
            "acceptance_checks": [
                "每件商品标题、卖点、详情齐全",
                "无夸大宣传词与侵权词，禁用词逐条核对",
                "参数与商品表一致，不编造规格",
                "发布前检查清单逐项打勾"],
            "template_key": "ecommerce_content", "quality_tier": "premium",
        },
    },
    "research_report": {
        "key": "research_report", "title": "研究报告",
        "description": "先定提纲与来源，再写带引用的报告，结论可追溯。",
        "charter": {
            "name": "研究报告线",
            "goal": "围绕给定主题产出带引用的研究报告与来源清单",
            "deliverable": "研究报告（带引用）+ 来源清单",
            "audience": "我自己决策用",
            "success": "关键结论附可核查来源，事实/推断/未知分开标注",
            "description": "先拆研究问题与提纲，收集一手来源核查，"
                           "再写报告，审查岗逐条核对引用",
            "inputs": "研究主题、已有资料、关注问题清单",
            "channel": "自用",
            "process_steps": ["拆研究问题定提纲", "收集并核查一手来源",
                              "撰写报告初稿", "核查引用与结论"],
            "forbidden": "不编造数据与引用；不把推断写成事实；"
                         "不承诺收益结论",
            "budget_daily_cny": 20,
            "acceptance_checks": [
                "关键结论逐条附可核查来源链接",
                "事实、推断、未知分开标注",
                "价格/日期等关键数据回一手来源核对",
                "来源清单与正文引用一一对应"],
            "template_key": "research_report", "quality_tier": "premium",
        },
    },
    "blank": {
        "key": "blank", "title": "空白线（自己填）",
        "description": "只有总控/研究/制作/审查基础岗位，业务内容自己填。",
        "charter": {
            "name": "", "goal": "", "deliverable": "", "audience": "",
            "success": "", "description": "", "inputs": "", "channel": "",
            "process_steps": [], "forbidden": "", "budget_daily_cny": 20,
            "acceptance_checks": [], "template_key": "blank",
            "quality_tier": "premium",
        },
    },
}


def template_list():
    out = []
    for spec in TEMPLATE_CHARTERS.values():
        c = parse_charter(spec["charter"])
        out.append({"key": spec["key"], "title": spec["title"],
                    "description": spec["description"],
                    "charter": spec["charter"],
                    "quality": score_charter(c)["total"]})
    return out


def trial_task_preview(c, roles):
    """试运行任务单预览：不真执行，让用户确认分工与交付物。"""
    makers = [r for r in (roles or [])
              if r.get("role") not in ("controller", "review")]
    first = makers[0] if makers else (roles[0] if roles else {})
    checks = c["acceptance_checks"] or _list(c["acceptance"])
    return {
        "title": f"试运行：{c['deliverable'] or c['goal'] or '首个交付物'}"
                 "（小样本）",
        "goal": (f"用一小份真实输入试跑完整流程，验证岗位分工与交付物："
                 f"{c['goal'] or c['deliverable']}"),
        "assignee_role": first.get("role") or first.get("name") or "",
        "assignee_name": first.get("name") or "",
        "deliverable": c["deliverable"],
        "acceptance": "；".join(checks) or c["acceptance"],
        "flow": [r.get("name") for r in (roles or [])],
        "note": "试运行任务单仅预览：确认分工与交付物无误后，"
                "启用该线开关再正式派活；未就绪（缺模型 Key）时"
                "任务只排队不假装执行。",
    }
