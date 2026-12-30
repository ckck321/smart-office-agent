# API 契约（后端与前端共同遵守）

服务只监听 127.0.0.1，默认端口 8765。所有接口 JSON，错误格式 `{"error": "中文说明"}`。
数据目录默认在用户数据目录（Windows `%APPDATA%/MultiLineAgent`、macOS
`~/Library/Application Support/MultiLineAgent`、Linux `~/.local/share/multi-line-agent`），
可用 `--data-dir` / 环境变量 `MLA_DATA_DIR` 覆盖；`setup/status` 与 `dashboard` 返回 `data_dir`。

## 本地令牌与 CSRF 防护（前端必须遵守）

- 服务启动生成随机本地令牌，注入首页 `<meta name="mla-token" content="...">`。
- **所有写接口（POST/PUT/DELETE）必须带请求头 `X-MLA-Token: <meta 中的令牌>`，
  且 `Content-Type: application/json`**（DELETE 也请带 `{}` 请求体与该头）。
  无令牌/令牌错误返回 403，Content-Type 不对返回 415。
- 后端校验 Host 必须为 127.0.0.1/localhost，Origin/Referer 若存在必须同源，
  跨源写请求 403。前端同源 fetch 天然满足，无需额外处理。
- 请求体上限 2MB（超限 413）；非法 JSON / NaN / Infinity 返回 400；
  状态冲突与重复 id 返回 409；权限开关拦截返回 403。

## 设置向导门禁（无降级模式）

- GET /api/version → `{name, version, version_label, data_dir}`
  （版本单一来源 `app/version.py`，当前 v1.7.2；界面侧栏底部、
  设置页「关于」与窗口标题均以此显示）。
- GET /api/setup/status → `{ready, data_dir, version, app:{name, version,
  version_label, data_dir}, sandbox, theme, upgrade, checks: [{id, name, ok, detail, fix}]}`
  `upgrade` 为启动升级状态：from/to 版本、是否本次迁移、进度步骤、
  迁移前备份路径、知识库 docs/chunks 与索引动作、`reabsorbed:false`
  （旧索引沿用，不重新吸收）。
  检查项：python_runtime、data_dir_writable、deerflow_vendor（关键文件
  LICENSE/backend/frontend/config.example.yaml 齐全）、sandbox（沙箱模式，
  见下）、model_api（至少一条线模型验证通过且
  **验证结论 24 小时内新鲜**，过期需重新检测）。
- 沙箱模式（用户决策「就用本地沙箱，不装 Docker」）：
  GET/PUT /api/setup/sandbox（写接口带令牌）→ `{sandbox, setup}`；
  PUT 体 `{mode: local|docker|cloud, confirm_risk?, cloud:{endpoint,region,workspace_id}}`，
  落全局设置库，切换后门禁即时按新模式判定。
  - local（默认）：LocalSandboxProvider，无需 Docker（不检测 Docker、
    检查项显示「本地沙箱模式，无需 Docker」）；须 `confirm_risk:true`
    勾选确认风险才解锁，确认记录（时间+模式）落库，`sandbox.risk_ack`
    可查；未确认 sandbox 检查不通过、执行 409。
  - docker（可选增强）：AioSandboxProvider，`docker info` 守护进程
    可达为必填，不可达不就绪并给补齐/切回本地指引。
  - cloud（预留）：可保存 endpoint 等字段，但未接入任何服务商，
    `cloud_connected:false`，选中永远不就绪、不解锁。
  - 护栏：生成 config 只挂本线 artifacts/（读写）+materials/（只读），
    local 禁 bash、未知工具非交互拒绝；任务 `input.sandbox_requests`
    声明的 `{kind:command|file_outside, target, reason}` 在 local 下
    先生成 sandbox_access 审批单，批准前 run 返回 409，批准后一次性
    放行同一请求。DeerFlow 内部工具调用无本软件拦截点（边界见
    docs/FINAL-REPORT.md）。
- 界面主题：GET/PUT /api/setup/theme，体 `{theme: ink|cloud|forest|sunset|system}`
  （默认 ink 墨夜；system 跟随系统深浅色），落同一全局设置库，
  非法主题 400；setup/status 的 `theme` 供首屏先应用再渲染。
  界面入口在页面右上角「主题」下拉（3D 场景/动效旁，所有页面一致）
  与设置向导主题卡两处，共用此接口、选中状态同步。
- POST /api/setup/check-model `{base_url, api_key, model, line_id?, allow_local?}`
  → 真实请求模型服务 `/models`，返回 `{ok, detail, saved, verification_token?,
  verification_expires_in_seconds?}`。
  - 带 `line_id` 且检测成功：自动保存配置并持久化 `verified=true`（`saved:true`）；
    检测失败**不覆盖**已保存配置与验证结论（`saved:false`）。字段留空时用该线
    已保存配置补齐（可“检测当前模型”不重输 Key）。
  - 不带 `line_id`：成功返回一次性 `verification_token`（30 分钟有效）。
    随后建线（POST /api/lines）或保存模型配置（PUT /api/lines/{id}）时在请求体
    带上 `verification_token`，后端校验保存的 base_url+model+api_key 与检测时
    一致才置 `verified=true`；不一致/过期返回 400 并说明。
  - 保存模型配置时若 base_url/model/api_key 未变更，**不会清零 verified**；
    api_key 传空字符串/掩码视为未修改（真清除传 `clear_api_key:true`）。
  - SSRF 防护：默认拒绝内网/本机 base_url，本地模型服务须显式传
    `allow_local:true`（前端做勾选框并警告）；云元数据地址永远拒绝；
    公网必须 https；不跟随重定向（不转发 Authorization）；200 但非标准
    模型列表 JSON 或模型不在列表中均判失败。Key 绝不回显、绝不写日志。
- 未 ready 时任务执行返回 409 与 `missing` 清单；执行门禁按**本线**判定：
  本线模型未验证/已过期同样 409。样品台账是本地确定性计算，可在向导自检，
  不得冒充智能体执行。

## 线管理

- GET /api/lines → `[{id, name, goal, status, template, budget_daily_cny,
  spent_today_cny, unknown_costs_today, acceptance, permissions,
  model_verified, stop_reason, created_at}]`
- POST /api/lines `{name, goal, template, budget_daily_cny?, model?,
  acceptance?, permissions?, verification_token?}` → 新建线
  （template: blank|invoice_ocr|ecommerce_content|research_report）。
  **默认日预算 20 元**；预算必须有限正数，0/负数/NaN/Inf 明确报错
  （0 不是不限额）。
- GET /api/lines/{id} → 完整配置，含 `acceptance`、`permissions`、
  `model{base_url, model, api_key(掩码), api_key_masked, has_api_key,
  verified, verified_at, verified_expired, pricing}`。
- PUT /api/lines/{id} → 更新 name/goal/acceptance/budget_daily_cny/
  permissions/model（或 model_config/model_base_url/model_name 别名）/
  verification_token。**template 创建后不可修改**（改模板返回 400）。
  模型单价表 `model.pricing{input_cny_per_1k, output_cny_per_1k}`（或
  `*_cny_per_million`）用于 usage 换算成本。
- 权限开关 permissions（真实落库并强制执行）：
  `allow_web_search / allow_file_write / allow_code_exec`（注入执行上下文）、
  `allow_cross_line_request`（关则禁止发起转交/共享）、
  `allow_external_request`（关则禁止发起发布/付款/外发审批）、
  `require_approval_cross_line / require_approval_external`（默认 true；
  **关闭本身需审批**：PUT 关闭时不直接生效，响应带
  `pending_permission_approval`，批准后才关闭，之后对应申请直接生效并留痕）、
  `require_approval_delete`（**锁定 true，不可关闭**，尝试关闭返回 400）。
- POST /api/lines/{id}/clone {name} → 复制配置/岗位卡/验收/权限，
  **不复制 api_key 与 verified**（副本需重新填 Key 并检测），不复制任务/记忆/成本。
- POST /api/lines/{id}/start | /stop → 启停（重复启停不重复写日志）。
- DELETE /api/lines/{id} → 返回 409 并生成删除审批单，批准后才删除。
- GET /api/lines/{id}/export → 导出配置 JSON（不含 Key 明文，含
  acceptance/permissions/岗位 prompt）。
- POST /api/lines/import {config} → 导入为新线。严格校验：必须含
  `export_version:1`、name、合法 template、budget、非空 roles，
  空/坏配置拒绝建线（400）；导入忽略明文 Key、审批开关强制开启。

## 岗位与任务

- GET /api/lines/{id}/roles → 岗位卡（含 `role/prompt/system_prompt/
  deliverable/responsibility/inputs/outputs/acceptance/sort`，真实落库）。
- PUT /api/lines/{id}/roles {roles:[...]}（或直接传列表）→ 保存岗位卡；
  重复 id 返回 409。岗位 prompt/deliverable 在任务执行时按 assignee_role
  （岗位标识或名称）注入执行上下文，线验收标准一并注入。
- GET/POST /api/lines/{id}/tasks → 任务单；派活建任务
  `{title, goal（目的）, assignee_role, input, acceptance,
  priority: high|normal|low, deliverable（交付物要求）}`，acceptance 为空时
  继承线验收标准。`input` 可含 `{text, materials:[materials/…路径],
  links:[参考链接], deadline, budget_cny, deliverable_format, auto_split}`，
  materials 必须真实存在于该线 materials/（执行上下文引用其路径）。
  响应含 `dispatch:{ready, missing, queue_note}`：未就绪时如实提示已排队、
  尚未执行。任务状态含 cancelled；列表按优先级排序。
- POST /api/lines/{id}/materials?name=文件名（原始字节，
  Content-Type: application/octet-stream，仍校验令牌）→ 派活资料上传，
  存入该线 materials/；单文件 ≤20MB，类型白名单（文档/表格/图片/音视频/
  压缩包等），可执行文件拒绝。返回 `{name, path, size}`。
- DELETE /api/lines/{id}/materials {path} → 删除该线 materials/ 内资料。
- POST /api/lines/{id}/tasks/{tid}/cancel → 取消任务
  （pending/rejected/review → cancelled；running/done 拒绝）。
- POST /api/lines/{id}/tasks/{tid}/reassign {assignee_role} → 转派给
  本线另一岗位（总控手动派发；目标岗位必须存在，状态保持排队）。
- POST /api/lines/{id}/tasks/{tid}/run → 执行（原子抢占，并发只执行一次）：
  - stopped 线禁止 run（409）；超预算 409 并自动停线。
  - 发票线（template=invoice_ocr）且 `input.records` 为真实票据列表时走
    本地校验引擎（`engine:local_invoice_validator`，明确非智能体执行）；
    **无 records 绝不用样品**（显式 `kind:"invoice_ledger"` 无 records 返回
    400；标题含“发票”不触发引擎）；`input.sample` 挂任务返回 400。
  - 其余任务走 DeerFlow 适配层，门禁未就绪 409 带 missing。
  - 响应 `{task, result, cost:{cost_cny, cost_known, usage}}`。
- POST /api/lines/{id}/tasks/{tid}/manual-start → 人工执行开始
  （pending/rejected → running，线须 running）。
- POST /api/lines/{id}/tasks/{tid}/receipt
  `{summary, artifacts, manual:true, cost_cny?, usage?}` → 人工回执，
  **只允许 running 状态且必须显式 manual=true**，任务标记
  `receipt_type:"manual"` 与智能体回执区分；artifacts 路径必须位于本线
  目录内且真实存在（拒绝 /etc/passwd、config.json、line.db 等）。
- POST /api/lines/{id}/tasks/{tid}/resubmit（同 receipt 请求体）→
  打回（rejected）后重新提交回执，打回理由保留在 review_comment 与
  review_history 可查。
- POST /api/lines/{id}/tasks/{tid}/review {approved, comment} → 审查；
  打回必须填 comment（理由保存并可查）。
- GET /api/lines/{id}/tasks/{tid}/artifacts → 产物清单
  `[{name, path, size, modified_at, created_at, exists}]`（只统计线目录内）。

## 示例线开关

- GET /api/examples → 示例列表（invoice_ocr/ecommerce_content/research_report，
  含 enabled/line_id/岗位/交付物）。
- POST /api/examples/{key}/toggle {enabled, force?} → 打开即生成示例线
  （岗位+示例任务落库、运行中、人工状态如实标注，重复打开不重复建）；
  关闭即停用并移除，示例线含用户自加内容时先回 409 needs_confirm，
  force=true 确认后才移除。

## 跨线交互与审批

- GET /api/interactions/links → 全部有向跨线关系与开关状态（默认全关=隔离）。
- POST /api/interactions/link {from_line, to_line, enabled} → 打开开关即
  用户人工授权该方向转交+共享直接生效（记审计日志），关闭恢复隔离；
  发布/付款/外发/删除不受影响，仍走审批。
- POST /api/interactions/transfer {from_line, to_line, task_title, payload}
  → 该方向开关打开时直接在目标线建任务；未打开则生成审批单，
  批准后才建任务（权限关闭审批时同样直接生效并留痕）。
- POST /api/interactions/share {from_line, to_line, path} → 共享（开关打开直接生效，未打开走审批）；
  **只允许来源线 `artifacts/`（不含 artifacts/shared 回流）与 `materials/`
  下文件**，config.json/line.db/线目录根部文件与软链逃逸一律拒绝；
  批准后复制到目标线 `artifacts/shared/` 并登记。
- GET /api/approvals（可 `?status=`）→ 审批单列表，含可读 `summary`
  （如“删除线「X」…不可恢复”）、顶层 `from_line/to_line`、payload、result。
  类型：publish|payment|send_external|delete|cross_line|share|permission_change|sandbox_access（本地沙箱越界申请，批准后一次性放行同一请求）。
- POST /api/approvals {type, payload} → 直创审批单，与 request_* 同一校验：
  类型合法、目标线存在、付款必须填 amount_cny 与 summary 等，无法绕过。
- POST /api/approvals/{id}/approve | /reject {comment} → 人工审批
  （原子迁移，并发重复批准只成功一次，其余 409）。
  - publish/payment/send_external 批准后状态为 **`approved_pending_manual`**，
    result `{authorized:true, executed:false, manual_execution_required:true,
    note:"…未自动发布/付款/发送…"}`，界面不得提示“已执行”。
  - 执行失败状态为 `failed`，result 含 error 与 retryable，可再次 approve
    重试（执行幂等）或 reject 关闭，不卡死。

## 护栏、成本与日志

- GET /api/lines/{id}/costs → `{costs/items:[{amount_cny, cost_known,
  usage, model, description, task_id, date, created_at}],
  budget_daily_cny, spent_today_cny, remaining_cny, over_budget,
  unknown_costs_today, has_unknown_costs, cost_note}`。
  适配层返回 cost_cny 或 usage（有单价表时换算）真实记账；**无 usage 时
  记 unknown：amount_cny=null、cost_known=false**，不计入已花费并在
  cost_note 如实提示，绝不恒为 0 冒充。回执带 cost_cny/usage 可把
  unknown 更新为已知。
- GET /api/lines/{id}/logs → 结构化日志（含 `ts/created_at、action、
  action_label（中文）、input_summary、artifacts、cost_cny、duration_ms、detail`；
  人工回执动作为 task_manual_receipt，与智能体执行区分）。
- GET /api/dashboard → `{lines（各含 task_total/task_count/task_counts）,
  pending_approvals, failed_approvals, spent_today_cny, anomalies,
  setup, data_dir}`。

## 全量备份（不含 Key）

- GET /api/backup/export → `{backup_version:1, exported_at,
  contains_api_keys:false, lines:[线配置+roles+tasks+costs+logs],
  approvals_audit, shares_audit}`，不含任何 API Key。
- POST /api/backup/import {backup} → 先全量校验再恢复为新线（新 id）；
  running 任务重置为 pending 并注明；审批单不恢复执行状态；
  恢复后每条线需重新填 Key 并检测。

## 样品线

- POST /api/sample/invoice-ledger/run {line_id?} → 用内置 8 张样品票据
  真实跑校验引擎（样品只允许此入口显式触发，不挂任务单），返回
  `{engine, sample:true, csv_path, anomalies_csv_path, xlsx_path,
  artifacts/artifact_paths, summary, summary_text, anomalies, rows}`。
  台账 CSV/XLSX 为中文表头 + 合计汇总行，异常类型中文标注；
  导出做公式注入转义（危险前缀加单引号）；NaN/Inf/负数/税率不合法
  等行判异常。

## 3D 办公室与岗位自动生成（UI 升级新增）

- GET /api/office/status → 办公室聚合真实状态：`{lines:[线信息 + roles:[{role_id,
  role, name, responsibility, avatar, state, label, task_id, task_counts}],
  tasks:[精简任务], pending_approvals}], pending_approvals, spent_today_cny,
  anomalies, setup, sample:{running,line_id,started_at}, server_time}`。
  岗位不固定：每条线实际分配几个岗位就返回几个 role。state 推导只用真实
  任务/审批/样品运行标记：busy=有 running 任务；attention=待审查/待审批/
  被打回；failed=执行失败待重试；celebrate=120 秒内刚完成；queued=待处理/
  等审查；offline=线已停止；idle=空闲。绝不假忙碌。
- POST /api/roles/generate `{name, goal, description, process, inputs,
  channel, forbidden, acceptance, line_id?}` → `{method, method_label,
  note, roles:[完整岗位卡], business}`。优先用指定线或任一已验证模型做
  结构化生成（严格 JSON 校验，字段不完整不采用）；模型未配置/未就绪/
  校验未通过时按流程步骤确定性拆分（一步一岗+总控+审查），
  method_label/note 如实标注生成方式，不假装 AI 生成。
- GET /api/templates → 业务线模板说明（名称/描述/预置岗位/示例/交付物）。
- 岗位卡新增字段：`scope_out`（不负责什么）、`tools`（可用工具/技能）、
  `reports_to`（汇报对象）、`boundary{publish,payment,send_external,delete}`
  （权限边界，默认全部需审批）、`avatar{style,color}`（3D 形象/配色，
  style 白名单、color 必须 #RRGGBB）。保存正式岗位必须有 deliverable 与
  acceptance，缺一返回 400 并指出缺什么。

## v1.1.0 新增接口

### 新建线七步向导与防跑偏
- POST /api/line-wizard/score → `{quality, validation}`：五维规则评分
  （目标清晰度/交付物明确性/流程完整性/验收可量化/护栏齐全，各 20 分，
  来源标注「规则评分，确定性计算，非 AI 判断」）+ 岗位方案校验
  （无交付物/无验收/制作者自验收/汇报成环等拒绝并指出问题）。
- GET /api/line-wizard/templates → 带完整宪章的模板库（发票/电商/研究/空白）。
- POST /api/line-wizard/optimize → 白话优化：已配置模型（线模型或模型池）
  时模型结构化优化（防编造校验，失败回退并标注），否则模板优化；
  返回 method/method_label、优化前后 quality、逐项 diff、增强岗位能力包。
- POST /api/line-wizard/create → 校验岗位方案后建线，宪章落库，
  可生成试运行任务预览并按开关启用。
- 派活响应带 `dispatch.deviation`：任务与线目标无关/命中不做清单时警告。
- 线宪章、岗位能力包、自学习规则在每任务执行前注入上下文。

### 自学习
- GET /api/lines/{id}/learning → 样本、规则、待确认/历史调整、岗位度量
  （通过率/打回率标注样本量，样本太少不下结论）、开关设置。
- POST /api/lines/{id}/learning/settings、/report（生成复盘：小调整可
  自动应用并记录版本，大调整待确认）、/adjustments/{adj_id}/decide、
  /rules/{rule_id}/toggle、/rules/{rule_id}/delete。
- 打回/取消/改派/执行失败/超预算自动记录学习样本；用户纠正沉淀为
  长期规则注入后续任务。

### 模型池（免费优先路由）
- GET /api/model-pool → 免费额度清单（注册网址/步骤/额度/数据政策/
  核实日期/未注册或已填 Key 状态）、条目（Key 掩码、今日用量估算）、
  切换事件日志、设置。Key 只存本机 data/model_pool.json（0600）。
- POST /api/model-pool/entries（新增/编辑，kind=free/backup/main，
  priority 小先用，daily_request_cap/daily_token_cap 本地记账上限，
  allow_sensitive 敏感开关）、DELETE /api/model-pool/entries/{id}。
- POST /api/model-pool/settings → `{allow_free_business}`：业务描述
  （白话优化/岗位生成）默认只走主力，打开后才允许免费层（有数据风险）。
- POST /api/model-pool/test → 真实调用一次验证路由，返回实际使用条目
  与切换记录；`{sensitive:true}` 只走主力。
- 路由规则：按优先级尝试，额度耗尽（本地记账达上限）/429/402/401/403/
  5xx/超时自动切换下一家直至主力；敏感任务只走 allow_sensitive 条目。
- v1.5.7 自动调配：POST /api/model-pool/entries/{id}/refresh-models
  拉取 GET {base}/models 可用模型并缓存（失败如实报错保留旧缓存）；
  POST .../entries/{id}/lock {locked_model} 手动锁定/解锁（空=解锁）；
  settings 增 auto_dispatch（默认开）。调配按任务类型（简单/复杂/
  代码/文档/视频）+ 成本/额度/限速启发式选模型，失败切换备用模型
  与主力，敏感只主力硬规则不变；实际模型与理由记任务
  model_dispatch、模型池 last_dispatch 与事件日志。test 可带
  {category} 指定任务类型，返回 model/category_label/dispatch_reason。

## 能力包库（v1.2.0，v1.2.1 增视频制作分类）
- GET /api/capabilities?q=&category= 目录（含安装状态与赋予记录）
- POST /api/capabilities/recommend {text, roles} 白话自动匹配推荐
- POST /api/capabilities/{id}/install {confirm} 工具型一键安装（先确认）
- POST /api/capabilities/custom {url} GitHub 链接新增（核查许可证）
- GET/POST/DELETE /api/lines/{id}/capabilities 线岗位赋予/移除能力包
- 新建线 create 可带 capability_packs:[{pack_id, role}]

### v1.2.1 补充
- 能力包新增 `video` 视频制作分类（8 包）；每包含 `skill_five`
  五部分：professional_knowledge / tool_skills / deliverable_template /
  quality_checklist / pitfalls。
- 岗位生成结果每岗含 `why`/`why_text`（为什么这么设置：解决问题、
  缺了会怎样、上下游、目标关联，规则生成如实标注）与
  `builtin_skills`（五部分）；保存岗位后经 capability_pack 持久化，
  列表接口回显 why/why_text/builtin_skills。


## 产出质量门禁（v1.2.2）

- `GET /api/quality/standards`：返回质量档位（标准 70/高级 85/旗舰 92，含成本提示）、文档模板库（方案/招投标/报告/报价/合同）、各交付物类型质量标准。
- `POST /api/quality/sample-document`：body 可带 `kind`，生成高级排版样品 HTML 并返回 `html/path/name/quality`。
- 建线 payload 可带 `quality_tier`（standard/premium/flagship，默认 premium），写入线宪章并注入执行上下文。
- 任务回执自动评估产物并落库 `task.quality`（score/threshold/passed/grade/type/tier/issues/checks/source，规则评分非 AI 判断）；低于阈值时审查通过被拒绝（400），须打回重做；低分联动自学习样本与规则。

## 开源集成（v1.3.0）

- GET /api/integrations 集成总状态（各模块开关/真实安装状态/许可证/说明）
- POST /api/integrations/settings {skill_md|mcp_market|mem0|openhands|local_models:bool, router_backend:builtin|litellm}
- POST /api/integrations/install {module:litellm|mem0|openhands, confirm} 先明示来源/许可证/风险，确认后装到隔离目录
- GET /api/capabilities/{id}/skill-md 导出标准 SKILL.md；POST /api/capabilities/import-skill {content, confirm} 校验+风险扫描后导入
- GET /api/mcp/search?q=&online=1|0 精选目录（离线）+ 官方 MCP Registry 在线搜索，失败兜底精选并如实标注
- POST /api/mcp/install {server, confirm, env} 明示 npx/uvx 命令/来源/权限后装到隔离目录；POST /api/mcp/probe {server_id} stdio JSON-RPC 真实握手+tools/list
- POST /api/mcp/assign {server_id, line_id, role} 赋予岗位并注入执行上下文
- GET /api/integrations/local-models 检测 Ollama(11434)/Jan(1337)；POST .../local-models/add {provider, model} 加入模型池免费条目（敏感仍只走主力）
- POST /api/integrations/mem0/add|search {text|query}（启用且已装才可用，数据本地）
- POST /api/integrations/openhands/run {line_id, task} 先建审批单，批准后一次性放行、在本线目录执行

## 自动安装模式（v1.3.1）

- 设置开关 `auto_install`（集成设置，默认开）：建线确认能力包后，
  工具型内置包自动后台安装到隔离目录并样品测试；知识型即用；
  重型只引导；自定义包不自动安装。
- POST /api/mcp/recommend {text, roles} 建线 MCP 自动推荐（精选目录
  关键词规则）：低风险项建线后自动安装+连通测试+赋予岗位；
  中/高权限项停在待确认。
- GET /api/autoinstall?line_id= 安装任务/进度/日志/手动命令；
  POST /api/autoinstall/{job_id}/confirm 确认高权限后安装；
  POST /api/autoinstall/{job_id}/retry 失败重试；
  POST /api/autoinstall/uninstall {kind:pack|mcp, item_id} 一键卸载。
- GET /api/lines/{id}/install-status 岗位技能/MCP 安装状态；
  任务 run 前检查，未就绪 409 明确报错并触发自动安装。

## 运营中心（v1.5.0）

- GET /api/operations/overview 顶栏状态中心（就绪/执行中/待审批/今日成本/知识库量/健康度/向导/备份）
- GET|POST /api/operations/diagnostics 一键诊断（环境/Key/沙箱/依赖/知识库/模型池/磁盘/备份逐项+修复引导）
- GET|POST /api/operations/onboarding 首次运行 3 分钟向导（真实状态判定，POST {dismissed} 关闭提醒）
- GET /api/operations/costs?days=7 成本看板（按线/岗位/模型/日期 + 模型池额度估算，未知成本单独计数）
- GET /api/operations/results 结果文件清单（文档/表格文本预览）；GET /api/operations/results/file?line_id=&task_id=&name= 预览/下载（只限产物清单内）
- GET|POST /api/operations/schedules 定时任务 CRUD；DELETE /{id}；POST /{id}/run 立即派活；到点调度自动建任务单
- GET|POST /api/operations/backup 备份状态/立即备份（不含 Key）；POST /backup/restore {name,confirm} 导入新线恢复；POST /backup/settings {reminder_days}
- GET /api/operations/health 线健康度看板（规则评分，非 AI 判断）

## GitHub 全自动更新（v1.5.6）

- 自动更新默认开：启动后与每 6 小时后台检查，有新版自动下载
  校验暂存；顶部提示一键重启或下次启动自动完成。
- GET /api/update/status → 配置（repo/has_token/auto_update，
  不回显 Token）、自动状态、更新任务进度、上次检查、
  待重启应用清单、上次更新结果。
- POST /api/update/config {repo, token?, clear_token?, auto_update?} 保存
  GitHub 用户名/仓库名（默认 ckck321/smart-office-agent，容忍粘贴完整仓库地址）；Token 只存
  本机 data/update_config.json（0600）。
- POST /api/update/check → 调 GitHub Releases latest，返回
  当前/最新版本、更新说明、便携包名/大小/SHA256、能否安装。
- POST /api/update/install {confirm:true} → 异步下载便携包、
  校验 SHA256、暂存 .update/ 写 update-pending.json；关闭
  重开时启动器替换程序保留 data/knowledge，失败回滚。
  只访问 GitHub 域名，无 SHA256 拒绝安装。
- POST /api/update/restart → 写重启请求，桌面启动器关窗重启
  并自动应用已暂存新版。


## v1.7.1 新增/变更
- POST /api/model-pool/entries 保存后自动连通性检测，响应带
  `connectivity_result{ok,detail,synced_lines,corrected_model}`；
  检测通过自动同步到线，失败保留已保存条目并标原因。
- POST /api/model-pool/entries/{id}/test-connectivity 一键检测
  已保存 API；条目带 connectivity_status/label/detail/checked_at
  （saved_untested/failed/ok/expired）。
- GET /api/setup/status 的 model_api 检查识别模型池状态，
  未检测/失败时带 action 一键检测；建线自动带入已检测通过的池 API。

## v1.7.0 新增/变更
- POST /api/update/hot-apply：TierA 热升级请求（窗口不关，启动器
  停后端换 Python/static/docs 后重启后端并刷新界面；失败回滚）。
  TierB 返回拒绝并指引重启更新。GET /api/update/status 新增
  `stats`（attempts/successes/failures/hot_successes/
  success_rate_label）与 pending 的 `tier/changed_count`。
- 模型池条目新增 `price_input_cny_per_m/price_output_cny_per_m`；
  available_models 每项带 `chat_capable`（非对话模型不参与调配）；
  usage_today 带 `cost_cny/cost_unknown_requests`。任务 input 可带
  `sensitive:true` 强制只走主力；未标记时按内容关键词判定，
  dispatch_info 带 `sensitive_reason`。

## v1.7.2 新增/变更

- 热升级后后端版本高于壳版本时正常启动，标题同步后端版本；后端崩溃自动恢复。
