# LiteLLM 试点评估（v1.3.0，2026-12-29 实测）

结论先行：**不内置进便携包；作为可选后端**——集成设置页一键装到
本机隔离目录，装好后可切换为模型池传输层。默认仍是自研路由。
免费优先/敏感只走主力的硬规则在两种后端下完全一致（候选顺序与
敏感过滤由 `app/model_pool.py` 控制，LiteLLM 只替换单次调用）。

## 评估证据（本机实测，非估算）

2026-12-29 在本机执行 `pip download litellm`（Python 3.12）：

- 解析到 `litellm 1.115.1`，连同全部传递依赖共 **61 个包**，
  下载体积合计 **约 96 MB**；其中 litellm 本体 wheel **55.3 MB**，
  botocore 16.9 MB、hf_xet 4.2 MB、tokenizers 3.2 MB、
  openai 2.7 MB、pydantic_core 2.2 MB、aiohttp 1.8 MB 等。
- 对照：本软件 v1.2.2 Windows 便携包整体约 56 MB。把 LiteLLM
  内置会让包体积翻倍以上，且引入 boto3/tokenizers 等与本软件
  业务无关的重依赖和攻击面——不合适硬上，故可选外接。
- 许可证：仓库根 LICENSE 为 MIT（enterprise 目录除外）；
  `litellm[proxy]` 额外拉入商业许可的 `litellm-enterprise` 包。
  本软件只装核心库 `pip install litellm`，不用 proxy/enterprise，
  界面与安装确认文案均明示这一点。

## 与自研路由对比

| 维度 | 自研路由（默认） | LiteLLM 后端（可选） |
|---|---|---|
| 体积/依赖 | 零第三方依赖，标准库 urllib | 隔离目录约数百 MB 级、61 个包 |
| 协议覆盖 | OpenAI 兼容接口（本软件模型池全部条目均为此类，含本地 Ollama/Jan） | 100+ 服务商原生协议翻译（Anthropic/Bedrock/Vertex 等非 OpenAI 兼容端点） |
| 免费优先/切换 | 优先级、本地额度记账、429/402/401/5xx 自动切换、敏感只走主力 | 同左（本软件控制候选与过滤，LiteLLM 只发单次请求） |
| 成本记账 | usage 真实记账 | 同左（响应 usage 回传本软件记账） |
| 风险 | 协议差异需自己适配 | 依赖供应链面大、版本迭代快；enterprise 许可边界需避开 |

## 适用场景

- 需要直连非 OpenAI 兼容的服务商原生接口时，装 LiteLLM 后端；
- 只用 OpenAI 兼容接口（DeepSeek/智谱/硅基流动/OpenRouter/
  Ollama/Jan 等）时，自研路由已够用，不必装。

## 实现位置

- `app/integrations.py`：`litellm_status` / `install_module` /
  `litellm_transport` / `chat_transport`；未安装时拒绝切后端
  （不假装可用），状态如实显示。
- `app/server.py`：模型池调用与路由测试经 `chat_transport` 选传输层。
- 测试：`tests/test_integrations.py` 假 LiteLLM 验证 429 切换与
  敏感只走主力在 LiteLLM 传输层下不变。
