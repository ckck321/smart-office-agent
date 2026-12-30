# 技能库与 MCP 目录收录标准（2026-12-29，随 v1.3.3 发布）

## 收录标准（全部满足才入库）

1. **官方/知名仓库可核实**：有公开仓库，许可证文本明确（MIT/Apache/BSD/GPL/LGPL/AGPL 等逐项标注；GPL/AGPL/LGPL 标注分发审查）。
2. **仍在维护**：近 2 年内有提交或发版；已归档/停更的不收。
3. **安装方式真实**：能力包分三档（知识型内置即用 / 工具型 pip 一键装隔离目录 / 重型官方下载或自托管引导）；MCP 只收本地 stdio 可一键安装的 npm/PyPI 包，包名逐个核实。
4. **权限风险明示**：写设备/写数据库/发邮件/控制浏览器等高权限逐项标注；高风险 MCP 预填安全默认参数（如 `--readOnly`、`--read-only`、`--tool-tier core`、飞书 `preset.light`、K8s 只读工具）；需自备 API Key/OAuth 的明示，不宣传为"免费一键"。
5. **工业安全红线**：PLC/SCADA/协议写入类默认只读、只连仿真或实验网；写真实设备必须人工审批、留审计日志、备急停与回滚；仿真结果不替代持证工程师校核与现场调试。
6. **clean-room**：只登记来源、许可证与自写用法要点，不复制外部指令文件，不打包外部代码。
7. 每项必填：分类、中文匹配关键词、适用岗位；能力包另含五部分技能（专业知识/工具技能/交付模板/质量清单/防坑）。

## 本轮扩充（核实日期 2026-12-29）

- 能力包：44 → **86**（职能部门分类扩至 109，v1.4.1 销售分类再扩至 **118**）（新增 42；调研建议 45，剔除与现有重复的 RapidOCR、faster-whisper、docxtpl）。
  新增分类「通用办公（文件/搜索/数据）」8 包。分布：视频 14、文档 13、软件 11、机械 8、工业通讯 8、通用办公 8、单片机 7、电气 5、电子/PCB 5、PLC 4、采购 3。
- MCP 精选：8 → **38**（新增 30）。分类：通用办公 12、搜索研究 7、开发工具 6、数据库 5、浏览器自动化 2、工业/数据 2、通讯协作 2、视频媒体 2。
- 销售分类（v1.4.1，9 包）：CRM 方法包、EspoCRM（AGPL-3.0）、Twenty（AGPL-3.0，Enterprise 文件商业许可）、报价跟进、销售话术、市场竞品、销售合同回款、渠道经销商、Mautic（GPL-3.0-or-later）；自动匹配销售岗。
- 自动匹配：建线白话描述按中文关键词推荐能力包与 MCP 并分配岗位；低风险 MCP 自动安装，中/高权限须用户确认；工具型能力包自动后台安装+样品测试，重型只引导。

## 淘汰记录（查过但不收）

### 能力包

| 项目 | 理由 |
|---|---|
| MinerU | Apache-2.0+附加条款（大公司/在线服务限制），非纯开源；已有 Docling+PaddleOCR |
| Marker / Surya | 模型权重有营收门槛，商用需付费授权 |
| python-pptx / openpyxl | 最后发版 2024 年，超 2 年未更新；用 PptxGenJS、XlsxWriter/Polars 替代 |
| Stirling-PDF | open-core，许可证不明确，专有模块需付费 |
| ThingsBoard 4.4+ | 改 BUSL-1.1，生产使用有设备数限制；用 FUXA+Node-RED 替代 |
| Cal.com | 生产代码转私有，公开版仅建议个人非生产；日历用 Nextcloud |
| Joplin Server | 同步服务器个人非商用许可证 |
| PyMuPDF | AGPL/商业双选，闭源分发风险高（存量包已标注风险） |
| tldraw | source-available 非开源，商用需授权 |
| OpenModelica | 双许可复杂且体积大，确需再专项评估 |
| pysoem（EtherCAT） | 本轮未核实到明确许可证与活跃度，未核实不收 |

### MCP

| 项目 | 理由 |
|---|---|
| Office Word/PowerPoint MCP（GongRzhe） | 仓库已归档停更；PPT 本地编辑暂无合格替代，缺口如实标注 |
| SQLite 参考服务器 | 已移入归档仓库，无安全更新 |
| Postgres MCP Pro | 依赖被 yank，实际装不上 |
| Docker MCP | GPL-3.0+长期停滞+Docker socket 等同宿主机高权限 |
| Sentry MCP | FSL-1.1 非 OSI 开源，商用分发风险；观察名单 |
| 高德地图 MCP | 仅 npm 元数据声明 ISC、无许可全文与公开仓库，许可证不确定；观察名单 |
| 钉钉 MCP | 仓库无 LICENSE、长期未更新；官方能力为远程型 |
| Stripe/ElevenLabs/Browserbase/E2B 本地包 | 已 deprecated/归档，官方转远程托管 |
| Cloudflare/Linear 等官方 | 以远程托管为主，本地包不明确，不满足本地一键安装 |
| 旧参考服务器归档版 | 一律用厂商/社区维护版替代 |

## 已知缺口与维护提示

- PPT 本地编辑、PostgreSQL、SQLite 三个 MCP 方向无足够优秀且仍维护的本地包，留缺口不凑数。
- Notion 本地包、飞书 Beta、Obsidian、Kinocut 维护状态需定期复核。
- 搜索类 MCP（Brave/Tavily/Exa/Firecrawl/Perplexity）需自备 Key 按量计费；AntV 图表默认数据外发公共渲染服务，敏感数据须自部署。
