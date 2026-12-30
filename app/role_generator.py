"""岗位自动生成：用户填业务内容，软件生成完整岗位方案。

两种方式，产出字段必须完整（名称/职责/不负责/输入/输出/交付物/工具/
权限边界/验收/汇报对象/形象配色），且明确标注生成方式：
- model：已配置且验证通过的模型做结构化生成，严格 JSON 校验通过才采用；
- deterministic：模型未配置/未就绪/生成校验未通过时，按用户填写的流程
  步骤确定性拆分（一步一岗 + 总控 + 审查），不假装是 AI 生成。
"""
from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import security as security_mod
from .errors import ValidationError
from .tasks import AVATAR_STYLES, normalize_avatar, normalize_boundary

MAX_ROLES = 12
_PALETTE = ["#2f5fd0", "#1d9e75", "#f08c2e", "#d6455b", "#7c5cd6",
            "#0e9bb5", "#c9a227", "#5b8c3e", "#b565a7", "#4a6fa5"]
_STYLES = ["headset", "glasses", "cap", "scarf", "bow", "visor", "bun",
           "spiky"]
_METADATA_HOSTS = {"metadata.google.internal", "metadata"}
_METADATA_IPS = {"169.254.169.254", "fd00:ec2::254", "100.100.100.200"}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _text(body, key, limit=4000):
    v = body.get(key, "")
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValidationError(f"{key} 必须是文本")
    return v.strip()[:limit]


def parse_business(body):
    if not isinstance(body, dict):
        raise ValidationError("请求体必须是对象")
    biz = {
        "name": _text(body, "name", 100),
        "goal": _text(body, "goal"),
        "description": _text(body, "description"),
        "process": _text(body, "process"),
        "inputs": _text(body, "inputs"),
        "channel": _text(body, "channel", 500),
        "budget_daily_cny": body.get("budget_daily_cny"),
        "forbidden": _text(body, "forbidden"),
        "acceptance": _text(body, "acceptance"),
        "line_id": body.get("line_id") or None,
        "deliverable": _text(body, "deliverable"),
        "audience": _text(body, "audience", 500),
        "success": _text(body, "success"),
        "process_steps": body.get("process_steps")
        if isinstance(body.get("process_steps"), list) else [],
        "acceptance_checks": body.get("acceptance_checks")
        if isinstance(body.get("acceptance_checks"), list) else [],
        "template_key": _text(body, "template_key", 60),
    }
    if biz["process_steps"] and not biz["process"]:
        biz["process"] = "\n".join(
            str(x).strip() for x in biz["process_steps"] if str(x).strip())
    if biz["acceptance_checks"] and not biz["acceptance"]:
        biz["acceptance"] = "；".join(
            str(x).strip() for x in biz["acceptance_checks"]
            if str(x).strip())
    if biz["deliverable"] and not biz["goal"]:
        biz["goal"] = biz["deliverable"]
    if not (biz["goal"] or biz["description"] or biz["process"]):
        raise ValidationError(
            "请至少填写业务目标、业务描述或流程步骤，软件才能自动生成岗位")
    return biz


def _split_steps(process, description):
    raw = process or ""
    steps = []
    for part in re.split(r"[\n；;]+", raw):
        part = part.strip(" \t-•·0123456789.、)）")
        # 箭头链：A -> B -> C / A→B→C
        for sub in re.split(r"\s*(?:->|→|=>)\s*", part):
            sub = sub.strip()
            if len(sub) >= 2:
                steps.append(sub)
    if not steps and description:
        # 从描述里按句号粗拆，取含动作的短句
        for part in re.split(r"[。！？\n]+", description):
            part = part.strip()
            if 4 <= len(part) <= 40:
                steps.append(part)
            if len(steps) >= 5:
                break
    return steps[:MAX_ROLES - 2]


def _infer_steps(biz):
    text = (biz["name"] + biz["goal"] + biz["description"]
            + biz["process"] + biz["channel"])
    if re.search(r"发票|票据|台账|OCR|ocr|报销|对账", text):
        return ["票据收集与识别", "台账整理与金额校验", "异常清单复核"]
    if re.search(r"电商|商品|文案|上架|店铺|详情页|标题", text):
        return ["商品信息整理", "标题与卖点文案制作", "详情页内容排版",
                "上架前合规检查"]
    if re.search(r"报告|调研|研究|资料|引用", text):
        return ["资料收集与来源核查", "报告提纲与初稿", "引用与结论校对"]
    if re.search(r"视频|剪辑|字幕|封面|短视频", text):
        return ["选题与脚本", "配音与剪辑合成", "字幕校对与封面", "成片审查与发布清单"]
    if re.search(r"会计|记账|财务报表|报税|税务申报|预算编制", text):
        return ["票据收集与凭证编制", "记账与报表编制", "对账与异常复核"]
    if re.search(r"采购|供应商|询价|比价|库存|到货验收", text):
        return ["需求确认与询价", "比价与供应商评估", "合同与到货验收"]
    if re.search(r"行政|公文|会议纪要|档案管理|日程安排", text):
        return ["公文与通知起草", "会议纪要与决议跟踪", "档案归档与台账"]
    if re.search(r"人事|招聘|简历|考勤|绩效|培训|劳动合同", text):
        return ["岗位需求与简历筛选", "面试与录用手续", "考勤绩效与培训跟踪"]
    if re.search(r"工程项目|施工|图纸会审|项目进度|安全检查|质量验收", text):
        return ["项目计划与进度跟踪", "图纸会审与施工方案", "安全质量检查与整改"]
    if re.search(r"法务|合同审查|合规|法律风险|法规", text):
        return ["合同与文件收集", "条款审查与风险分级", "合规清单与整改跟踪"]
    if re.search(r"销售|客户管理|crm|CRM|商机|报价跟进|回款|渠道|经销商|竞品|线索培育", text):
        return ["客户与线索整理分级", "报价跟进与商机推进", "合同回款与渠道跟踪"]
    if re.search(r"客服|答疑|售后|客户", text):
        return ["客户问题收集分类", "答疑与跟进记录", "常见问题沉淀"]
    return ["资料整理", "核心制作", "交付整理"]


def _step_role_name(step):
    name = re.sub(r"^(负责|进行|完成|处理|做|把|将)", "", step).strip()
    name = name[:10] if len(name) > 10 else name
    return name or "执行"


def _complete_role(role, index, biz, strict=False):
    """补齐并校验单个岗位的全部字段；缺交付物/验收直接报错。
    strict=True（模型生成）：字段必须为文本且限长，权限边界强制全需审批，
    prompt 由服务端按字段重建，绝不接受模型原文（防提示注入埋入）。"""
    if strict:
        for field in ("name", "role", "responsibility", "scope_out",
                      "inputs", "outputs", "deliverable", "acceptance",
                      "tools", "reports_to"):
            v = role.get(field)
            if v is not None and not isinstance(v, str):
                raise ValidationError(f"模型生成的岗位字段 {field} 必须是文本")
            if isinstance(v, str) and len(v) > 2000:
                raise ValidationError(f"模型生成的岗位字段 {field} 过长")
    name = str(role.get("name") or "").strip()[:100]
    if not name:
        raise ValidationError("生成的岗位缺少名称")
    deliverable = str(role.get("deliverable") or "").strip()
    acceptance = str(role.get("acceptance") or "").strip()
    if not deliverable or not acceptance:
        raise ValidationError(f"生成的岗位「{name}」缺少交付物或验收标准")
    key = str(role.get("role") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,60}", key or ""):
        key = f"role_{index + 1}"
    avatar_in = role.get("avatar") if isinstance(role.get("avatar"), dict) \
        else {}
    style = avatar_in.get("style") or _STYLES[index % len(_STYLES)]
    if style not in AVATAR_STYLES:
        style = _STYLES[index % len(_STYLES)]
    color = avatar_in.get("color") or _PALETTE[index % len(_PALETTE)]
    avatar = normalize_avatar({"style": style, "color": color})
    forbidden = biz.get("forbidden", "")
    scope_out = str(role.get("scope_out") or "").strip()
    if forbidden and forbidden not in scope_out:
        scope_out = (scope_out + "；" if scope_out else "") + \
            f"不能碰：{forbidden}"
    responsibility = str(role.get("responsibility") or "").strip() \
        or f"负责{name}相关工作"
    return {
        "role": key, "name": name, "responsibility": responsibility,
        "scope_out": scope_out or "不绕过审批发布/付款/外发/删除",
        "inputs": str(role.get("inputs") or biz.get("inputs") or "任务单").strip(),
        "outputs": str(role.get("outputs") or deliverable).strip(),
        "deliverable": deliverable, "acceptance": acceptance,
        "tools": str(role.get("tools") or "任务单、产物目录").strip(),
        "reports_to": str(role.get("reports_to") or "总控").strip()[:100],
        "boundary": ({"publish": True, "payment": True,
                      "send_external": True, "delete": True}
                     if strict else normalize_boundary(role.get("boundary"))),
        "avatar": avatar,
        "prompt": ("" if strict else str(role.get("prompt") or "").strip()) or (
            f"你是「{name}」岗位。{responsibility}。"
            f"不负责：{scope_out or '绕过审批的动作'}。"
            f"交付物：{deliverable}。验收标准：{acceptance}。"),
        "sort": index,
    }


def deterministic_roles(biz):
    # 有明确流程步骤按步骤拆；没写步骤时先按业务类型推断典型流程，
    # 最后才从描述短句拆，避免把整句描述截成岗位名
    steps = _split_steps(biz["process"], "")
    biz["_steps_source"] = "user"
    if not steps:
        inferred = _infer_steps(biz)
        generic = ["资料整理", "核心制作", "交付整理"]
        if inferred != generic:
            steps = inferred
            biz["_steps_source"] = "inferred"
        else:
            steps = _split_steps("", biz["description"]) or generic
            biz["_steps_source"] = "generic"
    acceptance = biz["acceptance"] or "交付物满足业务验收标准且可追溯"
    roles = [{
        "role": "controller", "name": "总控",
        "responsibility": f"拆解「{biz['name'] or '本业务'}」目标、按流程派单、"
                          "汇总回执、把控预算与审批",
        "scope_out": "不亲自做具体交付物；不绕过审批跨线/外发/删除",
        "inputs": biz["inputs"] or "业务目标、任务单",
        "outputs": "子任务单、汇总报告",
        "deliverable": "子任务单与汇总报告",
        "acceptance": "子任务齐全且回执可追溯；" + acceptance,
        "tools": "任务单、审批中心、预算与日志",
        "reports_to": "用户（老板）",
        "avatar": {"style": "commander", "color": _PALETTE[0]},
    }]
    prev_output = biz["inputs"] or "业务输入材料"
    for i, step in enumerate(steps):
        name = _step_role_name(step)
        output = f"{step}的阶段产物"
        roles.append({
            "role": f"step_{i + 1}", "name": name,
            "responsibility": f"负责流程步骤：{step}"
                              + (f"（渠道：{biz['channel']}）"
                                 if biz["channel"] else ""),
            "scope_out": "不做其他步骤的工作；不直接发布/付款/外发（走审批）",
            "inputs": prev_output, "outputs": output,
            "deliverable": output,
            "acceptance": f"「{step}」完成且产物可核查；" + acceptance,
            "tools": "任务单、产物目录" + (
                "、本地校验引擎" if re.search(r"校验|台账|对账", step)
                else ""),
            "reports_to": "总控",
            "avatar": {"style": _STYLES[i % len(_STYLES)],
                       "color": _PALETTE[(i + 1) % len(_PALETTE)]},
        })
        prev_output = output
    roles.append({
        "role": "review", "name": "审查",
        "responsibility": "独立审查各步骤产物质量、风险与合规，不合格打回并写明理由",
        "scope_out": "不替执行岗位改交付物；不放行样品冒充真实交付",
        "inputs": prev_output + "、验收标准",
        "outputs": "审查结论（通过/打回及理由）",
        "deliverable": "审查结论（通过/打回及理由）",
        "acceptance": "审查意见具体、可执行；最终交付满足：" + acceptance,
        "tools": "验收标准、异常清单、产物核对",
        "reports_to": "总控",
        "avatar": {"style": "inspector", "color": "#d6455b"},
    })
    return annotate_roles(
        [_complete_role(r, i, biz) for i, r in enumerate(roles)], biz)


def annotate_roles(roles, biz=None):
    """岗位建议理由：为什么这么设置（解决问题/缺了会怎样/上下游关系）。

    用户只说最终目的时，软件必须说明每个岗位存在的理由，而不是只给名单。
    理由由规则基于岗位职责/交付物/流程位置生成，如实标注非 AI 判断。
    """
    biz = biz or {}
    goal = biz.get("goal") or biz.get("deliverable") or "最终交付物"
    out = []
    for i, r in enumerate(roles or []):
        role = dict(r)
        name = role.get("name") or f"岗位{i+1}"
        key = role.get("role") or ""
        prev = roles[i-1].get("name") if i > 0 else "用户（老板）"
        nxt = roles[i+1].get("name") if i + 1 < len(roles) else "用户验收"
        if key == "controller" or name == "总控":
            problem = "把最终目的拆成可派单的子任务并汇总验收，避免各岗位各干各的"
            missing = "没人拆单汇总，岗位容易重复劳动或漏项，成本与审批失控"
        elif key == "review" or name == "审查":
            problem = "独立核对交付物与验收标准，制作者不验收自己"
            missing = "错误与合规风险直接交付到客户手里，返工成本最高"
        else:
            problem = (f"独立交付「{role.get('deliverable') or name}」"
                       f"这一阶段产物，让流程可分工、可核查")
            missing = (f"这一步没人专职负责，阶段产物无人验收，"
                       f"下游「{nxt}」只能等或返工，整条线容易跑偏")
        why = {
            "problem": problem,
            "if_missing": missing,
            "upstream": f"上游：{prev}（接收：{role.get('inputs') or '任务单'}）",
            "downstream": f"下游：{nxt}（交付：{role.get('deliverable') or ''}）",
            "goal_link": f"服务于最终目的：{goal}",
            "source_label": "规则生成理由（非 AI 判断），改名/改职责后请复核",
        }
        role["why"] = why
        role["why_text"] = (f"为什么设置「{name}」：{problem}。"
                            f"缺了会怎样：{missing}。"
                            f"{why['upstream']}；{why['downstream']}。")
        out.append(role)
    return out


def _validate_model_url(base_url, allow_local=False):
    """统一 SSRF 校验（与 check-model/模型池同一口径，含 fake-IP
    放行、IPv4-mapped 解包、私网/元数据拦截）。返回错误文本或 ''。"""
    check = security_mod.validate_model_url(
        base_url, allow_local=bool(allow_local))
    return "" if check["ok"] else check["detail"]


def model_roles(biz, model_config):
    """用已验证模型做结构化生成；任何失败抛 ValidationError 由上层兜底。"""
    base_url = str(model_config.get("base_url") or "").strip()
    api_key = str(model_config.get("api_key") or "")
    model = str(model_config.get("model") or "").strip()
    caller = model_config.get("_caller")
    err = _validate_model_url(base_url,
                              model_config.get("allow_local"))
    if not caller and (err or not model or not api_key):
        raise ValidationError(err or "模型配置不完整")
    schema_hint = (
        '{"roles":[{"role":"英文标识","name":"岗位名","responsibility":"职责",'
        '"scope_out":"不负责什么","inputs":"输入材料","outputs":"过程产物",'
        '"deliverable":"交付物","acceptance":"验收标准","tools":"可用工具",'
        '"reports_to":"汇报对象","boundary":{"publish":true,"payment":true,'
        '"send_external":true,"delete":true},'
        '"avatar":{"style":"headset|glasses|cap|scarf|bow|visor|bun|spiky",'
        '"color":"#RRGGBB"}}]}')
    prompt = (
        "你是组织设计师。根据用户填写的业务内容设计岗位方案，"
        "只输出严格 JSON，不要解释。岗位数量 3-8 个，必须含总控与审查，"
        "每个岗位字段完整，发布/付款/外发/删除默认需审批(true)。\n"
        f"JSON 结构：{schema_hint}\n"
        + security_mod.wrap_untrusted(
            "用户填写的业务内容",
            f"业务线名称：{biz['name']}\n目标/最终交付物：{biz['goal']}\n"
            f"业务描述：{biz['description']}\n流程步骤：{biz['process']}\n"
            f"输入材料：{biz['inputs']}\n平台/渠道：{biz['channel']}\n"
            f"不能碰：{biz['forbidden']}\n验收标准：{biz['acceptance']}"))
    if caller:
        # 模型池路由：免费优先、自动切换；返回内容文本
        text = str(caller([{"role": "user", "content": prompt}])).strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?|```$", "", text,
                          flags=re.MULTILINE).strip()
        try:
            parsed = json.loads(text)
            raw_roles = parsed["roles"] if isinstance(parsed, dict) else parsed
            if not isinstance(raw_roles, list) or not (3 <= len(raw_roles) <= 8):
                raise ValueError("roles 数量必须是 3-8 个")
        except (ValueError, KeyError, TypeError) as e:
            raise ValidationError(f"模型返回不是合法岗位 JSON：{e}") from None
        roles = [_complete_role(r, i, biz, strict=True)
                 for i, r in enumerate(raw_roles) if isinstance(r, dict)]
        if len(roles) != len(raw_roles):
            raise ValidationError("模型生成的岗位含非法条目")
        keys = [r["role"] for r in roles]
        names = [r["name"] for r in roles]
        if len(set(keys)) != len(keys) or len(set(names)) != len(names):
            raise ValidationError("模型生成的岗位标识或名称重复")
        if not any(r["role"] == "controller" or r["name"] == "总控"
                   for r in roles):
            raise ValidationError("模型生成的方案缺少总控岗位")
        if not any(r["role"] == "review" or r["name"] == "审查"
                   for r in roles):
            raise ValidationError("模型生成的方案缺少审查岗位")
        return annotate_roles(roles, biz)
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    payload = json.dumps({
        "model": model, "temperature": 0.2,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST",
                                     headers={
                                         "Content-Type": "application/json",
                                         "Accept": "application/json",
                                         "Authorization": f"Bearer {api_key}",
                                         "User-Agent": "multi-line-agent/1.0"})
    opener = urllib.request.build_opener(_NoRedirectHandler)
    try:
        with opener.open(request, timeout=15) as resp:
            body = resp.read(2 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ValidationError(f"模型生成请求失败：{type(e).__name__}") from None
    try:
        data = json.loads(body.decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        text = str(content).strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?|```$", "", text,
                          flags=re.MULTILINE).strip()
        parsed = json.loads(text)
        raw_roles = parsed["roles"] if isinstance(parsed, dict) else parsed
        if not isinstance(raw_roles, list) or not (3 <= len(raw_roles) <= 8):
            raise ValueError("roles 数量必须是 3-8 个")
    except (ValueError, KeyError, IndexError, TypeError,
            UnicodeDecodeError) as e:
        raise ValidationError(f"模型返回不是合法岗位 JSON：{e}") from None
    roles = [_complete_role(r, i, biz, strict=True)
             for i, r in enumerate(raw_roles) if isinstance(r, dict)]
    if len(roles) != len(raw_roles):
        raise ValidationError("模型生成的岗位含非法条目")
    keys = [r["role"] for r in roles]
    if len(set(keys)) != len(keys):
        raise ValidationError("模型生成的岗位标识重复")
    names = [r["name"] for r in roles]
    if len(set(names)) != len(names):
        raise ValidationError("模型生成的岗位名称重复")
    if not any(r["role"] == "controller" or r["name"] == "总控"
               for r in roles):
        raise ValidationError("模型生成的方案缺少总控岗位")
    if not any(r["role"] == "review" or r["name"] == "审查" for r in roles):
        raise ValidationError("模型生成的方案缺少审查岗位")
    return annotate_roles(roles, biz)


_SOURCE_LABELS = {
    "user": ("按你填写的流程步骤确定性拆分生成（非 AI 生成）",
             "一步一岗 + 总控 + 审查"),
    "inferred": ("按业务类型模板推断流程后确定性生成（非 AI 生成）",
                 "你未填写流程步骤，软件按业务类型套用典型流程拆分"),
    "generic": ("按通用模板确定性生成（非 AI 生成）",
                "你未填写流程步骤且业务类型不明确，软件套用通用三步模板"),
}


def _deterministic_result(biz, note_prefix=""):
    roles = deterministic_roles(biz)
    label, desc = _SOURCE_LABELS.get(biz.get("_steps_source", "user"),
                                     _SOURCE_LABELS["user"])
    return {"method": "deterministic", "method_label": label,
            "roles": roles,
            "note": note_prefix + desc + "。请预览修改后确认。"}


def generate_roles(biz, model_config=None):
    """优先模型生成，校验通过才采用；否则确定性拆分并如实标注。"""
    if model_config:
        try:
            roles = model_roles(biz, model_config)
            return {"method": "model",
                    "method_label": "已配置模型结构化生成（已通过严格校验："
                                    "3-8 岗含总控/审查、权限全需审批、"
                                    "提示词由软件重建）",
                    "roles": roles, "note": ""}
        except ValidationError as e:
            return _deterministic_result(
                biz, note_prefix=f"模型生成未采用：{e}。已改用确定性拆分：")
    return _deterministic_result(
        biz, note_prefix="未选择已验证模型线，未调用模型。")
