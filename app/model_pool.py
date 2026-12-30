"""模型池 / 免费优先路由。

合规边界（硬规则）：
- 只收录官方免费层/赠送额度信息，附官方注册入口与核实日期；
- 绝不搜集/使用泄露的他人 Key，绝不批量注册薅羊毛绕风控；
  免费 Key 必须用户自己注册后填入本机软件。
- 敏感任务只走主力（allow_sensitive 的条目）；免费层默认不碰敏感内容，
  界面明示数据风险（部分免费层会记录提示词用于改进产品）。
路由：按优先级（数字小先用）依次尝试；额度耗尽（本地记账达上限）、
限速 429、余额不足 402、鉴权失败 401/403、服务端 5xx、超时/网络错误
自动切换下一家直至主力，任务不中断；每次切换记事件日志。
v1.5.7 模型自动调配：填 Key 后自动 GET {base}/models 拉取该服务商
可用模型并缓存（失败如实报错，不编造列表）；自动调配默认开，按任务
类型（简单/复杂/代码/文档/视频）+ 成本/免费额度/限速启发式在池内
选模型（简单便宜快、复杂强模型、代码选代码模型）；敏感只主力为硬
规则，自动调配也绝不把敏感任务派给免费/备用；失败自动切换备用
模型与主力；可手动锁定模型（锁定后不自动换，失败仍切换并说明）；
每次实际使用的模型与调配理由记事件日志与 last_dispatch，界面可见。
用量为本地记账估算（官方限额以各平台控制台为准）。
Key 只存本机 data/model_pool.json（0600），公开视图只给掩码。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import date
from pathlib import Path

from . import security as security_mod
from .errors import ValidationError

VERIFIED_DATE = "2026-12-29"

# 免费额度清单：国内易注册优先。额度/限速为核实日官方页面口径，
# 平台随时调整，以注册后控制台显示为准；未逐项核实的明确标注。
FREE_CATALOG = [
    {
        "key": "amd_radeon", "name": "AMD Radeon Cloud · Token Factory",
        "region": "国内",
        "register_url": "https://developer.amd.com.cn/radeon/tokenfactory",
        "steps": ["登录 developer.amd.com.cn（已有账号直接登录），进 Token Factory 页",
                  "新账号先到「积分与用量」兑换任意额度积分一次，否则不能创建 API 密钥",
                  "在「您的 API 密钥」卡片点显示/复制，拿到 rc- 开头的 Key，填到本页下方"],
        "quota": "免费基础档约 1.0 pts/天（按模型费率折算 Token，如 DeepSeek-V4-Flash 约数百万 Token/天），北京时间 00:00 重置；开积分兑换档当天扣 1 积分、额度翻倍（以控制台显示为准）",
        "validity": "每日重置；官方定位试用/开发服务，非生产 SLA，模型名单会变动",
        "rate_limit": "约 20 次/分钟（兑换档 30 次/分钟），超限 429 软件自动切换",
        "data_policy": "国内站；免费试用服务，敏感内容不要走；禁止转售/代理访问",
        "base_url": "https://developer.amd.com.cn/radeon/api/v1",
        "model": "DeepSeek-V4-Flash",
        "suitable": "DeepSeek/Qwen/GLM 等托管模型跑非敏感任务；模型名以 GET /v1/models 为准",
        "verified": True,
    },
    {
        "key": "zhipu", "name": "智谱 AI 开放平台（GLM）", "region": "国内",
        "register_url": "https://bigmodel.cn",
        "steps": ["打开 bigmodel.cn，手机号注册/登录",
                  "个人中心 → API Keys → 创建标准 API Key（注意选「标准 API」类型）",
                  "复制 Key，填到本页下方「添加免费/备用 API」，服务商选智谱"],
        "quota": "GLM-4.7-Flash、GLM-4-Flash-250414 等 Flash 模型在官方定价页标「免费」，长期可用、只限流不限总量；新用户资源包以控制台「额度中心」显示为准",
        "validity": "免费模型长期（官方下线会公告）；资源包有有效期，以控制台为准",
        "rate_limit": "免费模型并发/限速较紧，连发易 429，软件会自动切换下一家",
        "data_policy": "国内平台；免费层数据政策以平台协议为准，敏感内容不要走免费层",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4.7-flash",
        "suitable": "中文写作、整理、翻译等日常非敏感任务",
        "verified": True,
    },
    {
        "key": "siliconflow", "name": "硅基流动 SiliconFlow", "region": "国内",
        "register_url": "https://cloud.siliconflow.cn",
        "steps": ["打开 cloud.siliconflow.cn，手机号注册",
                  "完成实名认证（未实名无法调用，连免费模型也不行）",
                  "活动中心领取实名代金券；API 密钥页创建 Key，填到本页下方"],
        "quota": "部分模型定价页标「免费」（如 Qwen3-8B 等小模型，以定价页免费标签为准）；实名认证送 16 元通用代金券（活动至 2026-12-31，券 180 天有效）",
        "validity": "免费模型以定价页为准；代金券领取后 180 天",
        "rate_limit": "免费模型固定限流（按账户算，多建 Key 不增加额度）",
        "data_policy": "国内平台；免费额度用完可能自动转付费，请在控制台开启用量保护/用完即停类设置",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen3-8B",
        "suitable": "小模型跑批量整理、分类、摘要",
        "verified": True,
    },
    {
        "key": "bailian", "name": "阿里云百炼（通义千问）", "region": "国内",
        "register_url": "https://bailian.console.aliyun.com",
        "steps": ["注册/登录阿里云账号并完成实名认证",
                  "进入百炼控制台，地域切到「华北2（北京）」，首次开通服务（新人额度自动到账）",
                  "API-KEY 管理创建 sk 开头的通用 Key（不要用 sk-sp 的 Token Plan 密钥，不抵免费额度），填到本页下方"],
        "quota": "新人免费额度：70+ 模型各 100 万 Token（合计 7000 万+），仅华北2（北京）地域实时推理抵扣",
        "validity": "开通后 90 天，到期失效不补发",
        "rate_limit": "按模型限流，以控制台为准；单模型额度用完该模型停止免费",
        "data_policy": "国内平台；额度用完后按量付费，注意控制台账单提醒",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-flash",
        "suitable": "千问系列跑中文内容、研究整理；模型名以控制台模型广场为准",
        "verified": True,
    },
    {
        "key": "volcengine", "name": "火山方舟（豆包）", "region": "国内",
        "register_url": "https://console.volcengine.com/ark",
        "steps": ["打开火山引擎控制台，手机号注册并完成实名认证",
                  "进入火山方舟 → 开通管理，开通模型并开启「安心体验模式」（只消耗免费额度、用完即停）",
                  "创建 API Key 与推理接入点，把 Key 和接入点 ID/模型名填到本页下方"],
        "quota": "新用户每个模型 50 万 Token 免费推理额度（安心体验模式，默认关闭需手动开启）",
        "validity": "以控制台开通管理显示为准（常见口径 30 天）",
        "rate_limit": "按模型限流，以控制台为准",
        "data_policy": "国内平台；不开安心体验时额度用完会自动转按量付费，务必先开",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "",
        "suitable": "豆包模型跑中文任务；模型名填控制台的模型名或接入点 ID",
        "verified": True,
    },
    {
        "key": "baidu_qianfan", "name": "百度千帆（文心 ERNIE）", "region": "国内",
        "register_url": "https://cloud.baidu.com/product/wenxinworkshop",
        "steps": ["注册/登录百度智能云并完成实名认证",
                  "进入千帆大模型平台，开通模型服务",
                  "创建 API Key，填到本页下方（模型名以控制台为准）"],
        "quota": "ERNIE-Speed / Lite 等模型有免费口径（本清单未逐项核实当前额度，注册后以控制台计费页为准）",
        "validity": "以控制台为准",
        "rate_limit": "以控制台为准",
        "data_policy": "国内平台；敏感内容不要走免费层",
        "base_url": "https://qianfan.baidubce.com/v2",
        "model": "",
        "suitable": "中文轻量任务备选",
        "verified": False,
    },
    {
        "key": "openrouter", "name": "OpenRouter（免费模型路由）", "region": "海外",
        "register_url": "https://openrouter.ai",
        "steps": ["打开 openrouter.ai 注册账号（邮箱/Google/GitHub）",
                  "Keys 页创建 API Key",
                  "填到本页下方，模型名用 openrouter/free（自动选免费模型）或某个 :free 结尾的模型"],
        "quota": ":free 免费模型 20 次/分钟、50 次/天；累计充值满 $10 后免费模型升为 1000 次/天",
        "validity": "长期免费层，模型名单经常变动",
        "rate_limit": "20 次/分钟；失败请求也可能计数",
        "data_policy": "海外平台，免费模型由各提供商服务，可能记录提示词；只跑非敏感任务",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openrouter/free",
        "suitable": "非敏感的英文/通用任务、试不同开源模型",
        "verified": True,
    },
    {
        "key": "groq", "name": "Groq（极速推理免费层）", "region": "海外",
        "register_url": "https://console.groq.com",
        "steps": ["打开 console.groq.com 注册账号（免绑卡）",
                  "API Keys 页创建 Key",
                  "填到本页下方，模型名如 openai/gpt-oss-120b"],
        "quota": "免费计划：主力文本模型 10 次/分钟、100 次/天、20 万 Token/天（2026-12 官方限速页口径，额度曾下调）",
        "validity": "长期免费层，限额以控制台 Limits 页为准",
        "rate_limit": "10 次/分钟、100 次/天、8K Token/分钟（按组织计）",
        "data_policy": "海外平台；只跑非敏感任务",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
        "suitable": "速度快的非敏感整理/分类任务",
        "verified": True,
    },
    {
        "key": "gemini", "name": "Google Gemini API（AI Studio）", "region": "海外",
        "register_url": "https://aistudio.google.com/apikey",
        "steps": ["打开 aistudio.google.com，用 Google 账号登录",
                  "Get API key → 创建 Key（免费层免绑卡）",
                  "填到本页下方，模型名以 AI Studio 显示的免费模型为准"],
        "quota": "免费层按模型给 RPM/RPD（如 Flash-Lite 类约 15 次/分钟、500 次/天，Gemma 类更高；以 AI Studio 限速页为准）",
        "validity": "长期免费层，限额经常调整",
        "rate_limit": "按项目计（多建 Key 不增加额度），每日太平洋时间午夜重置",
        "data_policy": "重要：免费层内容会被 Google 用于改进产品、可能人工审阅，绝不跑敏感内容",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "",
        "suitable": "非敏感的长文本整理、翻译",
        "verified": True,
    },
]

MAIN_HINT = {
    "name": "主力 API 建议：DeepSeek 官方",
    "register_url": "https://platform.deepseek.com",
    "note": "DeepSeek 官方未公布注册赠送额度（网上「送 500 万 Token」无官方出处），"
            "需实名后小额充值；闲时半价。主力负责敏感任务与免费额度耗尽后的兜底。",
    "base_url": "https://api.deepseek.com", "model": "deepseek-flash",
}

_SWITCH_STATUS = {401, 402, 403, 404, 408, 409, 425, 429, 500, 502, 503, 504}
_lock = threading.Lock()


def _pool_path(data_root) -> Path:
    return Path(data_root) / "model_pool.json"


_DEFAULT_SETTINGS = {"allow_free_business": False,
                     "allow_free_tasks": False,
                     # v1.5.7：模型自动调配默认开
                     "auto_dispatch": True}


def _load(data_root) -> dict:
    path = _pool_path(data_root)
    empty = {"entries": [], "usage": {}, "events": [],
             "settings": dict(_DEFAULT_SETTINGS),
             "last_dispatch": None}
    if not path.is_file():
        return empty
    # 损坏 JSON 隔离备份（.corrupt-*）后按空池处理，不覆盖原文件
    data = security_mod.load_json_file(path, None)
    if not isinstance(data, dict):
        return empty
    data.setdefault("entries", [])
    data.setdefault("usage", {})
    data.setdefault("events", [])
    data.setdefault("last_dispatch", None)
    if not isinstance(data.get("settings"), dict):
        data["settings"] = {}
    for key, value in _DEFAULT_SETTINGS.items():
        data["settings"].setdefault(key, value)
    if not isinstance(data["entries"], list):
        data["entries"] = []
    return data


def _save(data_root, data: dict) -> None:
    security_mod.atomic_write_json(_pool_path(data_root), data)


def _safe_int(value, default):
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError("优先级/额度上限必须是数字") from None


def _safe_price(value, fallback=0):
    """单价（元/百万 token）：有限非负；未填沿用旧值，免费层记 0。"""
    if value is None or value == "":
        try:
            return max(0.0, float(fallback or 0))
        except (TypeError, ValueError):
            return 0.0
    try:
        price = float(value)
    except (TypeError, ValueError):
        raise ValidationError("模型单价必须是数字（元/百万 token）") from None
    import math
    if not math.isfinite(price) or price < 0 or price > 100000:
        raise ValidationError("模型单价必须是 0 到 100000 之间的有限数字")
    return price


def _mask(key: str) -> str:
    key = str(key or "")
    return (key[:3] + "…" + key[-2:]) if len(key) > 6 else ("已填" if key else "")


def _today() -> str:
    return date.today().isoformat()


def _usage_today(data: dict, entry_id: str) -> dict:
    u = data["usage"].get(entry_id) or {}
    if u.get("date") != _today():
        return {"date": _today(), "requests": 0, "tokens": 0, "cost_cny": 0.0}
    return u



_CONNECTIVITY_LABELS = {
    "not_saved": "未保存 Key",
    "saved_untested": "已保存，未检测",
    "checking": "正在检测",
    "ok": "已保存，检测通过",
    "failed": "已保存，检测失败",
    "expired": "检测已过期",
}


def connectivity_of(entry: dict) -> dict:
    """条目连通性状态（v1.7.1）：明确区分已保存未检测/失败/通过。

    旧版条目没有 connectivity 字段：若模型列表已拉取且包含配置
    模型，视为检测通过证据；否则如实标已保存未检测，不再让向导
    误报“尚无一条线配置模型”。
    """
    if not entry.get("api_key"):
        status, detail, checked_at = "not_saved", "尚未保存 API Key", ""
    else:
        conn = entry.get("connectivity") or {}
        status = str(conn.get("status") or "")
        detail = str(conn.get("detail") or "")
        checked_at = str(conn.get("checked_at") or "")
        if status not in _CONNECTIVITY_LABELS:
            cache = entry.get("models_cache") or {}
            ids = [m.get("id") for m in (cache.get("models") or [])
                   if isinstance(m, dict)]
            if entry.get("model") in ids and cache.get("fetched_at"):
                status, checked_at = "ok", cache["fetched_at"]
                detail = (f"模型列表已拉取（{len(ids)} 个）且包含配置模型 "
                          f"{entry.get('model', '')}")
            elif cache.get("error"):
                status = "failed"
                detail = cache["error"]
                checked_at = cache.get("last_attempt_at", "")
            else:
                status = "saved_untested"
                detail = "API 已保存到模型池，尚未做连通性检测"
        if status == "ok" and checked_at:
            try:
                from datetime import datetime, timedelta
                when = datetime.fromisoformat(checked_at)
                if datetime.now() - when > timedelta(hours=24):
                    status = "expired"
                    detail = "连通性检测已超过 24 小时，请一键重新检测"
            except ValueError:
                pass
    return {"status": status, "label": _CONNECTIVITY_LABELS[status],
            "detail": detail, "checked_at": checked_at}


def get_entry_internal(data_root, entry_id: str) -> dict:
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        return dict(entry)


def record_connectivity(data_root, entry_id: str, ok: bool,
                        detail: str, model: str = None) -> dict:
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        if model:
            entry["model"] = model
        entry["connectivity"] = {
            "status": "ok" if ok else "failed",
            "detail": str(detail or "")[:500],
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "model": entry.get("model", ""),
            "base_url": entry.get("base_url", ""),
        }
        if ok:
            entry["last_error"] = ""
        _record(data, entry, "models" if ok else "failed",
                ("连通性检测通过：" if ok else "连通性检测失败：")
                + str(detail or "")[:300])
        _save(data_root, data)
    return public_pool(data_root)


def connectivity_summary(data_root) -> dict:
    """向导用汇总：通过 > 未检测/过期 > 失败，附一键检测目标。"""
    pool = public_pool(data_root)
    entries = [e for e in pool["entries"]
               if e.get("enabled", True) and e.get("has_api_key")]
    for wanted in ("ok", "saved_untested", "expired", "failed"):
        hit = next((e for e in entries
                    if e.get("connectivity_status") == wanted), None)
        if hit:
            return {"status": wanted, "entry_id": hit["id"],
                    "entry_name": hit.get("name", ""),
                    "kind": hit.get("kind", ""),
                    "model": hit.get("model", ""),
                    "detail": hit.get("connectivity_detail", ""),
                    "checked_at": hit.get("connectivity_checked_at", ""),
                    "entries": entries}
    return {"status": "not_saved", "entry_id": "", "entry_name": "",
            "kind": "", "model": "", "detail": "", "checked_at": "",
            "entries": entries}


def public_pool(data_root) -> dict:
    with _lock:
        data = _load(data_root)
    entries = []
    for e in sorted(data["entries"], key=lambda x: x.get("priority", 100)):
        u = _usage_today(data, e["id"])
        entries.append({
            "id": e["id"], "name": e.get("name", ""),
            "provider_key": e.get("provider_key", ""),
            "kind": e.get("kind", "free"),
            "base_url": e.get("base_url", ""), "model": e.get("model", ""),
            "priority": e.get("priority", 100),
            "enabled": bool(e.get("enabled", True)),
            "allow_sensitive": bool(e.get("allow_sensitive", False)),
            "daily_request_cap": int(e.get("daily_request_cap") or 0),
            "daily_token_cap": int(e.get("daily_token_cap") or 0),
            "has_api_key": bool(e.get("api_key")),
            "allow_local": bool(e.get("allow_local")),
            "api_key_masked": _mask(e.get("api_key", "")),
            "usage_today": u,
            "remaining_requests_est": (
                max(0, int(e.get("daily_request_cap") or 0) - u["requests"])
                if e.get("daily_request_cap") else None),
            "last_error": e.get("last_error", ""),
            "last_used_at": e.get("last_used_at", ""),
            # v1.5.7 自动调配：锁定模型 + 可用模型缓存（公开视图）
            "locked_model": e.get("locked_model", "") or "",
            "available_models": [
                {"id": m.get("id", ""),
                 "owned_by": m.get("owned_by", ""),
                 "chat_capable": _chat_capable(m.get("id", ""))}
                for m in ((e.get("models_cache") or {}).get("models")
                          or []) if isinstance(m, dict) and m.get("id")],
            "price_input_cny_per_m": float(
                e.get("price_input_cny_per_m") or 0),
            "price_output_cny_per_m": float(
                e.get("price_output_cny_per_m") or 0),
            "models_count": len(
                (e.get("models_cache") or {}).get("models") or []),
            "models_fetched_at": (e.get("models_cache") or {}).get(
                "fetched_at", ""),
            "models_error": (e.get("models_cache") or {}).get(
                "error", ""),
            **{f"connectivity_{k}": v for k, v in
               connectivity_of(e).items()},
        })
    filled = {e.get("provider_key") for e in data["entries"] if e.get("api_key")}
    catalog = []
    for item in FREE_CATALOG:
        row = dict(item)
        row["verified_date"] = VERIFIED_DATE
        row["status"] = "已填 Key" if item["key"] in filled else "未注册"
        catalog.append(row)
    return {"catalog": catalog, "main_hint": MAIN_HINT, "entries": entries,
            "events": list(reversed(data["events"][-30:])),
            "settings": data["settings"],
            "last_dispatch": data.get("last_dispatch"),
            "note": "免费额度为核实日官方口径，以各平台控制台为准；"
                    "用量为本机记账估算。敏感任务只走主力。"
                    "自动调配按任务类型在可用模型里选（简单便宜快、"
                    "复杂强模型），可锁定模型或关闭自动调配。"}


def save_entry(data_root, body: dict) -> dict:
    if not isinstance(body, dict):
        raise ValidationError("模型池条目必须是对象")
    name = str(body.get("name") or "").strip()
    base_url = str(body.get("base_url") or "").strip().rstrip("/")
    model = str(body.get("model") or "").strip()
    kind = str(body.get("kind") or "free").strip()
    if kind not in ("free", "main", "backup"):
        raise ValidationError("kind 只能是 free/main/backup")
    if not name:
        raise ValidationError("名称必填")
    allow_local = body.get("allow_local", False)
    if not isinstance(allow_local, bool):
        raise ValidationError("allow_local 必须是 true/false")
    # 统一 SSRF 校验（保存时语法+IP字面量；发请求前全量 DNS 校验）。
    # 本机回环 http 视为本地模型自动放行并记录 allow_local。
    from urllib.parse import urlparse
    host = (urlparse(base_url).hostname or "").lower()
    if host in security_mod.LOOPBACK_HOSTS:
        allow_local = True
    check = security_mod.validate_model_url(
        base_url, allow_local=allow_local, resolve=False)
    if not check["ok"]:
        raise ValidationError(check["detail"])
    if not model:
        raise ValidationError("模型名必填（以服务商控制台为准）")
    with _lock:
        data = _load(data_root)
        entry_id = str(body.get("id") or "").strip()
        existing = next((e for e in data["entries"] if e["id"] == entry_id),
                        None)
        if entry_id and existing is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        api_key = str(body.get("api_key") or "").strip()
        if existing is None:
            if not api_key:
                raise ValidationError("API Key 必填（你自己在服务商官网注册后填入）")
            existing = {"id": uuid.uuid4().hex[:12]}
            data["entries"].append(existing)
        elif security_mod.origin_changed(existing.get("base_url", ""),
                                         base_url) \
                and existing.get("api_key") and not api_key:
            # Key 绑定 origin：改 host 必须重新输入 Key，
            # 防已保存 Key 被静默发往新服务商
            raise ValidationError(
                "base_url 的主机已变更：为防止已保存的 API Key 被发往"
                "新地址，必须重新输入 API Key 后再保存")
        _old_conn_tuple = (existing.get("base_url", ""),
                           existing.get("model", ""),
                           existing.get("api_key", ""),
                           bool(existing.get("allow_local")))
        origin_changed = bool(existing.get("base_url")) and \
            security_mod.origin_changed(existing.get("base_url", ""),
                                        base_url)
        if origin_changed:
            # 换了服务商主机：旧可用模型缓存作废，须重新拉取
            existing["models_cache"] = {}
        existing.update({
            "name": name, "base_url": base_url, "model": model, "kind": kind,
            "provider_key": str(body.get("provider_key") or "").strip(),
            "allow_local": allow_local,
            "priority": _safe_int(body.get("priority"),
                                  999 if kind == "main" else 50),
            "enabled": bool(body.get("enabled", True)),
            # 硬规则：敏感任务只走主力，免费/备用永远不可（忽略勾选）
            "allow_sensitive": kind == "main",
            "daily_request_cap": max(0, _safe_int(body.get("daily_request_cap"), 0)),
            "daily_token_cap": max(0, _safe_int(body.get("daily_token_cap"), 0)),
            "price_input_cny_per_m": _safe_price(
                body.get("price_input_cny_per_m"),
                existing.get("price_input_cny_per_m")),
            "price_output_cny_per_m": _safe_price(
                body.get("price_output_cny_per_m"),
                existing.get("price_output_cny_per_m")),
        })
        if "locked_model" in body:
            locked = body.get("locked_model")
            if locked is not None and not isinstance(locked, str):
                raise ValidationError("locked_model 必须是字符串")
            existing["locked_model"] = (locked or "").strip()[:200]
        if api_key:
            existing["api_key"] = api_key
        if _old_conn_tuple != (existing.get("base_url", ""),
                               existing.get("model", ""),
                               existing.get("api_key", ""),
                               bool(existing.get("allow_local"))):
            existing["connectivity"] = {
                "status": "saved_untested",
                "detail": "API 已保存到模型池，尚未做连通性检测",
                "checked_at": "", "model": existing.get("model", ""),
                "base_url": existing.get("base_url", "")}
        _save(data_root, data)
    return public_pool(data_root)


def delete_entry(data_root, entry_id: str) -> dict:
    with _lock:
        data = _load(data_root)
        if not any(e["id"] == entry_id for e in data["entries"]):
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        data["entries"] = [e for e in data["entries"] if e["id"] != entry_id]
        _save(data_root, data)
    return public_pool(data_root)


def save_settings(data_root, body: dict) -> dict:
    with _lock:
        data = _load(data_root)
        for key in ("allow_free_business", "allow_free_tasks",
                    "auto_dispatch"):
            if key in body:
                if not isinstance(body[key], bool):
                    raise ValidationError(f"{key} 必须是 true/false")
                data["settings"][key] = body[key]
        _save(data_root, data)
    return public_pool(data_root)


def _eligible(data: dict, sensitive: bool) -> list:
    rows = [e for e in data["entries"]
            if e.get("enabled", True) and e.get("api_key")
            and e.get("base_url") and e.get("model")]
    if sensitive:
        rows = [e for e in rows if e.get("kind") == "main"]
    return sorted(rows, key=lambda x: x.get("priority", 100))


def _quota_exhausted(data: dict, entry: dict) -> str:
    u = _usage_today(data, entry["id"])
    cap_r = int(entry.get("daily_request_cap") or 0)
    cap_t = int(entry.get("daily_token_cap") or 0)
    if cap_r and u["requests"] >= cap_r:
        return f"今日请求已达本地上限 {cap_r} 次（估算）"
    if cap_t and u["tokens"] >= cap_t:
        return f"今日 Token 已达本地上限 {cap_t}（估算）"
    return ""


# ---------- v1.5.7 模型列表拉取 + 自动调配 ----------

CATEGORY_LABELS = {"simple": "简单任务", "complex": "复杂任务",
                   "code": "代码任务", "document": "文档任务",
                   "video": "视频任务", "general": "通用任务"}

_CATEGORY_KEYWORDS = {
    "code": ("代码", "编程", "程序", "调试", "bug", "脚本开发", "软件开发",
             "前端", "后端", "数据库", "sql", "爬虫", "单片机", "固件",
             "plc", "python", "java", "接口开发", "自动化脚本", "源码"),
    "video": ("视频", "剪辑", "字幕", "配音", "短视频", "分镜", "动画",
              "直播", "口播", "片头"),
    "document": ("文档", "报告", "方案书", "投标", "标书", "合同", "论文",
                 "ppt", "汇报", "说明书", "手册", "报价单", "申请书",
                 "总结报告", "可行性"),
}
_COMPLEX_KEYWORDS = ("分析", "研究", "策略", "规划", "架构", "复杂", "推理",
                     "评估", "决策", "深度", "全面", "多步骤", "跨部门",
                     "优化方案", "竞品", "市场调研", "岗位生成", "白话优化")
_SIMPLE_KEYWORDS = ("翻译", "摘要", "分类", "润色", "改写", "提取", "格式化",
                    "简单", "快速", "一句话", "连通性测试", "整理名单",
                    "就绪")
# 非对话模型（嵌入/语音/图像等）不参与聊天调配，但仍在列表里展示
# 非对话模型标记：文档解析/语音/图像/视频/音乐/嵌入/重排等专用模型
# 绝不能被当聊天模型调配（AMD Token Factory 等目录里 MinerU、
# OmniVoice、PaddleOCR、CosyVoice 等与对话模型混排，旧标记漏检）。
_NON_CHAT_MARKERS = (
    "embedding", "embed", "rerank", "whisper", "tts", "asr", "stt",
    "dall-e", "stable-diffusion", "flux", "moderation", "text-to-image",
    "image-gen", "sora", "veo", "mineru", "omnivoice", "cosyvoice",
    "paddleocr", "ocr", "docling", "marker-pdf", "speech", "voice",
    "audio", "music", "suno", "udio", "kling", "runway", "pika",
    "midjourney", "imagen", "ideogram", "recraft", "seedream",
    "seedance", "wan2", "hunyuan-video", "cogvideo", "mochi",
    "text2image", "text-to-video", "text-to-speech", "speech-to-text",
    "transcribe", "diarization", "vad", "bgm", "sound", "foley",
    "inpaint", "upscale", "background-removal", "segment-anything",
    "grounding-dino", "yolo", "detr", "clip-vit", "siglip",
    "bge-", "gte-", "jina-embed", "voyage-", "cohere-embed",
    "-image", "image-", "video-", "-video", "painting", "draw-",
)


_SENSITIVE_KEYWORDS = (
    "客户名单", "客户资料", "合同", "报价", "投标", "标书", "财务",
    "发票", "税号", "银行", "账号", "密码", "密钥", "api key", "apikey",
    "身份证", "手机号", "薪资", "工资", "人事档案", "商业秘密",
    "未公开", "内部资料", "公司文件", "采购价格", "成本价", "利润",
    "回款", "应收", "应付", "账本", "台账", "客户", "供应商价格",
)


def task_sensitive(text: str = "", explicit=None) -> dict:
    """敏感按任务判定（v1.7.0）：显式标记优先；未标记时按任务文本
    关键词保守判定（命中客户/合同/财务/密钥等即敏感，只走主力）。
    返回 {sensitive, reason}，理由界面可见，不搞全局一刀切。"""
    if explicit is True:
        return {"sensitive": True, "reason": "任务已标记敏感，只走主力"}
    if explicit is False:
        return {"sensitive": False,
                "reason": "任务已标记非敏感，可走免费层"}
    low = str(text or "").lower()
    hits = [k for k in _SENSITIVE_KEYWORDS if k in low]
    if hits:
        return {"sensitive": True,
                "reason": "任务含敏感词「" + "、".join(hits[:3])
                          + "」，按敏感处理只走主力"}
    return {"sensitive": False, "reason": "未检出敏感内容，可走免费层"}


def classify_task(text: str = "", hint: str = None) -> dict:
    """按任务文本启发式分类：类别 + 复杂度（纯本地规则，如实标注）。"""
    text = str(text or "")
    low = text.lower()
    hits = {cat: sum(1 for kw in kws if kw in low)
            for cat, kws in _CATEGORY_KEYWORDS.items()}
    domain = max(hits, key=lambda c: hits[c]) if max(hits.values()) else ""
    complex_hits = sum(1 for kw in _COMPLEX_KEYWORDS if kw in low)
    simple_hits = sum(1 for kw in _SIMPLE_KEYWORDS if kw in low)
    if complex_hits or len(text) > 500:
        complexity = "complex"
    elif domain:
        # 代码/文档/视频任务不因文本短就按简单任务选便宜模型
        complexity = "normal"
    elif simple_hits or len(text) < 60:
        complexity = "simple"
    else:
        complexity = "normal"
    if hint in CATEGORY_LABELS:
        category = hint
    elif domain:
        category = domain
    elif complexity == "complex":
        category = "complex"
    elif complexity == "simple":
        category = "simple"
    else:
        category = "general"
    if category == "complex":
        complexity = "complex"
    if category == "simple" and complexity == "normal":
        complexity = "simple"
    return {"category": category, "complexity": complexity,
            "label": CATEGORY_LABELS[category]}


def _model_size_b(model_id: str):
    import re
    sizes = [float(x) for x in
             re.findall(r"(\d+(?:\.\d+)?)\s*b\b", model_id.lower())]
    return max(sizes) if sizes else None


def score_model(model_id: str, category: str, complexity: str):
    """模型名启发式打分（无官方能力数据时按命名惯例估算，如实标注）。

    返回 (分数, 标签列表)。简单任务偏好 flash/lite/mini 等便宜快模型，
    复杂任务偏好 max/pro/大参数/推理模型，代码偏好 coder，视频偏好
    视觉模型，文档偏好强模型与长上下文。
    """
    low = str(model_id or "").lower()
    size = _model_size_b(low)
    fast = any(k in low for k in ("flash", "lite", "mini", "nano", "small",
                                  "turbo", "air", "fast", "instant",
                                  "haiku", "speed")) or \
        (size is not None and size <= 14)
    strong = any(k in low for k in ("max", "ultra", "opus", "reasoner",
                                    "thinking", "gpt-5", "o3", "o4",
                                    "kimi-k2", "glm-4.6", "glm-5",
                                    "deepseek-r1", "-r1")) or \
        (size is not None and size >= 70) or \
        ("pro" in low and not fast)
    coder = any(k in low for k in ("coder", "code", "codestral",
                                   "starcoder", "devstral"))
    vision = any(k in low for k in ("-vl", "vision", "omni", "multimodal",
                                    "gpt-4o", "gemini"))
    long_ctx = any(k in low for k in ("long", "128k", "256k", "1m",
                                      "kimi", "moonshot"))
    score, tags = 0.0, []
    if complexity == "simple" or category == "simple":
        if fast:
            score += 40
            tags.append("快速便宜")
        if strong:
            score -= 15
            tags.append("强模型留给复杂任务")
    elif complexity == "complex" or category == "complex":
        if strong:
            score += 45
            tags.append("强模型")
        if fast:
            score -= 20
            tags.append("轻量模型不优先")
        if size is not None and size >= 32:
            score += 15
            tags.append(f"大参数约{int(size)}B")
    else:
        if fast:
            score += 15
            tags.append("快速便宜")
        if strong:
            score += 10
            tags.append("强模型")
    if category == "code":
        if coder:
            score += 50
            tags.append("代码专用")
        elif strong:
            score += 20
            tags.append("强模型写代码")
    elif category == "video":
        if vision:
            score += 40
            tags.append("视觉/多模态")
        if strong:
            score += 15
            tags.append("强模型做脚本策划")
    elif category == "document":
        if long_ctx:
            score += 25
            tags.append("长上下文")
        if strong:
            score += 20
            tags.append("强模型写文档")
    if ":free" in low or low.endswith("/free") or "free" in low:
        score += 10
        tags.append("免费模型")
    return score, tags


def _chat_capable(model_id: str) -> bool:
    low = str(model_id or "").lower()
    if not low:
        return False
    # omni 是多模态对话（如 Qwen-Omni）不能误杀；OmniVoice 是语音合成
    if "omnivoice" in low:
        return False
    return not any(k in low for k in _NON_CHAT_MARKERS)


def non_chat_models(models) -> list:
    """列表展示用：标出被过滤的非对话模型（界面如实说明不参与调配）。"""
    return [m for m in (models or []) if not _chat_capable(
        m.get("id") if isinstance(m, dict) else m)]


def parse_models_payload(body) -> list:
    """解析 OpenAI 兼容 GET /models 返回（data/models/裸列表都认）。"""
    items = []
    if isinstance(body, dict):
        for key in ("data", "models", "result"):
            if isinstance(body.get(key), list):
                items = body[key]
                break
    elif isinstance(body, list):
        items = body
    models, seen = [], set()
    for item in items[:500]:
        if isinstance(item, str):
            model_id, owned_by, created = item.strip(), "", None
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("name")
                           or item.get("model") or "").strip()
            owned_by = str(item.get("owned_by") or item.get("owner")
                           or "")[:80]
            created = item.get("created")
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id[:200], "owned_by": owned_by,
                       "created": created if isinstance(
                           created, (int, float)) else None})
    return models


def _models_url(base_url: str) -> str:
    url = str(base_url or "").rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[:-len("/chat/completions")]
    if url.endswith("/models"):
        return url
    return url + "/models"


def _default_models_transport(entry: dict, url: str):
    check = security_mod.validate_model_url(
        entry["base_url"], allow_local=bool(entry.get("allow_local")))
    if not check["ok"]:
        raise ConnectionError(check["detail"])
    request = urllib.request.Request(
        url, method="GET",
        headers={"Accept": "application/json",
                 "Authorization": f"Bearer {entry['api_key']}",
                 "User-Agent": "smart-office-agent/1.5"})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=20) as resp:
            return resp.status, json.loads(
                resp.read(2 * 1024 * 1024).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read(65536).decode("utf-8", "replace"))
        except Exception:
            body = {}
        return e.code, body
    except (urllib.error.URLError, TimeoutError, OSError,
            ValueError) as e:
        raise ConnectionError(type(e).__name__) from None


def fetch_models(data_root, entry_id: str, transport=None) -> dict:
    """拉取某条目服务商可用模型列表并缓存；失败如实报错不编造。

    transport(entry, url) -> (status, body)，测试可注入。
    """
    transport = transport or _default_models_transport
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        snapshot = dict(entry)
    if not snapshot.get("api_key"):
        raise ValidationError("该条目还没填 API Key，无法拉取模型列表")
    url = _models_url(snapshot.get("base_url", ""))
    error = ""
    models = []
    try:
        status, body = transport(snapshot, url)
    except ConnectionError as e:
        status, body = 0, {}
        error = f"拉取模型列表网络错误/超时（{e}），请检查地址与网络后重试"
    if not error:
        if status != 200:
            hint = {401: "Key 无效或无权限", 403: "Key 无效或无权限",
                    404: "该服务商可能不支持 GET /models 接口",
                    429: "限速，稍后再刷新"}.get(status, "")
            error = (f"拉取模型列表失败：HTTP {status}"
                     + (f"（{hint}）" if hint else "")
                     + "。已保留原缓存（如有），不编造列表。")
        else:
            models = parse_models_payload(body)
            if not models:
                error = ("服务商返回了空模型列表，已保留原缓存（如有）；"
                         "请确认 Key 权限与接口地址。")
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        cache = entry.get("models_cache") or {}
        if error:
            cache["error"] = error
            cache["last_attempt_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            entry["models_cache"] = cache
            _record(data, entry, "failed", error)
            _save(data_root, data)
            raise ValidationError(error)
        entry["models_cache"] = {
            "models": models,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "error": ""}
        _record(data, entry, "models",
                f"已自动拉取可用模型 {len(models)} 个（GET /models）")
        _save(data_root, data)
    pool = public_pool(data_root)
    pool["fetched_entry_id"] = entry_id
    pool["fetched_models_count"] = len(models)
    return pool


def set_locked_model(data_root, entry_id: str, locked_model) -> dict:
    """手动锁定/解锁某条目的模型（空字符串=解锁恢复自动调配）。"""
    if locked_model is not None and not isinstance(locked_model, str):
        raise ValidationError("locked_model 必须是字符串")
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry is None:
            raise ValidationError(f"模型池条目不存在：{entry_id}")
        entry["locked_model"] = (locked_model or "").strip()[:200]
        _record(data, entry, "models",
                f"已手动锁定模型 {entry['locked_model']}，不自动更换"
                if entry["locked_model"] else "已解锁模型，恢复自动调配")
        _save(data_root, data)
    return public_pool(data_root)


_KIND_LABELS = {"free": "免费额度", "backup": "备用", "main": "主力"}


def _dispatch_attempts(data: dict, sensitive: bool, text: str = "",
                       category: str = None):
    """生成调配尝试顺序。返回 (attempts, skipped, classification)。

    硬规则：sensitive 时只含主力条目，自动调配/锁定都不能绕过。
    锁定条目排最前且只用锁定模型；失败后仍可切换到后续尝试。
    """
    cls = classify_task(text, hint=category)
    auto = bool(data["settings"].get("auto_dispatch", True))
    attempts, skipped = [], []
    eligible = []
    for entry in _eligible(data, sensitive):
        exhausted = _quota_exhausted(data, entry)
        if exhausted:
            skipped.append({"from": entry.get("name", ""),
                            "model": entry.get("locked_model")
                            or entry.get("model", ""),
                            "reason": f"额度耗尽跳过：{exhausted}"})
        else:
            eligible.append(entry)

    def make(entry, model, reason, score=0.0):
        return {"id": entry["id"], "name": entry.get("name", ""),
                "kind": entry.get("kind", "free"),
                "base_url": entry["base_url"], "model": model,
                "api_key": entry["api_key"],
                "allow_local": bool(entry.get("allow_local")),
                "reason": reason, "score": round(score, 2),
                "category": cls["category"],
                "category_label": cls["label"],
                "complexity": cls["complexity"],
                "locked": bool(entry.get("locked_model")),
                "auto_dispatch": auto, "_entry": entry}

    sensitive_note = "敏感任务只走主力（硬规则）；" if sensitive else ""
    # 非对话模型硬过滤：条目配置模型/锁定模型若是非对话专用模型
    # （MinerU/OmniVoice 等），绝不进入尝试链；有缓存对话模型时
    # 自动改用缓存里的对话模型，没有则跳过该条目并说明。
    filtered = []
    for entry in eligible:
        configured = entry.get("locked_model") or entry["model"]
        if _chat_capable(configured):
            filtered.append(entry)
            continue
        cached_chat = [m["id"] for m in
                       ((entry.get("models_cache") or {}).get("models")
                        or []) if isinstance(m, dict)
                       and _chat_capable(m.get("id"))]
        if cached_chat and not entry.get("locked_model"):
            clone = dict(entry)
            clone["model"] = cached_chat[0]
            filtered.append(clone)
            skipped.append({
                "from": entry.get("name", ""), "model": configured,
                "reason": f"配置模型 {configured} 是非对话专用模型"
                          f"（文档/语音/图像类），已自动改用对话模型 "
                          f"{cached_chat[0]}"})
        else:
            skipped.append({
                "from": entry.get("name", ""), "model": configured,
                "reason": f"配置模型 {configured} 是非对话专用模型"
                          "（文档/语音/图像类），不能当聊天模型用，"
                          "已跳过；请在模型池改成对话模型或刷新列表"})
    eligible = filtered
    if not auto:
        tier_rank = {"free": 0, "backup": 1, "main": 2}
        eligible = sorted(
            eligible,
            key=lambda e: (tier_rank.get(e.get("kind", "free"), 1),
                           int(e.get("priority", 100))))
        for entry in eligible:
            model = entry.get("locked_model") or entry["model"]
            reason = (f"{sensitive_note}自动调配已关闭，按优先级使用"
                      + (f"锁定模型 {model}" if entry.get("locked_model")
                         else f"配置模型 {model}"))
            attempts.append(make(entry, model, reason))
        return attempts, skipped, cls

    locked_entries = [e for e in eligible if e.get("locked_model")]
    for entry in locked_entries:
        attempts.append(make(
            entry, entry["locked_model"],
            f"{sensitive_note}{cls['label']}：已手动锁定模型 "
            f"{entry['locked_model']}（{_KIND_LABELS.get(entry.get('kind'), '')}"
            f"「{entry.get('name', '')}」），不自动更换；"
            "失败仍自动切换备用并说明", score=999))
    scored = []
    for entry in eligible:
        if entry.get("locked_model"):
            continue
        cached = [m["id"] for m in
                  ((entry.get("models_cache") or {}).get("models") or [])
                  if isinstance(m, dict) and _chat_capable(m.get("id"))]
        model_ids = list(dict.fromkeys(
            [entry["model"]] + [m for m in cached
                                if m != entry["model"]]))
        kind = entry.get("kind", "free")
        if cls["complexity"] == "complex" or cls["category"] in (
                "code", "document", "video"):
            kind_bonus = 0  # 分层硬排，分数只决定层内顺序
        else:
            kind_bonus = 0  # 分层硬排，分数只决定层内顺序
        usage = _usage_today(data, entry["id"])
        quota_penalty = 0.0
        cap = int(entry.get("daily_request_cap") or 0)
        if cap and usage["requests"] >= cap * 0.8:
            quota_penalty = 10.0  # 免费额度将耗尽：降权，留给更需要的任务
        error_penalty = 5.0 if entry.get("last_error") else 0.0
        for model_id in model_ids:
            score, tags = score_model(model_id, cls["category"],
                                      cls["complexity"])
            total = (score + kind_bonus - quota_penalty - error_penalty
                     - min(int(entry.get("priority", 100)), 1000) / 200.0
                     + (3.0 if model_id == entry["model"] else 0.0))
            reason = (f"{sensitive_note}{cls['label']}：自动调配选"
                      f"{_KIND_LABELS.get(kind, '')}「{entry.get('name', '')}」"
                      f"模型 {model_id}"
                      + (f"（{'、'.join(tags)}）" if tags else "（通用模型）")
                      + ("；免费优先省主力额度" if kind == "free"
                         and cls["complexity"] != "complex" else "")
                      + ("；额度将耗尽已降权" if quota_penalty else ""))
            scored.append(make(entry, model_id, reason, score=total))
    # 免费硬分层（v1.7.0）：尝试顺序按层级硬排——免费层全部尝试
    # 在前，其次备用，最后主力兜底。旧版只是给免费加分，复杂任务
    # 强主力模型分数更高时会先花主力额度，违背免费优先承诺。
    # 层内按分数排序；锁定条目是用户显式指定，仍排最前并说明。
    tier_rank = {"free": 0, "backup": 1, "main": 2}
    scored.sort(key=lambda a: (tier_rank.get(a["kind"], 1), -a["score"]))
    # 每家最多 3 个尝试（首选+同家备用），总数上限 12；
    # 先保证每家至少一个（失败能换家），再补同家备用，顺序保持分层。
    selected, per_entry = [], {}
    for attempt in scored:
        if attempt["id"] not in per_entry:
            selected.append(attempt)
            per_entry[attempt["id"]] = 1
    for attempt in scored:
        if len(selected) >= 12:
            break
        if attempt in selected or per_entry.get(attempt["id"], 0) >= 3:
            continue
        selected.append(attempt)
        per_entry[attempt["id"]] = per_entry.get(attempt["id"], 0) + 1
    selected.sort(key=lambda a: (tier_rank.get(a["kind"], 1),
                                 -a["score"]))
    # 失败切换顺序：首选 → 同服务商备用 → 同层其它家 → 下一层/主力
    if selected:
        first = selected[0]
        same_entry = [a for a in selected[1:] if a["id"] == first["id"]]
        others = [a for a in selected[1:] if a["id"] != first["id"]]
        selected = [first] + same_entry + others
    attempts.extend(selected)
    return attempts, skipped, cls


def dispatch_plan(data_root, sensitive: bool = False, text: str = "",
                  category: str = None) -> dict:
    """调配预览（不含 Key）：界面/测试查看将选哪个模型及理由。"""
    with _lock:
        data = _load(data_root)
        attempts, skipped, cls = _dispatch_attempts(
            data, sensitive, text, category)
    return {"category": cls["category"], "category_label": cls["label"],
            "complexity": cls["complexity"],
            "auto_dispatch": bool(
                data["settings"].get("auto_dispatch", True)),
            "sensitive": sensitive,
            "attempts": [{k: v for k, v in a.items()
                          if k not in ("api_key", "_entry")}
                         for a in attempts],
            "skipped": skipped}


def _note_dispatch(data: dict, attempt: dict, purpose: str,
                   switches: list, sensitive: bool) -> dict:
    info = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "purpose": str(purpose or "")[:80],
            "category": attempt.get("category", ""),
            "category_label": attempt.get("category_label", ""),
            "entry_name": attempt.get("name", ""),
            "kind": attempt.get("kind", ""),
            "model": attempt.get("model", ""),
            "reason": attempt.get("reason", ""),
            "locked": bool(attempt.get("locked")),
            "auto_dispatch": bool(attempt.get("auto_dispatch", True)),
            "sensitive": bool(sensitive),
            "switches": switches}
    data["last_dispatch"] = info
    return info


def select_entry(data_root, sensitive: bool = False, purpose: str = "",
                 task_text: str = "", category: str = None):
    """给 DeerFlow 执行选当前应走的条目+模型（自动调配，敏感只主力）。"""
    with _lock:
        data = _load(data_root)
        attempts, _skipped, _cls = _dispatch_attempts(
            data, sensitive, task_text or purpose, category)
        if not attempts:
            return None
        first = attempts[0]
        return {k: v for k, v in first.items() if k != "_entry"}


def _default_transport(entry: dict, payload: dict):
    # 发 Key 前全量 SSRF 校验（DNS 解析后判定，含 fake-IP 放行规则）
    check = security_mod.validate_model_url(
        entry["base_url"], allow_local=bool(entry.get("allow_local")))
    if not check["ok"]:
        raise ConnectionError(check["detail"])
    url = entry["base_url"].rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "Authorization": f"Bearer {entry['api_key']}",
                 "User-Agent": "smart-office-agent/1.1"})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=30) as resp:
            return resp.status, json.loads(resp.read(2 * 1024 * 1024)
                                           .decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read(65536).decode("utf-8", "replace"))
        except Exception:
            body = {}
        return e.code, body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ConnectionError(type(e).__name__) from None


def compute_cost_cny(entry: dict, input_tokens: int = 0,
                     output_tokens: int = 0, total_tokens: int = 0):
    """按条目单价折算成本（元）。免费层恒 0；未填单价返回 None
    （如实未知，不编造）；只有 total 时按输入单价保守折算。"""
    if (entry or {}).get("kind") == "free":
        return 0.0
    pin = float((entry or {}).get("price_input_cny_per_m") or 0)
    pout = float((entry or {}).get("price_output_cny_per_m") or 0)
    if not pin and not pout:
        return None
    if input_tokens or output_tokens:
        return round((input_tokens * pin + output_tokens * pout) / 1e6, 6)
    if total_tokens:
        return round(total_tokens * (pin or pout) / 1e6, 6)
    return 0.0


def _record(data: dict, entry: dict, event: str, detail: str,
            tokens: int = 0, input_tokens: int = 0,
            output_tokens: int = 0) -> float:
    """记账：请求数/token/成本。返回本次成本（未知为 0 并标注）。"""
    data["events"].append({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "entry": entry.get("name", ""), "kind": entry.get("kind", ""),
        "event": event, "detail": detail[:320]})
    data["events"] = data["events"][-200:]
    cost = 0.0
    if event == "used":
        u = _usage_today(data, entry["id"])
        u["requests"] += 1
        total = int(tokens or 0) or int(input_tokens or 0) + int(
            output_tokens or 0)
        u["tokens"] += total
        u["input_tokens"] = int(u.get("input_tokens") or 0) + int(
            input_tokens or 0)
        u["output_tokens"] = int(u.get("output_tokens") or 0) + int(
            output_tokens or 0)
        computed = compute_cost_cny(entry, int(input_tokens or 0),
                                    int(output_tokens or 0), total)
        if computed is None:
            u["cost_unknown_requests"] = int(
                u.get("cost_unknown_requests") or 0) + 1
        else:
            cost = computed
            u["cost_cny"] = round(float(u.get("cost_cny") or 0) + cost, 6)
        data["usage"][entry["id"]] = u
        entry["last_used_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry["last_error"] = ""
    elif event in ("switch", "failed"):
        entry["last_error"] = detail[:200]
    return cost


def call_chat(data_root, messages, sensitive: bool = False,
              purpose: str = "", transport=None, task_text: str = "",
              category: str = None) -> dict:
    """自动调配调用：按任务类型选模型，耗尽/限速/报错自动切换备用
    模型与主力，任务不中断；敏感只走主力（硬规则）。"""
    transport = transport or _default_transport
    text = task_text or purpose
    if not text and messages:
        last = messages[-1] if isinstance(messages, list) else {}
        if isinstance(last, dict) and isinstance(last.get("content"), str):
            text = last["content"][:1000]
    with _lock:
        data = _load(data_root)
        attempts, skipped, _cls = _dispatch_attempts(
            data, sensitive, text, category)
        if not attempts:
            raise ValidationError(
                "模型池没有可用条目" +
                ("（敏感任务只走主力，请先填主力 API）" if sensitive
                 else "（请先在模型池填免费或主力 API）"))
        switches = []
        for skip in skipped:
            entry = next((e for e in data["entries"]
                          if e.get("name") == skip["from"]), None)
            if entry:
                _record(data, entry, "switch", skip["reason"])
            switches.append(skip)
        last_error = ""
        for idx, attempt in enumerate(attempts):
            entry = attempt["_entry"]
            # transport 收到条目副本，model 为本次调配选中的模型
            call_entry = {**entry, "model": attempt["model"]}
            payload = {"model": attempt["model"], "temperature": 0.2,
                       "messages": messages}
            try:
                status, body = transport(call_entry, payload)
            except ConnectionError as e:
                status, body = 0, {"error": str(e)}
            if status == 200:
                try:
                    content = str(body["choices"][0]["message"]["content"])
                except (KeyError, IndexError, TypeError):
                    status, body = 502, {"error": "响应格式异常"}
                else:
                    usage = body.get("usage") or {}
                    in_tok = int(usage.get("prompt_tokens")
                                 or usage.get("input_tokens") or 0)
                    out_tok = int(usage.get("completion_tokens")
                                  or usage.get("output_tokens") or 0)
                    tokens = int(usage.get("total_tokens") or 0) or (
                        in_tok + out_tok)
                    cost_cny = _record(data, entry, "used",
                            f"{purpose or '模型调用'} 成功 · 模型 "
                            f"{attempt['model']} · {attempt['reason']}"
                            + (f"（已切换 {len(switches)} 次）"
                               if switches else ""),
                            tokens=tokens, input_tokens=in_tok,
                            output_tokens=out_tok)
                    info = _note_dispatch(data, attempt, purpose,
                                          switches, sensitive)
                    _save(data_root, data)
                    return {"content": content, "entry_id": entry["id"],
                            "entry_name": entry.get("name", ""),
                            "kind": entry.get("kind", ""),
                            "model": attempt["model"],
                            "category": attempt["category"],
                            "category_label": attempt["category_label"],
                            "dispatch_reason": attempt["reason"],
                            "locked": attempt["locked"],
                            "auto_dispatch": attempt["auto_dispatch"],
                            "dispatch": info,
                            "switches": switches, "tokens": tokens,
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "cost_cny": cost_cny,
                            "cost_known": compute_cost_cny(
                                entry, in_tok, out_tok, tokens) is not None}
            # 400 多为模型名配置错误：同服务商还有备用模型时切换模型，
            # 否则停下如实报错，不掩盖配置问题（原有规则）
            same_entry_next = any(
                a["id"] == attempt["id"] for a in attempts[idx + 1:])
            if status and status not in _SWITCH_STATUS \
                    and not (status == 400 and same_entry_next):
                _record(data, entry, "failed",
                        f"模型 {attempt['model']} 返回 HTTP {status}"
                        "（配置类错误，不切换以免掩盖问题）")
                _save(data_root, data)
                raise ValidationError(
                    f"{entry.get('name', '')} 模型 {attempt['model']} "
                    f"返回 HTTP {status}，多为模型名/参数配置错误，"
                    "已停止切换，请检查该条目配置或刷新可用模型列表。")
            # 失败尝试也计数（多数平台失败请求计入限额，本地上限不低估）
            u = _usage_today(data, entry["id"])
            u["requests"] += 1
            data["usage"][entry["id"]] = u
            reason = (f"HTTP {status}" if status else "网络错误/超时")
            if status == 429:
                reason = "限速 429"
            elif status == 402:
                reason = "余额/额度不足 402"
            elif status in (401, 403):
                reason = f"Key 无效或无权限 {status}"
            elif status == 404:
                reason = "模型不存在 404"
            elif status == 400:
                reason = "模型配置错误 400"
            locked_note = ("（已锁定模型失败，按规则切换备用并说明）"
                           if attempt["locked"] else "")
            last_error = (f"{entry.get('name', '')} 模型 "
                          f"{attempt['model']}：{reason}")
            nxt = attempts[idx + 1] if idx + 1 < len(attempts) else None
            _record(data, entry, "switch",
                    f"模型 {attempt['model']} {reason}{locked_note}，"
                    + (f"自动切换到「{nxt['name']}」模型 {nxt['model']}"
                       if nxt else "无更多备用"))
            switches.append({"from": entry.get("name", ""),
                             "model": attempt["model"],
                             "reason": reason + locked_note})
        _save(data_root, data)
        raise ValidationError(
            f"模型池全部不可用（已依次尝试 {len(attempts)} 个模型，"
            f"最后错误：{last_error}）。请检查 Key/额度后重试。")


def candidates(data_root, sensitive: bool = False, purpose: str = "",
               task_text: str = "", category: str = None) -> list:
    """执行路径调配尝试链（自动调配；敏感只主力），含 Key 仅供内部用。

    每项含本次选中的 model 与调配 reason，失败时按序切换备用模型/主力。
    """
    with _lock:
        data = _load(data_root)
        attempts, _skipped, _cls = _dispatch_attempts(
            data, sensitive, task_text or purpose, category)
        return [{k: v for k, v in a.items() if k != "_entry"}
                for a in attempts]


def record_external(data_root, entry_id: str, event: str, detail: str,
                    tokens: int = 0, model: str = "", reason: str = "",
                    input_tokens: int = 0, output_tokens: int = 0,
                    category: str = "", category_label: str = "",
                    purpose: str = "", switches=None,
                    sensitive: bool = False, locked: bool = False,
                    auto_dispatch: bool = True) -> None:
    """DeerFlow 执行路径的用量/切换记账，并记录实际模型与调配理由。"""
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry:
            full = detail
            if model and model not in full:
                full += f" · 模型 {model}"
            if reason and event == "used":
                full += f" · {reason}"
            _record(data, entry, event, full, tokens=tokens,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens)
            if event == "used" and model:
                _note_dispatch(data, {
                    "name": entry.get("name", ""),
                    "kind": entry.get("kind", ""), "model": model,
                    "reason": reason, "category": category,
                    "category_label": category_label,
                    "locked": locked, "auto_dispatch": auto_dispatch},
                    purpose, switches or [], sensitive)
            _save(data_root, data)
