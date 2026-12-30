"""自学习闭环：反馈采集 → 复盘调整 → 规则沉淀 → 效果度量。

用户原话（2026-12-29）：「还要有自学习的能力，哪里不好，自己要进行调整」。

真机制：
- 事件（打回/取消/改派/执行失败/超预算）自动落 learning_samples；
- 用户纠正（打回理由等）沉淀为 learning_rules，注入后续任务上下文；
- 小调整（补检查清单/防坑要点）可自动应用并记录版本；
  大调整（改目标/岗位增删/预算/权限）只生成待确认项，用户确认才应用；
- 度量如实标注样本量，样本太少不下结论。
开关与自动应用范围按线存 global_settings（learning:<line_id>）。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

from . import tasks as tasks_mod
from .errors import ValidationError

DEFAULT_SETTINGS = {"enabled": True, "auto_apply_small": True,
                    "threshold": 3}
_EVENT_CATEGORY = {
    "review_rejected": "审查打回", "task_cancelled": "用户取消",
    "task_reassigned": "用户改派", "task_run_failed": "执行失败",
    "budget_exceeded": "成本超支", "task_timeout": "超时",
    "user_correction": "用户纠正",
    "quality_gate_failed": "质量门禁未达标",
}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _id(prefix):
    return prefix + "-" + uuid.uuid4().hex[:10]


def get_settings(store, line_id):
    store.require_line(line_id)
    raw = store.get_global_setting(f"learning:{line_id}", {})
    settings = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        settings.update({k: raw[k] for k in DEFAULT_SETTINGS if k in raw})
    return settings


def update_settings(store, line_id, body):
    settings = get_settings(store, line_id)
    if not isinstance(body, dict):
        raise ValidationError("自学习设置必须是对象")
    for key in ("enabled", "auto_apply_small"):
        if key in body:
            if not isinstance(body[key], bool):
                raise ValidationError(f"{key} 必须是 true/false")
            settings[key] = body[key]
    if "threshold" in body:
        v = body["threshold"]
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 50:
            raise ValidationError("threshold 必须是 1-50 的整数")
        settings["threshold"] = v
    store.set_global_setting(f"learning:{line_id}", settings)
    return settings


def record_sample(store, line_id, event, role="", task_id="", title="",
                  detail="", correction=""):
    """记录学习样本；自学习关闭时不记录（如实返回 None）。"""
    try:
        settings = get_settings(store, line_id)
    except Exception:
        return None
    if not settings["enabled"]:
        return None
    sample = {"id": _id("sample"), "event": event,
              "category": _EVENT_CATEGORY.get(event, event),
              "role": role or "", "task_id": task_id or "",
              "title": str(title or "")[:200],
              "detail": str(detail or "")[:2000],
              "correction": str(correction or "")[:2000],
              "created_at": _now()}
    with store.connect_line(line_id) as conn:
        conn.execute(
            "INSERT INTO learning_samples(id,event,category,role,task_id,"
            "title,detail,correction,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (sample["id"], sample["event"], sample["category"],
             sample["role"], sample["task_id"], sample["title"],
             sample["detail"], sample["correction"], sample["created_at"]))
        conn.commit()
    # 用户纠正 → 立即沉淀为长期规则（小调整自动应用范围）
    if correction and settings["auto_apply_small"]:
        add_rule(store, line_id, role=role,
                 rule=f"避免重犯：{correction.strip()[:300]}",
                 source_sample=sample["id"])
    maybe_generate_report(store, line_id)
    return sample


def record_quality_issues(store, line_id, quality, role="",
                          task_id="", title=""):
    """质量门禁联动接口：把规则评分的问题清单记录为学习样本，
    并沉淀为「交付前整改」规则注入后续任务；已达标则不记录。
    quality 为 app.quality.evaluate_task_output 的返回 dict。"""
    if not isinstance(quality, dict) or quality.get("passed", True):
        return None
    issues = [str(x) for x in (quality.get("issues") or []) if str(x)]
    detail = (f"质量档位 {quality.get('tier_label') or quality.get('tier')}"
              f"，规则评分 {quality.get('score')}/"
              f"{quality.get('threshold')}（"
              f"{quality.get('type_label') or quality.get('type')}）")
    correction = ""
    if issues:
        correction = ("交付前先过质量门禁自检并整改：" +
                      "；".join(issues[:3]))
    return record_sample(
        store, line_id, "quality_gate_failed", role=role,
        task_id=task_id, title=title, detail=detail,
        correction=correction)


def list_samples(store, line_id, limit=100):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT * FROM learning_samples ORDER BY created_at DESC,id DESC "
            "LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def add_rule(store, line_id, role, rule, source_sample=""):
    rule = str(rule or "").strip()
    if not rule:
        raise ValidationError("规则不能为空")
    with store.connect_line(line_id) as conn:
        existing = conn.execute(
            "SELECT id FROM learning_rules WHERE role=? AND rule=?",
            (role or "", rule)).fetchone()
        if existing:
            return dict(conn.execute(
                "SELECT * FROM learning_rules WHERE id=?",
                (existing["id"],)).fetchone())
        rid = _id("rule")
        conn.execute(
            "INSERT INTO learning_rules(id,role,rule,source_sample,enabled,"
            "version,created_at) VALUES(?,?,?,?,1,1,?)",
            (rid, role or "", rule[:1000], source_sample, _now()))
        conn.commit()
        return dict(conn.execute(
            "SELECT * FROM learning_rules WHERE id=?", (rid,)).fetchone())


def list_rules(store, line_id):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT * FROM learning_rules ORDER BY created_at,id").fetchall()
    return [dict(r) for r in rows]


def set_rule_enabled(store, line_id, rule_id, enabled):
    if not isinstance(enabled, bool):
        raise ValidationError("enabled 必须是 true/false")
    with store.connect_line(line_id) as conn:
        cur = conn.execute(
            "UPDATE learning_rules SET enabled=? WHERE id=?",
            (1 if enabled else 0, rule_id))
        conn.commit()
        if cur.rowcount != 1:
            raise KeyError(f"规则不存在：{rule_id}")
    return [r for r in list_rules(store, line_id) if r["id"] == rule_id][0]


def delete_rule(store, line_id, rule_id):
    with store.connect_line(line_id) as conn:
        cur = conn.execute(
            "DELETE FROM learning_rules WHERE id=?", (rule_id,))
        conn.commit()
        if cur.rowcount != 1:
            raise KeyError(f"规则不存在：{rule_id}")
    return {"deleted": rule_id}


def rules_text(store, line_id, role=""):
    """注入任务上下文的已沉淀规则（全线规则 + 该岗位规则）。"""
    try:
        settings = get_settings(store, line_id)
        if not settings["enabled"]:
            return ""
        rules = [r for r in list_rules(store, line_id)
                 if r["enabled"] and (not r["role"] or not role or
                                      r["role"] == role)]
    except Exception:
        return ""
    if not rules:
        return ""
    lines = ["【自学习沉淀规则 · 同类错误不再犯】"]
    lines += [f"- {r['rule']}" for r in rules[-20:]]
    return "\n".join(lines)


def metrics(store, line_id):
    """效果度量：通过率/打回率/平均成本，标注样本量。"""
    store.require_line(line_id)
    tasks = tasks_mod.list_tasks(store, line_id)
    by_role = {}
    for t in tasks:
        role = t.get("assignee_role") or "未分配"
        m = by_role.setdefault(role, {"role": role, "total": 0, "done": 0,
                                      "rejected": 0, "cancelled": 0,
                                      "reviewed": 0})
        m["total"] += 1
        if t["status"] == "done":
            m["done"] += 1
            m["reviewed"] += 1
        elif t["status"] == "rejected":
            m["rejected"] += 1
            m["reviewed"] += 1
        elif t["status"] == "cancelled":
            m["cancelled"] += 1
    for m in by_role.values():
        n = m["reviewed"]
        m["pass_rate"] = round(m["done"] / n, 3) if n else None
        m["reject_rate"] = round(m["rejected"] / n, 3) if n else None
        m["sample_note"] = ("样本太少（已审查 %d 个），不下结论" % n
                            if n < 5 else f"已审查 {n} 个任务")
    with store.connect_line(line_id) as conn:
        cost = conn.execute(
            "SELECT AVG(amount_cny) AS avg_cost, COUNT(*) AS n FROM costs "
            "WHERE cost_known=1 AND amount_cny IS NOT NULL").fetchone()
        samples_n = conn.execute(
            "SELECT COUNT(*) AS c FROM learning_samples").fetchone()["c"]
    return {"roles": sorted(by_role.values(), key=lambda x: x["role"]),
            "avg_cost_cny": (round(cost["avg_cost"], 4)
                             if cost["avg_cost"] is not None else None),
            "cost_samples": cost["n"], "learning_samples": samples_n,
            "task_total": len(tasks)}


def _adjustment(store, line_id, kind, size, title, detail, payload,
                status="pending"):
    adj = {"id": _id("adj"), "kind": kind, "size": size, "title": title,
           "detail": detail, "payload": payload, "status": status,
           "created_at": _now(), "decided_at": _now() if status != "pending"
           else ""}
    with store.connect_line(line_id) as conn:
        # 全状态去重：同类同题调整只生成一次，复盘不重复刷
        dup = conn.execute(
            "SELECT id FROM learning_adjustments WHERE kind=? AND title=?",
            (kind, title)).fetchone()
        if dup:
            return None
        conn.execute(
            "INSERT INTO learning_adjustments(id,kind,size,title,detail,"
            "payload,status,created_at,decided_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (adj["id"], kind, size, title, detail,
             json.dumps(payload, ensure_ascii=False), status,
             adj["created_at"], adj["decided_at"]))
        conn.commit()
    return adj


def list_adjustments(store, line_id):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT * FROM learning_adjustments ORDER BY created_at DESC,id DESC"
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.get("payload") or "{}")
        except (ValueError, TypeError):
            d["payload"] = {}
        out.append(d)
    return out


def generate_report(store, line_id):
    """复盘：问题归类、根因、调整建议；小调整自动应用，大调整待确认。"""
    settings = get_settings(store, line_id)
    samples = list_samples(store, line_id, limit=500)
    by_category, by_role = {}, {}
    for s in samples:
        by_category[s["category"]] = by_category.get(s["category"], 0) + 1
        if s["role"]:
            by_role[s["role"]] = by_role.get(s["role"], 0) + 1
    created = []
    # 小调整：同类问题 ≥2 次 → 补检查清单规则（自动应用，可停用）
    for category, count in by_category.items():
        if count >= 2:
            rule_text = (f"防坑检查：{category}已发生 {count} 次，"
                         "交付前逐条自检并在回执写明核对结果")
            if settings["auto_apply_small"]:
                add_rule(store, line_id, role="", rule=rule_text)
                adj = _adjustment(
                    store, line_id, "add_checklist_rule", "small",
                    f"补检查规则：{category}",
                    f"同类问题 {count} 次，已自动沉淀为全线检查规则"
                    "（可在规则库停用）",
                    {"rule": rule_text}, status="applied")
            else:
                adj = _adjustment(
                    store, line_id, "add_checklist_rule", "small",
                    f"建议补检查规则：{category}",
                    f"同类问题 {count} 次，自动应用已关闭，待你确认",
                    {"rule": rule_text})
            if adj:
                created.append(adj)
    # 大调整：某岗位打回 ≥3 → 建议收紧验收/加审查步（必须用户确认）
    for role, count in by_role.items():
        rejected = sum(1 for s in samples
                       if s["role"] == role and
                       s["event"] == "review_rejected")
        if rejected >= 3:
            adj = _adjustment(
                store, line_id, "tighten_acceptance", "large",
                f"岗位「{role}」多次打回，建议收紧验收并加审查步",
                f"该岗位被打回 {rejected} 次。大调整（改验收/流程）"
                "需你确认后应用，不自动改。",
                {"role": role, "rejected": rejected})
            if adj:
                created.append(adj)
    budget_hits = by_category.get("成本超支", 0)
    if budget_hits >= 2:
        adj = _adjustment(
            store, line_id, "review_budget", "large",
            "多次成本超支，建议复核预算或任务粒度",
            f"超支 {budget_hits} 次。改预算属大调整，需你确认。",
            {"budget_hits": budget_hits})
        if adj:
            created.append(adj)
    return {"samples": len(samples), "by_category": by_category,
            "by_role": by_role, "metrics": metrics(store, line_id),
            "new_adjustments": created,
            "note": ("样本太少（%d 个），只记录不下结论" % len(samples)
                     if len(samples) < 5 else "已按问题归类生成调整建议")}


def maybe_generate_report(store, line_id):
    settings = get_settings(store, line_id)
    n = len(list_samples(store, line_id, limit=500))
    if n and n % max(1, settings["threshold"]) == 0:
        return generate_report(store, line_id)
    return None


def decide_adjustment(store, line_id, adj_id, approve):
    if not isinstance(approve, bool):
        raise ValidationError("approve 必须是 true/false")
    adjs = list_adjustments(store, line_id)
    adj = next((a for a in adjs if a["id"] == adj_id), None)
    if adj is None:
        raise KeyError(f"调整项不存在：{adj_id}")
    if adj["status"] != "pending":
        raise ValidationError(f"调整项已处理（{adj['status']}），不能重复决定")
    status = "applied" if approve else "rejected"
    if approve and adj["kind"] == "review_budget":
        # 真实动作：每日预算上调 50%（大调整经用户确认），并沉淀成本规则
        line = store.get_line(line_id)
        old_budget = float(line.get("budget_daily_cny") or 20)
        new_budget = round(old_budget * 1.5, 2)
        store.update_line(line_id, {"budget_daily_cny": new_budget})
        add_rule(store, line_id, role="",
                 rule=f"成本护栏：每日预算已由 {old_budget} 元上调至 "
                      f"{new_budget} 元；派活前先预估成本，超剩余预算先报告")
    if approve and adj["kind"] == "add_checklist_rule":
        add_rule(store, line_id, role=adj["payload"].get("role", ""),
                 rule=adj["payload"].get("rule", adj["title"]))
    if approve and adj["kind"] == "tighten_acceptance":
        # 大调整确认后：沉淀强规则 + 宪章验收补一条（真实落库）
        role = adj["payload"].get("role", "")
        add_rule(store, line_id, role=role,
                 rule="交付前逐条对照验收检查项自检，中间结果落盘，"
                      "审查岗独立核对后才算完成")
        line = store.get_line(line_id)
        charter = line.get("charter")
        if isinstance(charter, dict):
            checks = list(charter.get("acceptance_checks") or [])
            extra = "审查岗逐条核对验收检查项并记录结果"
            if extra not in checks:
                checks.append(extra)
                charter["acceptance_checks"] = checks
                charter["acceptance"] = "；".join(checks)
                from .charter import charter_text
                charter["injection_text"] = charter_text(charter)
                store.update_line(line_id, {"charter": charter})
    with store.connect_line(line_id) as conn:
        conn.execute(
            "UPDATE learning_adjustments SET status=?,decided_at=? WHERE id=?",
            (status, _now(), adj_id))
        conn.commit()
    return [a for a in list_adjustments(store, line_id)
            if a["id"] == adj_id][0]


def overview(store, line_id):
    return {"settings": get_settings(store, line_id),
            "samples": list_samples(store, line_id, limit=50),
            "rules": list_rules(store, line_id),
            "adjustments": list_adjustments(store, line_id),
            "metrics": metrics(store, line_id)}
