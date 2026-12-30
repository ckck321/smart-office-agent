# 最终报告：智能办公室 Agent 桌面软件 MVP

## 完整功能清单与验证证据
| 功能 | 状态 | 证据 |
|---|---|---|
| 多线管理（新建/复制/启停/删线审批） | 已实现 | 43 测试全绿，含隔离/复制/删线审批 |
| 每线独立配置（目标/模型/岗位/目录/记忆/权限/预算/验收） | 已实现 | 独立目录+SQLite，设置回读校验，假设置已修复 |
| 岗位卡与任务流转（任务单/回执/审查/打回重交/产物落盘） | 已实现 | 状态机+原子迁移+并发测试 |
| 跨线交互（转交/共享授权，批准前不执行） | 已实现 | 审批测试+共享白名单防泄 Key |
| 审批中心（发布/付款/外发/删除/跨线/权限变更） | 已实现 | 批准后待人工执行如实标注 |
| 预算护栏与成本记录 | 已实现 | 超限停线、unknown 成本如实记录 |
| 日志回放 | 已实现 | 结构化日志接口与界面 |
| 配置导出/导入与全量备份（不含 Key） | 已实现 | 备份往返测试 |
| 设置向导门禁（无降级/模拟） | 已实现 | setup/status 实测 ready:false 如实拦截；check-model 真实请求+SSRF 防护+verification_token |
| 样品发票台账线（本地确定性校验） | 已实现 | 端到端实测产出 CSV/XLSX 与 3 类异常 |
| 中文界面（向导/看板/线/岗位/任务/审批/成本日志） | 已实现 | node --check 通过，冒烟 200 |
| DeerFlow 内置与适配层 | 代码完成，真实执行待最终验证 | vendor 浅克隆 137M、MIT；适配层按线+按沙箱模式生成 config.yaml（local=LocalSandboxProvider 只挂本线 artifacts/materials 且禁 bash；docker=AioSandboxProvider）、本地进程/Docker 启动、LangGraph API 真实提交（建线程+runs/wait）；本机无真实 Key 未真实执行 |
| Windows exe 打包路径 | 脚本完成，未实机构建 | PyInstaller spec（密钥文件排除）+ Inno Setup + 构建脚本 |

## 专家审核与修复
- 审核 A（架构/安全）：阻断 6 / 重要 10 / 一般 6 / 建议 6，报告 docs/review-architecture-security.md。
- 审核 B（产品/价值）：阻断 5 / 重要 11，报告 docs/review-product-value.md。
- 阻断与重要项已修复并复测：向导死循环、发票样品冒充、CSRF、回执伪造、共享泄 Key、并发竞态、成本不记账、字段断裂、假设置、DeerFlow 假提交（改真实 API 提交）、打包密钥排除等。测试由 21 增至 43 全绿。
- 实施的优化：锁定分级、服务商预设、模板内容化、共享收件箱、备份入口、台账中文表头与汇总、默认预算 20 元。

## 仍需最终验证（条件缺失，非降级功能）
1. 本地沙箱真实执行验证（Windows+真实Key）：DeerFlow 本地进程启动（make/Node/pnpm/uv/nginx 依赖与 backend/.venv 在打包形态下如何齐备）、LocalSandboxProvider 文件限定与禁 bash 是否如 config 生效、真实任务执行与成本折算。Docker 沙箱为可选增强，其真实隔离验证仅在用户选用 Docker 模式时需要。
2. Windows 实机 PyInstaller 打包、Inno Setup 安装/卸载、SmartScreen 表现。
3. THIRD_PARTY_NOTICES 中 DeerFlow LICENSE 全文填入（当前占位，对外分发前必须完成）；vendor 传递依赖许可证逐项复核。
4. DeerFlow 单实例绑定一份配置：同一时刻运行一条线，多实例并行列入后续优化。

## 安全说明
开发环境中克隆的 vendor 代码触发了执行风险检查，审核与开发全程未执行 vendor 代码；软件在用户机器上启动 DeerFlow 前，用户应知悉其能执行命令与读写文件，默认仅本机运行、跨线与对外动作走审批。

## UI 升级（2026-12-29 追加交付）
3D 办公室（Three.js 本地内置 MIT 743KB 离线）、岗位不固定动态工位、
卡通形象与真实状态忙碌动画、岗位制定向导、填内容自动生成岗位。
测试增至 63 全绿，专家审核 x2 修复闭环，截图在 docs/ui-screenshots/，
详见 docs/UI-UPGRADE-REPORT.md。

## 本地沙箱与主题（2026-12-29 用户决策追加）
- 用户原话「就用本地沙箱，不装 Docker」：沙箱改为模式选择——local 默认（官方默认 LocalSandboxProvider，无需 Docker，勾选确认风险后解锁，确认时间/模式落库）、docker 可选增强（Docker 检测恢复为必填）、cloud 预留配置位（可填 endpoint/region/workspace_id，未接入永不就绪）。设置经 GET/PUT /api/setup/sandbox 落全局设置库（沿用令牌/CSRF），切换后门禁即时按新模式判定；local 模式 setup 检查不出现 Docker 未就绪项，界面不再提示缺 Docker。
- 护栏实际层级：①config 层——mounts 只挂本线 artifacts/（读写）+materials/（只读），不挂线目录根（config.json/line.db/deerflow-home）；local 不注册 bash 且 hitl deny_tools=[bash]，hitl_approval 开启、未知工具审查、非交互拒绝；②本软件层——任务 input.sandbox_requests 声明的命令/目录外文件请求生成 sandbox_access 审批单，批准前 409 不执行，批准后一次性消费放行；发布/付款/外发/删除审批不变；③提示词明令不得越界、需申请。边界：DeerFlow 内部工具调用不经过本软件、无回调拦截点，无法逐次审批其工具调用；本地模式不是操作系统级隔离，风险文案已 plain 说明并要求勾选确认。
- 启动：local 走本地进程 make dev（官方本地全栈，2026 端口），启动前预检 make/node/pnpm/uv/nginx 与 backend/.venv，缺失明确报错列缺项、不假装启动；docker 保持 make docker-start；cloud 直接报错未接入。待实机验证：Windows+真实Key 下本地沙箱真实执行（见上）。
- 界面主题：墨夜 ink（默认）/云白 cloud/森系 forest/落日 sunset/跟随系统 system（深->ink、浅->cloud，监听 matchMedia），设置向导内预览卡网格点选即时切换（documentElement.dataset.theme + 3D setTheme 存在性判断），经 GET/PUT /api/setup/theme 落同一全局设置库，加载先读设置应用再渲染（localStorage 仅防闪烁镜像），非法值拒绝/回退 ink。
- 测试：63 -> 81 全绿（新增 tests/test_sandbox.py 18 项；test_backend 门禁断言由 docker 必填更新为 sandbox 模式项）。
