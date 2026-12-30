"""发票台账校验引擎：真实确定性计算，非模拟、非智能体执行。

输入票据记录列表，校验：
- 重复发票号（第二次及以后出现标记，疑似重复入账）
- 税率缺失（无法勾稽，需客户确认）
- 金额勾稽：qty * unit * (1 + tax_rate) 与票面 total 对比，容差 0.01 元
- 小计勾稽（若提供 subtotal）：qty * unit 与 subtotal 对比，容差 0.01 元

输出台账 CSV、异常清单 CSV；环境能用 openpyxl 时同时产出 XLSX
（异常行标黄）。openpyxl 不可用时只产 CSV 并在结果中如实标注
xlsx_available=False——这是格式能力差异，CSV 内容完整，不是功能降级。
"""
from __future__ import annotations

import csv
import math
import os
import unicodedata
from datetime import date as _date
from pathlib import Path

TOLERANCE = 0.01

# 内置 8 张样品票据（结构与异常参考
# ~/workspace/proactivity/2026-12-29-morning/样品-发票台账.csv）：
# INV-1001 重复、INV-1005 税率缺失、INV-1007 应为 140.45 票面 150.00。
SAMPLE_RECORDS = [
    {"date": "2026-12-02", "vendor": "晨光文具店", "invoice_no": "INV-1001",
     "item": "A4打印纸", "qty": 10, "unit": 28.0, "subtotal": 280.0,
     "tax_rate": 0.13, "total": 316.4},
    {"date": "2026-12-03", "vendor": "云途快递", "invoice_no": "INV-1002",
     "item": "快递费", "qty": 1, "unit": 86.0, "subtotal": 86.0,
     "tax_rate": 0.06, "total": 91.16},
    {"date": "2026-12-05", "vendor": "晨光文具店", "invoice_no": "INV-1001",
     "item": "A4打印纸", "qty": 10, "unit": 28.0, "subtotal": 280.0,
     "tax_rate": 0.13, "total": 316.4},
    {"date": "2026-12-07", "vendor": "蓝海办公", "invoice_no": "INV-1004",
     "item": "墨盒", "qty": 4, "unit": 145.0, "subtotal": 580.0,
     "tax_rate": 0.13, "total": 655.4},
    {"date": "2026-12-09", "vendor": "蓝海办公", "invoice_no": "INV-1005",
     "item": "文件夹", "qty": 50, "unit": 6.8, "subtotal": 340.0,
     "tax_rate": None, "total": 340.0},
    {"date": "2026-12-11", "vendor": "星野咖啡", "invoice_no": "INV-1006",
     "item": "会议茶歇", "qty": 1, "unit": 420.0, "subtotal": 420.0,
     "tax_rate": 0.06, "total": 445.2},
    {"date": "2026-12-12", "vendor": "云途快递", "invoice_no": "INV-1007",
     "item": "快递费", "qty": 1, "unit": 132.5, "subtotal": 132.5,
     "tax_rate": 0.06, "total": 150.0},
    {"date": "2026-12-15", "vendor": "恒信软件", "invoice_no": "INV-1008",
     "item": "软件订阅", "qty": 1, "unit": 999.0, "subtotal": 999.0,
     "tax_rate": 0.06, "total": 1058.94},
]

LEDGER_FIELDS = ["date", "vendor", "invoice_no", "item", "qty", "unit",
                 "subtotal", "tax_rate", "total", "expected_total", "flag"]


LEDGER_HEADERS = ["日期", "供应商", "发票号", "项目", "数量", "单价", "小计",
                  "税率", "票面金额", "勾稽应付金额", "异常说明"]
ANOMALY_HEADERS = ["行号", "发票号", "异常类型", "详情"]
ANOMALY_LABELS = {
    "duplicate_invoice_no": "发票号重复",
    "missing_invoice_no": "发票号缺失",
    "missing_tax_rate": "税率缺失",
    "invalid_tax_rate": "税率不合法",
    "amount_mismatch": "金额不勾稽",
    "subtotal_mismatch": "小计不勾稽",
    "missing_amount_field": "金额字段缺失",
    "invalid_number": "数值不合法（NaN/Inf/非数字）",
    "negative_amount": "负数金额/数量",
    "invalid_date": "日期不合法",
}


def _num(value):
    """转 float；空/None/无法解析/NaN/Inf/布尔返回 None（由调用方判异常）。"""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _is_invalid_number(value):
    """提供了值但不是有限数字（NaN/Inf/'nan'/'inf'/非数字字符串）。"""
    if value is None or value == "":
        return False
    return _num(value) is None


def _normalize_invoice_no(no):
    # 全半角归一 + 大写 + 去空格，防 INV-1001 / inv-1001 / ＩＮＶ-1001 漏检
    return unicodedata.normalize("NFKC", str(no)).strip().upper().replace(" ", "")


def validate_records(records):
    """校验票据记录，返回 {rows, anomalies, summary}。空列表拒绝。"""
    if not isinstance(records, list):
        raise ValueError("票据记录必须是列表")
    if not records:
        raise ValueError("票据记录为空：真实任务必须提供真实 records，"
                         "样品只能经样品入口运行")
    rows = []
    anomalies = []
    seen_invoice_no = {}
    for idx, rec in enumerate(records, start=1):
        if not isinstance(rec, dict):
            raise ValueError(f"第 {idx} 条票据记录不是对象")
        row = {
            "date": rec.get("date", ""),
            "vendor": rec.get("vendor", ""),
            "invoice_no": str(rec.get("invoice_no", "") or "").strip(),
            "item": rec.get("item", ""),
            "qty": _num(rec.get("qty")),
            "unit": _num(rec.get("unit")),
            "subtotal": _num(rec.get("subtotal")),
            "tax_rate": _num(rec.get("tax_rate")),
            "total": _num(rec.get("total")),
            "expected_total": None,
            "flag": "",
            "anomalies": [],
        }
        flags = []

        def add(atype, detail):
            row["anomalies"].append(atype)
            flags.append(detail)
            anomalies.append({"row": idx, "invoice_no": row["invoice_no"],
                              "type": atype,
                              "type_label": ANOMALY_LABELS.get(atype, atype),
                              "detail": detail})

        # NaN/Inf/非数字：明确判异常，绝不冒充正常行
        for field, label in (("qty", "数量"), ("unit", "单价"),
                             ("subtotal", "小计"), ("tax_rate", "税率"),
                             ("total", "票面金额")):
            if _is_invalid_number(rec.get(field)):
                add("invalid_number",
                    f"{label}不是有限数字（{rec.get(field)!r}），需客户确认")

        # 日期合法性
        raw_date = str(rec.get("date", "") or "").strip()
        if raw_date:
            try:
                _date.fromisoformat(raw_date[:10])
            except ValueError:
                add("invalid_date", f"日期不合法：{raw_date}")

        # 重复发票号（归一后比较）
        no = _normalize_invoice_no(row["invoice_no"])
        if not no:
            add("missing_invoice_no", "发票号缺失，需客户确认")
        elif no in seen_invoice_no:
            add("duplicate_invoice_no",
                f"发票号重复（与第 {seen_invoice_no[no]} 行相同），疑似重复入账")
        else:
            seen_invoice_no[no] = idx

        qty, unit, tax, total = row["qty"], row["unit"], row["tax_rate"], row["total"]
        for value, label in ((qty, "数量"), (unit, "单价"), (total, "票面金额")):
            if value is not None and value < 0:
                add("negative_amount", f"{label}为负数（{value}），需客户确认")
        if tax is not None and (tax < 0 or tax > 1):
            add("invalid_tax_rate",
                f"税率不合法（{tax}）：应填小数如 0.13 表示 13%，需客户确认")
        if qty is None or unit is None or total is None:
            if not any(a == "invalid_number" for a in row["anomalies"]):
                add("missing_amount_field", "数量/单价/票面金额缺失或无法解析，无法勾稽")
        else:
            computed_subtotal = round(qty * unit, 2)
            if row["subtotal"] is None:
                row["subtotal"] = computed_subtotal
            elif abs(computed_subtotal - row["subtotal"]) > TOLERANCE:
                add("subtotal_mismatch",
                    f"小计不勾稽：数量×单价应为{computed_subtotal:.2f}，"
                    f"票面小计{row['subtotal']:.2f}")
            if tax is None:
                if not _is_invalid_number(rec.get("tax_rate")):
                    add("missing_tax_rate", "税率缺失，需客户确认")
            elif tax < 0 or tax > 1:
                pass  # 已在上方标记 invalid_tax_rate
            else:
                expected = round(qty * unit * (1 + tax), 2)
                row["expected_total"] = expected
                if abs(expected - total) > TOLERANCE:
                    add("amount_mismatch",
                        f"金额不勾稽：应为{expected:.2f}，票面{total:.2f}")
        row["flag"] = "；".join(flags)
        rows.append(row)

    by_type = {}
    for a in anomalies:
        by_type[a["type"]] = by_type.get(a["type"], 0) + 1
    summary = {
        "total_records": len(rows),
        "anomaly_count": len(anomalies),
        "anomaly_rows": sum(1 for r in rows if r["anomalies"]),
        "clean_rows": sum(1 for r in rows if not r["anomalies"]),
        "by_type": by_type,
        "total_amount": round(sum(r["total"] or 0 for r in rows), 2),
        "expected_total_amount": round(
            sum(r["expected_total"] or 0 for r in rows), 2),
    }
    return {"rows": rows, "anomalies": anomalies, "summary": summary}


def _fmt(value):
    if value is None:
        return ""
    return value


def csv_safe(value):
    """CSV/XLSX 公式注入防护：危险前缀单元格加单引号转义。"""
    if isinstance(value, str):
        stripped = value.lstrip(" \t\r\n")
        if stripped[:1] in ("=", "+", "-", "@", "|", "%") or \
                value[:1] in ("\t", "\r"):
            return "'" + value
    return value


def _ledger_row_values(row):
    return [csv_safe(_fmt(row.get(k))) for k in LEDGER_FIELDS]


def _summary_row_values(summary):
    return ["合计", f"共 {summary['total_records']} 张，"
            f"异常 {summary['anomaly_count']} 项（{summary['anomaly_rows']} 行）",
            "", "", "", "", "", "",
            summary["total_amount"], summary["expected_total_amount"],
            "汇总行" if not summary["anomaly_count"] else
            f"汇总行：异常 {summary['anomaly_count']} 项待客户确认"]


def write_ledger(records, out_dir):
    """校验并落盘台账 CSV（中文表头+汇总行）+ 异常清单 CSV（+ 可用时 XLSX）。"""
    result = validate_records(records)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    csv_path = out / "invoice-ledger.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(LEDGER_HEADERS)
        for row in result["rows"]:
            writer.writerow(_ledger_row_values(row))
        writer.writerow(_summary_row_values(result["summary"]))

    anomalies_csv_path = out / "invoice-anomalies.csv"
    with open(anomalies_csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(ANOMALY_HEADERS)
        for a in result["anomalies"]:
            writer.writerow([a["row"], csv_safe(a["invoice_no"]),
                             a.get("type_label", a["type"]),
                             csv_safe(a["detail"])])

    xlsx_path = None
    xlsx_available = False
    xlsx_note = ""
    try:
        import openpyxl
        from openpyxl.styles import PatternFill
    except ImportError:
        xlsx_note = "当前环境无 openpyxl，未产出 XLSX；CSV 台账与异常清单完整。"
    else:
        xlsx_available = True
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "台账"
        ws.append(LEDGER_HEADERS)
        yellow = PatternFill(start_color="FFFF00", end_color="FFFF00",
                             fill_type="solid")
        for row in result["rows"]:
            ws.append(_ledger_row_values(row))
            if row["anomalies"]:
                for cell in ws[ws.max_row]:
                    cell.fill = yellow
        ws.append(_summary_row_values(result["summary"]))
        ws2 = wb.create_sheet("异常清单")
        ws2.append(ANOMALY_HEADERS)
        for a in result["anomalies"]:
            ws2.append([a["row"], csv_safe(a["invoice_no"]),
                        a.get("type_label", a["type"]), csv_safe(a["detail"])])
            for cell in ws2[ws2.max_row]:
                cell.fill = yellow
        xlsx_path = out / "invoice-ledger.xlsx"
        wb.save(xlsx_path)
        xlsx_note = "已产出 XLSX，异常行标黄。"

    artifacts = [str(p) for p in (csv_path, anomalies_csv_path, xlsx_path) if p]
    s = result["summary"]
    return {
        "engine": "local_invoice_validator",
        "csv_path": str(csv_path),
        "anomalies_csv_path": str(anomalies_csv_path),
        "xlsx_path": str(xlsx_path) if xlsx_path else None,
        "xlsx_available": xlsx_available,
        "xlsx_note": xlsx_note,
        "artifacts": artifacts,
        "artifact_paths": artifacts,
        "rows": result["rows"],
        "anomalies": result["anomalies"],
        "summary": result["summary"],
        "summary_text": (f"本地发票校验完成：共 {s['total_records']} 张，"
                         f"异常 {s['anomaly_count']} 项（{s['anomaly_rows']} 行），"
                         f"票面合计 {s['total_amount']:.2f} 元。"),
    }


def run_sample(out_dir):
    """用内置 8 张样品票据真实跑校验引擎（样品数据，计算本身是真实的）。
    样品只允许经样品入口显式触发，绝不替代真实任务数据。"""
    result = write_ledger([dict(r) for r in SAMPLE_RECORDS], out_dir)
    result["sample"] = True
    result["note"] = ("样品票据为内置示例数据；校验为本地确定性计算，"
                      "不依赖模型，不冒充智能体执行结果。")
    return result
