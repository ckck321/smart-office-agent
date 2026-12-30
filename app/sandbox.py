"""沙箱模式（用户决策：「就用本地沙箱，不装 Docker」）。

三种模式：
- local（默认）：DeerFlow 官方默认 LocalSandboxProvider
  （vendor/deer-flow/config.example.yaml sandbox 段），无需 Docker；
  但隔离弱于容器，必须经用户勾选确认风险后才解锁智能体执行。
- docker（可选增强）：AioSandboxProvider，Docker 守护进程为就绪必填。
- cloud（预留配置位）：可保存 endpoint 等字段，但尚未接入任何云沙箱
  服务商；选中它永远不就绪、不解锁，绝不假装可用。

本模块只放纯逻辑（校验/门禁文案/风险说明），持久化在 store 的
global_settings 表，门禁判定在 server.setup_status，config 生成在
deerflow_adapter，三处共用这里的口径，避免文案与判定漂移。
"""
from __future__ import annotations

import urllib.parse

from .errors import ValidationError

SANDBOX_MODES = ("local", "docker", "cloud")
DEFAULT_MODE = "local"

MODE_LABELS = {
    "local": "本地沙箱（默认，无需 Docker）",
    "docker": "Docker 沙箱（可选增强，隔离更强）",
    "cloud": "云沙箱（预留，未接入）",
}

# 首次选 local（或默认 local 首次进入向导）必须 plain 展示并勾选确认。
LOCAL_RISK_TEXT = (
    "本地沙箱隔离弱于 Docker：没有容器边界。智能体在本机以你当前登录"
    "用户的权限运行，它的文件工具被限定在本线目录挂载区内、命令工具"
    "（bash）在本地模式下被禁用，但这不是操作系统级隔离——一旦智能体"
    "被任务内容诱导或运行时出现漏洞，理论上可能读写工作目录之外的"
    "文件（你的文档、其他软件数据等）。护栏：每条线只挂载本线的 "
    "artifacts/ 与 materials/（不挂含 Key 的 config.json 与 line.db）、"
    "未知工具默认拒绝、发布/付款/外发/删除仍走审批、任务中声明的"
    "目录外访问与命令请求会先生成审批单、批准前不执行。"
    "建议：不要在存有重要资料、已登录银行/邮箱等敏感账号的系统用户下"
    "裸奔运行；重要资料先备份；不信任的任务内容不要直接交给智能体。"
    "需要更强隔离时可切换 Docker 沙箱模式。"
)

CLOUD_FIELDS = ("endpoint", "region", "workspace_id")


def default_settings() -> dict:
    return {
        "mode": DEFAULT_MODE,
        "cloud": {k: "" for k in CLOUD_FIELDS},
        # 风险确认记录：{"local": {"confirmed_at": iso, "mode": "local"}}
        "risk_ack": {},
        "updated_at": "",
    }


def _clean_str(value, field, max_len=500):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    value = value.strip()
    if len(value) > max_len:
        raise ValidationError(f"{field} 过长（最多 {max_len} 字）")
    return value


def validate_settings_patch(current: dict, patch) -> dict:
    """把 patch 合并进 current 并校验，返回新设置（不含确认记录写入）。

    未知字段直接报错，杜绝假设置；cloud.endpoint 若填写必须是
    http/https 且不带账号密码（只是预留配置位，不会发起连接）。
    """
    if not isinstance(patch, dict):
        raise ValidationError("沙箱设置必须是对象")
    allowed = {"mode", "cloud", "confirm_risk"}
    unknown = set(patch) - allowed
    if unknown:
        raise ValidationError(f"未知沙箱设置字段：{', '.join(sorted(unknown))}")
    merged = {
        "mode": current.get("mode", DEFAULT_MODE),
        "cloud": dict(current.get("cloud") or {}),
        "risk_ack": dict(current.get("risk_ack") or {}),
        "updated_at": current.get("updated_at", ""),
    }
    if "mode" in patch:
        mode = patch["mode"]
        if mode not in SANDBOX_MODES:
            raise ValidationError(
                f"未知沙箱模式：{mode}（可选 {', '.join(SANDBOX_MODES)}）")
        merged["mode"] = mode
    if "cloud" in patch:
        cloud = patch["cloud"]
        if not isinstance(cloud, dict):
            raise ValidationError("cloud 必须是对象")
        unknown_cloud = set(cloud) - set(CLOUD_FIELDS)
        if unknown_cloud:
            raise ValidationError(
                f"未知云沙箱字段：{', '.join(sorted(unknown_cloud))}"
                f"（预留字段：{', '.join(CLOUD_FIELDS)}）")
        for key in CLOUD_FIELDS:
            if key in cloud:
                merged["cloud"][key] = _clean_str(cloud[key], f"cloud.{key}")
        endpoint = merged["cloud"].get("endpoint", "")
        if endpoint:
            parsed = urllib.parse.urlparse(endpoint)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValidationError("cloud.endpoint 必须是 http/https 地址")
            if parsed.username or parsed.password:
                raise ValidationError(
                    "cloud.endpoint 不得包含账号密码（凭据不得写进设置）")
    if "confirm_risk" in patch and not isinstance(patch["confirm_risk"], bool):
        raise ValidationError("confirm_risk 必须是 true/false")
    return merged


def local_risk_confirmed(settings: dict) -> bool:
    ack = (settings.get("risk_ack") or {}).get("local") or {}
    return bool(ack.get("confirmed_at")) and ack.get("mode") == "local"


def public_settings(settings: dict) -> dict:
    """回给前端的设置视图：含模式、云预留字段、确认状态与风险说明。"""
    ack = (settings.get("risk_ack") or {}).get("local") or {}
    return {
        "mode": settings.get("mode", DEFAULT_MODE),
        "mode_label": MODE_LABELS.get(settings.get("mode", DEFAULT_MODE), ""),
        "modes": [{"id": m, "label": MODE_LABELS[m],
                   "available": m != "cloud"} for m in SANDBOX_MODES],
        "cloud": {k: (settings.get("cloud") or {}).get(k, "")
                  for k in CLOUD_FIELDS},
        "cloud_connected": False,
        "cloud_note": "云沙箱尚未接入：此处只是预留配置位，填写 endpoint "
                      "也不会解锁执行，不假装可用。",
        "risk_text": LOCAL_RISK_TEXT,
        "risk_ack": {
            "local_confirmed": local_risk_confirmed(settings),
            "local_confirmed_at": ack.get("confirmed_at", ""),
        },
        "updated_at": settings.get("updated_at", ""),
    }


def sandbox_check(settings: dict, docker: dict | None) -> dict:
    """门禁中的沙箱一项。docker 参数仅 docker 模式需要（调用方按模式
    决定是否真的检测 Docker，local/cloud 不检测、不出现 Docker 未就绪）。
    """
    mode = settings.get("mode", DEFAULT_MODE)
    if mode == "local":
        if local_risk_confirmed(settings):
            ack = settings["risk_ack"]["local"]
            return {
                "id": "sandbox", "name": "沙箱模式", "ok": True,
                "detail": "本地沙箱模式（LocalSandboxProvider），无需 Docker；"
                          f"本地沙箱风险已于 {ack['confirmed_at']} 确认",
                "fix": "",
            }
        return {
            "id": "sandbox", "name": "沙箱模式（本地风险确认）", "ok": False,
            "detail": "本地沙箱模式（LocalSandboxProvider），无需 Docker；"
                      "但尚未确认本地沙箱风险，智能体执行保持锁定",
            "fix": "在设置向导「沙箱模式」区阅读本地沙箱风险说明并勾选确认后保存",
        }
    if mode == "docker":
        docker = docker or {"ok": False, "detail": "未检测 Docker", "fix": ""}
        return {
            "id": "sandbox", "name": "沙箱模式（Docker）", "ok": bool(docker["ok"]),
            "detail": "Docker 沙箱模式（AioSandboxProvider）："
                      + str(docker.get("detail", "")),
            "fix": "" if docker["ok"] else (
                str(docker.get("fix", ""))
                + "；或在「沙箱模式」区切换为本地沙箱（无需 Docker，"
                  "需确认风险）"),
        }
    if mode == "cloud":
        endpoint = (settings.get("cloud") or {}).get("endpoint", "")
        return {
            "id": "sandbox", "name": "沙箱模式（云，未接入）", "ok": False,
            "detail": "云沙箱尚未接入（仅预留配置位"
                      + (f"，已填 endpoint：{endpoint}" if endpoint else "")
                      + "），选中云模式不能解锁智能体执行",
            "fix": "请切换为本地沙箱（默认，无需 Docker）或 Docker 沙箱；"
                   "云沙箱接入前不会假装可用",
        }
    return {
        "id": "sandbox", "name": "沙箱模式", "ok": False,
        "detail": f"未知沙箱模式：{mode}",
        "fix": "在设置向导「沙箱模式」区重新选择 local/docker",
    }
