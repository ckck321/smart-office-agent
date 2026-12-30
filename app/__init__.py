"""智能办公室 Agent 后端包。

模块：store（全局库+每线隔离）、tasks（岗位/任务流转）、
guardrails（预算/日志）、approvals（审批/跨线）、invoice（发票校验引擎）、
server（HTTP API + 设置向导门禁）。无降级/模拟运行模式。
"""

from .version import VERSION as __version__  # noqa: E402,F401 版本单一来源 app/version.py
