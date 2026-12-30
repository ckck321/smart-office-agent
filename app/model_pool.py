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


def _load(data_root) -> dict:
    path = _pool_path(data_root)
    empty = {"entries": [], "usage": {}, "events": [],
             "settings": {"allow_free_business": False,
                          "allow_free_tasks": False}}
    if not path.is_file():
        return empty
    # 损坏 JSON 隔离备份（.corrupt-*）后按空池处理，不覆盖原文件
    data = security_mod.load_json_file(path, None)
    if not isinstance(data, dict):
        return empty
    data.setdefault("entries", [])
    data.setdefault("usage", {})
    data.setdefault("events", [])
    data.setdefault("settings", {"allow_free_business": False,
                                 "allow_free_tasks": False})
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
            "note": "免费额度为核实日官方口径，以各平台控制台为准；"
                    "用量为本机记账估算。敏感任务只走主力。"}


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
        })
        if api_key:
            existing["api_key"] = api_key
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
        for key in ("allow_free_business", "allow_free_tasks"):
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


def select_entry(data_root, sensitive: bool = False):
    """给 DeerFlow 执行选当前应走的条目（免费优先，敏感只主力）。"""
    with _lock:
        data = _load(data_root)
        for entry in _eligible(data, sensitive):
            if not _quota_exhausted(data, entry):
                return {"id": entry["id"], "name": entry.get("name", ""),
                        "kind": entry.get("kind", "free"),
                        "base_url": entry["base_url"],
                        "model": entry["model"],
                        "allow_local": bool(entry.get("allow_local")),
                        "api_key": entry["api_key"]}
    return None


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


def _record(data: dict, entry: dict, event: str, detail: str,
            tokens: int = 0) -> None:
    data["events"].append({
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "entry": entry.get("name", ""), "kind": entry.get("kind", ""),
        "event": event, "detail": detail[:200]})
    data["events"] = data["events"][-200:]
    if event == "used":
        u = _usage_today(data, entry["id"])
        u["requests"] += 1
        u["tokens"] += int(tokens or 0)
        data["usage"][entry["id"]] = u
        entry["last_used_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry["last_error"] = ""
    elif event in ("switch", "failed"):
        entry["last_error"] = detail[:200]


def call_chat(data_root, messages, sensitive: bool = False,
              purpose: str = "", transport=None) -> dict:
    """免费优先调用；耗尽/限速/报错自动切换直至主力，任务不中断。"""
    transport = transport or _default_transport
    with _lock:
        data = _load(data_root)
        candidates = _eligible(data, sensitive)
        if not candidates:
            raise ValidationError(
                "模型池没有可用条目" +
                ("（敏感任务只走主力，请先填主力 API）" if sensitive
                 else "（请先在模型池填免费或主力 API）"))
        switches = []
        last_error = ""
        for entry in candidates:
            exhausted = _quota_exhausted(data, entry)
            if exhausted:
                _record(data, entry, "switch", f"额度耗尽跳过：{exhausted}")
                switches.append({"from": entry.get("name", ""),
                                 "reason": exhausted})
                continue
            payload = {"model": entry["model"], "temperature": 0.2,
                       "messages": messages}
            try:
                status, body = transport(entry, payload)
            except ConnectionError as e:
                status, body = 0, {"error": str(e)}
            if status == 200:
                try:
                    content = str(body["choices"][0]["message"]["content"])
                except (KeyError, IndexError, TypeError):
                    status, body = 502, {"error": "响应格式异常"}
                else:
                    usage = body.get("usage") or {}
                    tokens = int(usage.get("total_tokens") or 0)
                    _record(data, entry, "used",
                            f"{purpose or '模型调用'} 成功"
                            + (f"，已切换 {len(switches)} 次" if switches else ""),
                            tokens=tokens)
                    _save(data_root, data)
                    return {"content": content, "entry_id": entry["id"],
                            "entry_name": entry.get("name", ""),
                            "kind": entry.get("kind", ""),
                            "switches": switches, "tokens": tokens}
            if status and status not in _SWITCH_STATUS:
                _record(data, entry, "failed",
                        f"HTTP {status}（配置类错误，不切换以免掩盖问题）")
                _save(data_root, data)
                raise ValidationError(
                    f"{entry.get('name', '')} 返回 HTTP {status}，"
                    "多为模型名/参数配置错误，已停止切换，请检查该条目配置。")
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
            last_error = f"{entry.get('name', '')}：{reason}"
            _record(data, entry, "switch", f"{reason}，自动切换下一家")
            switches.append({"from": entry.get("name", ""), "reason": reason})
        _save(data_root, data)
        raise ValidationError(
            f"模型池全部不可用（已依次尝试 {len(candidates)} 家，"
            f"最后错误：{last_error}）。请检查 Key/额度后重试。")


def candidates(data_root, sensitive: bool = False) -> list:
    """执行路径候选条目（免费优先；敏感只主力），含 Key 仅供本机内部用。"""
    with _lock:
        data = _load(data_root)
        return [{"id": e["id"], "name": e.get("name", ""),
                 "kind": e.get("kind", "free"), "base_url": e["base_url"],
                 "model": e["model"], "api_key": e["api_key"],
                 "allow_local": bool(e.get("allow_local"))}
                for e in _eligible(data, sensitive)
                if not _quota_exhausted(data, e)]


def record_external(data_root, entry_id: str, event: str, detail: str,
                    tokens: int = 0) -> None:
    """DeerFlow 执行路径的用量/切换记账。"""
    with _lock:
        data = _load(data_root)
        entry = next((e for e in data["entries"] if e["id"] == entry_id),
                     None)
        if entry:
            _record(data, entry, event, detail, tokens=tokens)
            _save(data_root, data)
