"""护栏：成本记账、按线日预算、超限自动停线；结构化日志。

成本语义（不冒充）：
- 适配层返回 cost_cny 或 usage+单价可换算 → 真实记账 cost_known=true。
- 无 usage/cost → 记录 cost_known=false 的 unknown 条目，金额显示为 null，
  不计入已花费汇总，并在成本页如实提示预算可能被低估，绝不恒为 0 冒充。
预算：有限正数（见 store.validate_budget）；已知成本达上限自动停线。
"""
from __future__ import annotations

import json
import math
import os
import uuid
from datetime import date, datetime

from . import learning as learning_mod


class BudgetExceeded(Exception):
    """超预算：调用方应返回 409。"""


_ACTION_LABELS = {
    "line_started": "线已启动", "line_stopped": "线已停止",
    "task_created": "任务已创建", "task_run": "任务执行完成待审查",
    "task_run_failed": "任务执行失败",
    "task_submitted_to_deerflow": "任务已提交智能体执行",
    "task_receipt": "回执已提交", "task_manual_receipt": "人工回执已提交",
    "task_manual_start": "人工执行开始",
    "task_resubmitted": "打回后重新提交回执",
    "task_review_approved": "审查通过", "task_review_rejected": "审查打回",
    "invoice_ledger_run": "发票台账校验（本地引擎）",
    "sample_invoice_ledger_run": "样品发票台账自检",
    "cross_line_transfer_received": "收到跨线转交任务",
    "shared_material_received": "收到共享素材",
    "budget_exceeded_auto_stop": "超预算自动停线",
    "budget_gate_blocked": "预算门禁拦截",
    "cost_unknown": "成本未知（适配层未返回用量）",
    "model_config_saved": "模型配置已保存",
    "permission_change_requested": "申请关闭审批开关",
    "sandbox_access_authorized": "本地沙箱越界授权已消费",
    "sandbox_mode_changed": "沙箱模式变更",
}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def log_event(store, line_id, action, input_summary="", artifacts=None,
              cost_cny=0, duration_ms=0, detail=""):
    store.require_line(line_id)
    cost = float(cost_cny or 0)
    if not math.isfinite(cost):
        cost = 0.0
    with store.connect_line(line_id) as conn:
        cur = conn.execute(
            "INSERT INTO logs(ts,action,input_summary,artifacts,cost_cny,"
            "duration_ms,detail) VALUES(?,?,?,?,?,?,?)",
            (_now(), str(action), str(input_summary or "")[:500],
             json.dumps(artifacts or [], ensure_ascii=False),
             cost, int(duration_ms or 0), str(detail or "")[:1000]))
        conn.commit()
        return cur.lastrowid


def list_logs(store, line_id, limit=200):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT id,ts,action,input_summary,artifacts,cost_cny,duration_ms,"
            "detail FROM logs ORDER BY id DESC LIMIT ?",
            (int(limit),)).fetchall()
    logs = []
    for r in reversed(rows):
        d = dict(r)
        try:
            d["artifacts"] = json.loads(d["artifacts"] or "[]")
        except ValueError:
            d["artifacts"] = []
        d["created_at"] = d["ts"]
        d["action_label"] = _ACTION_LABELS.get(d["action"], d["action"])
        logs.append(d)
    return logs


def unknown_cost_limit():
    try:
        return max(1, int(os.environ.get("MLA_UNKNOWN_COST_DAILY_LIMIT", "3")))
    except ValueError:
        return 3


def budget_status(store, line_id):
    row = store.require_line(line_id)
    budget = float(row["budget_daily_cny"])
    spent = store.spent_today(line_id)
    reserved = store.reserved_today(line_id)
    unknown = store.unknown_costs_today(line_id)
    return {
        "budget_daily_cny": budget,
        "spent_today_cny": spent,
        "reserved_today_cny": reserved,
        "effective_spent_cny": round(spent + reserved, 4),
        "remaining_cny": round(budget - spent - reserved, 4),
        "over_budget": spent > budget,
        # 门禁口径含预留：并发任务预占后不能再超额放行
        "budget_reached": spent + reserved >= budget,
        "unknown_costs_today": unknown,
        "unknown_cost_limit": unknown_cost_limit(),
        "has_unknown_costs": unknown > 0,
        "cost_note": (f"今日有 {unknown} 笔成本未知（执行未返回用量），"
                      "未计入已花费，预算护栏可能低估实际花费"
                      if unknown else ""),
    }


def reserve_budget(store, line_id, task_id, amount_cny):
    """执行前原子预留预算（BEGIN IMMEDIATE 串行化检查+插入）。

    并发任务各自预占估算成本，合计不得超过日预算；实际成本
    落账后 release_reservation 释放。预留不足抛 BudgetExceeded。
    """
    amount = _validate_amount(amount_cny)
    if amount <= 0:
        raise ValueError("预算预留金额必须为正数")
    row = store.require_line(line_id)
    budget = float(row["budget_daily_cny"])
    reservation_id = "cost-" + uuid.uuid4().hex[:10]
    with store.connect_line(line_id) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            spent = conn.execute(
                "SELECT COALESCE(SUM(amount_cny),0) AS s FROM costs "
                "WHERE date=? AND cost_known=1 "
                "AND COALESCE(entry_kind,'actual')<>'reservation'",
                (date.today().isoformat(),)).fetchone()["s"]
            reserved = conn.execute(
                "SELECT COALESCE(SUM(amount_cny),0) AS s FROM costs "
                "WHERE date=? AND entry_kind='reservation'",
                (date.today().isoformat(),)).fetchone()["s"]
            if float(spent) + float(reserved) + amount > budget:
                conn.rollback()
                raise BudgetExceeded(
                    f"预算预留不足：今日已花 {float(spent):.4g} 元 + "
                    f"已预留 {float(reserved):.4g} 元 + 本次预估 "
                    f"{amount:.4g} 元超过日预算 {budget:.4g} 元，"
                    "任务未执行（等其他任务结束或调高预算）")
            conn.execute(
                "INSERT INTO costs(id,amount_cny,description,task_id,date,"
                "created_at,cost_known,usage_json,model,entry_kind) "
                "VALUES(?,?,?,?,?,?,1,'','','reservation')",
                (reservation_id, amount, "任务执行预算预留",
                 str(task_id or ""), date.today().isoformat(), _now()))
            conn.commit()
        except BudgetExceeded:
            raise
        except Exception:
            conn.rollback()
            raise
    return {"reservation_id": reservation_id, "reserved_cny": amount,
            **budget_status(store, line_id)}


def release_reservation(store, line_id, task_id, reservation_id=None):
    """释放预算预留。给了 reservation_id 只释放那一笔（并发同任务
    时不误删对方预留）；不给则释放该任务全部预留（落账后清理）。"""
    with store.connect_line(line_id) as conn:
        if reservation_id:
            cur = conn.execute(
                "DELETE FROM costs WHERE id=? AND entry_kind='reservation'",
                (str(reservation_id),))
        else:
            cur = conn.execute(
                "DELETE FROM costs WHERE task_id=? "
                "AND entry_kind='reservation'", (str(task_id or ""),))
        conn.commit()
        return cur.rowcount


def _validate_amount(amount_cny):
    if isinstance(amount_cny, bool) or \
            not isinstance(amount_cny, (int, float)):
        raise ValueError("成本金额必须是数字")
    amount = float(amount_cny)
    if not math.isfinite(amount) or amount < 0:
        raise ValueError("成本金额必须是有限非负数字")
    return amount


def record_cost(store, line_id, amount_cny, description="", task_id="",
                usage=None, model="", cost_known=True):
    """记录一笔成本。cost_known=False 时 amount_cny 应为 None（unknown）。"""
    store.require_line(line_id)
    if cost_known:
        amount = _validate_amount(amount_cny)
    else:
        amount = None
    usage_json = json.dumps(usage, ensure_ascii=False) if usage else ""
    cost_id = "cost-" + uuid.uuid4().hex[:10]
    with store.connect_line(line_id) as conn:
        conn.execute(
            "INSERT INTO costs(id,amount_cny,description,task_id,date,"
            "created_at,cost_known,usage_json,model,entry_kind) "
            "VALUES(?,?,?,?,?,?,?,?,?,'actual')",
            (cost_id, amount, str(description or ""), str(task_id or ""),
             date.today().isoformat(), _now(), 1 if cost_known else 0,
             usage_json, str(model or "")))
        conn.commit()
    status = budget_status(store, line_id)
    stopped = False
    if status["over_budget"]:
        store.stop_line(line_id, reason="budget")
        stopped = True
        learning_mod.record_sample(
            store, line_id, "budget_exceeded", task_id=task_id,
            title=str(description or "")[:200],
            detail=f"今日已知累计 {status['spent_today_cny']} 元，"
                   f"超过日预算 {status['budget_daily_cny']} 元")
        log_event(store, line_id, "budget_exceeded_auto_stop",
                  input_summary=f"今日已知累计 {status['spent_today_cny']} 元，"
                                f"超过日预算 {status['budget_daily_cny']} 元，已自动停线",
                  cost_cny=amount or 0)
    if not cost_known:
        log_event(store, line_id, "cost_unknown",
                  input_summary=str(description or "成本未知")[:200],
                  detail="适配层未返回 usage/cost，已记为 unknown，"
                         "不计入已花费汇总")
    status.update({"cost_id": cost_id, "amount_cny": amount,
                   "cost_known": bool(cost_known), "auto_stopped": stopped})
    return status


def record_unknown_cost(store, line_id, description="", task_id="",
                        usage=None, model=""):
    return record_cost(store, line_id, None, description=description,
                       task_id=task_id, usage=usage, model=model,
                       cost_known=False)


def unknown_cost_exists(store, line_id, task_id):
    with store.connect_line(line_id) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM costs WHERE task_id=? AND cost_known=0",
            (task_id,)).fetchone()
    return int(row["c"]) > 0


def resolve_unknown_cost(store, line_id, task_id, amount_cny,
                         usage=None, model=""):
    """回执带回真实成本时，把该任务最近一笔 unknown 更新为已知，避免双记。"""
    amount = _validate_amount(amount_cny)
    with store.connect_line(line_id) as conn:
        row = conn.execute(
            "SELECT id FROM costs WHERE task_id=? AND cost_known=0 "
            "ORDER BY created_at DESC,id DESC LIMIT 1", (task_id,)).fetchone()
        if row is None:
            return None
        conn.execute(
            "UPDATE costs SET amount_cny=?, cost_known=1, usage_json=?, "
            "model=? WHERE id=?",
            (amount, json.dumps(usage, ensure_ascii=False) if usage else "",
             str(model or ""), row["id"]))
        conn.commit()
        return row["id"]


def compute_cost_from_usage(usage, pricing):
    """usage + 线内单价表换算成本（元）。无单价返回 None（记 unknown）。
    pricing 支持 input/output 的 *_cny_per_1k 或 *_cny_per_million。"""
    if not isinstance(usage, dict) or not isinstance(pricing, dict) \
            or not pricing:
        return None

    def tokens(*keys):
        for k in keys:
            v = usage.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) \
                    and math.isfinite(float(v)) and float(v) >= 0:
                return float(v)
        return None

    in_tok = tokens("input_tokens", "prompt_tokens", "input", "prompt")
    out_tok = tokens("output_tokens", "completion_tokens", "output",
                     "completion")
    if in_tok is None and out_tok is None:
        total = tokens("total_tokens", "total")
        if total is None:
            return None
        in_tok, out_tok = total, 0.0
    in_tok = in_tok or 0.0
    out_tok = out_tok or 0.0

    def price(prefix):
        for suffix, divisor in (("_cny_per_million", 1_000_000),
                                ("_cny_per_1k", 1_000),
                                ("_cny_per_token", 1)):
            v = pricing.get(prefix + suffix)
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                return float(v) / divisor
        return None

    in_price, out_price = price("input"), price("output")
    if in_price is None and out_price is None:
        return None
    cost = in_tok * (in_price or 0) + out_tok * (out_price or 0)
    return round(cost, 6) if math.isfinite(cost) else None


def ensure_can_run(store, line_id):
    status = budget_status(store, line_id)
    if status["unknown_costs_today"] >= status["unknown_cost_limit"]:
        # unknown 成本限制：用量一直不回传时预算护栏形同虚设，
        # 达上限先停下核对，而不是无限放行
        log_event(store, line_id, "budget_gate_blocked",
                  input_summary=f"今日已有 {status['unknown_costs_today']} 笔"
                                "成本未知（执行未返回用量），达上限 "
                                f"{status['unknown_cost_limit']} 笔，拒绝执行")
        raise BudgetExceeded(
            f"今日已有 {status['unknown_costs_today']} 笔成本未知"
            "（模型未返回用量），达到上限 "
            f"{status['unknown_cost_limit']} 笔：预算可能被严重低估，"
            "已拒绝继续执行。请先在成本页核对，或给本线配置模型单价"
            "使成本可换算后再运行")
    if status["budget_reached"]:
        # 实际花费达上限才停线；仅因并发预留占满时只拒绝本次，
        # 其他任务结束后可再跑，不误停整线
        if status["spent_today_cny"] >= status["budget_daily_cny"]:
            store.stop_line(line_id, reason="budget")
        log_event(store, line_id, "budget_gate_blocked",
                  input_summary=f"今日已知累计 {status['spent_today_cny']} 元"
                                f"（含预留 {status['reserved_today_cny']} 元），"
                                f"已达日预算 {status['budget_daily_cny']} 元，拒绝执行并自动停线")
        raise BudgetExceeded(
            f"今日已知成本 {status['spent_today_cny']} 元"
            f"（含执行中预留 {status['reserved_today_cny']} 元）已达日预算 "
            f"{status['budget_daily_cny']} 元，线已自动停线")
    return status


def list_costs(store, line_id, limit=200):
    store.require_line(line_id)
    with store.connect_line(line_id) as conn:
        rows = conn.execute(
            "SELECT id,amount_cny,description,task_id,date,created_at,"
            "cost_known,usage_json,model,entry_kind FROM costs "
            "ORDER BY created_at DESC,id DESC LIMIT ?",
            (int(limit),)).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["cost_known"] = bool(d["cost_known"])
        if not d["cost_known"]:
            d["amount_cny"] = None  # unknown 如实显示，不冒充 0
        try:
            d["usage"] = json.loads(d.pop("usage_json") or "null")
        except ValueError:
            d["usage"] = None
        items.append(d)
    status = budget_status(store, line_id)
    return {"costs": items, "items": items, **status}
