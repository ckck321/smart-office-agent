# 独立专家审核 A：架构 / 安全 / 数据隔离 / 权限

审核日期：2026-12-29。审核员与开发团队分离；本报告只提问题与修复建议，未直接改代码。

## 审核方法与边界

- 实际阅读：`progress.md`、`docs/API.md`、`app/*.py`（server/store/tasks/approvals/guardrails/invoice/deerflow_adapter）、`run.py`、`tests/test_backend.py`、`static/app.js`、`packaging/*`。
- 实际运行：`python3 -m unittest discover -s tests -v` → **21 个测试全部通过（4.4s）**。
- 实际起服务冒烟：`python3 run.py --port 18765 --data-dir <临时目录>`，`ss` 确认只监听 `127.0.0.1:18765`，请求 `/` 与 `/api/setup/status` 后杀掉，确认端口释放。
- 独立探针脚本（临时目录数据，不污染项目 `data/`）：对门禁、CSRF 形态请求、跨线共享、审批竞态、并发执行、check-model（本地 stub 模型端点）、路径穿越、SQL 注入、预算边界等逐项复现。探针中对 DeerFlow 适配层/健康检测的替身仅用于隔离验证本软件逻辑，**未执行 `vendor/deer-flow` 内任何代码、脚本或 Makefile，未对该目录做 git 操作**；vendor 仅 plain read 核对结构（LICENSE 为 MIT、backend/frontend/config.example.yaml 存在、config_version=72 与适配层硬编码一致、Makefile 有 docker-start 目标）。
- 环境限制：本机无 Docker、无真实 API Key、非 Windows。DeerFlow 真实执行、Docker 沙箱隔离、Windows 安装包均无法在此实证，相关结论基于代码路径分析，已在条目中标注。

## 结论摘要

基础隔离与门禁的骨架是真的：每线独立目录+独立 SQLite、正常任务未就绪返回 409、删线/转交/共享在正常路径下批准前不执行、Key 掩码与导出不含明文、静态路径穿越与 SQL 注入未攻破。

但存在 **6 个阻断问题**，在修复前不能宣称"完整功能/不降级"、更不能对外出售：DeerFlow 任务提交实质是写文件而非真实调用智能体且多线共用同一服务；本地 API 无任何 CSRF/来源防护，任意网站可盲打删线/改配置；发票任务无数据时自动用样品数据完成任务；回执接口可无执行直接把任务变 done；共享可把含明文 Key 的 config.json 复制到其他线；审批与任务执行均有竞态可重复执行/重复计费。

问题计数：**阻断 6 / 重要 10 / 一般 6 / 建议 6**。

---

## 阻断

### B1. DeerFlow 任务"提交"只是写一个 JSON 文件，未真实调用智能体；且多线共用同一服务，隔离失效

- 位置：`app/deerflow_adapter.py:140-163`（run_task）、`:103-138`（health_check/start_service）、`:76-100`（prepare_line_home）。
- 证据：
  - `run_task` 门禁通过后只做两件事：健康检测不过则 `make docker-start`，然后把任务单写成 `<线>/deerflow-home/task-<id>.json`，随即返回 `status=running` 与文案"任务已提交 DeerFlow 真实执行，请在 DeerFlow 界面查看过程"。全程没有任何对 DeerFlow API（建 thread/run 等）的 HTTP 调用；plain read vendor 文档亦未发现"监听 task-*.json 文件"的约定。探针以替身绕过门禁/健康检测后实测：返回 running，home 目录里只有 `task-task-xyz.json` 与 `mla-line-config.json` 两个文件。
  - `prepare_line_home` 只写 `mla-line-config.json`（注释自承"config.yaml 由首次启动向导按官方示例生成"，但向导并无此逻辑）；DeerFlow 实际读取的是 `config.yaml`（vendor config.example.yaml 头部说明，查找顺序含 `$DEER_FLOW_HOME/config.yaml`）。即生成的配置 DeerFlow 根本不读，模型配置不会生效。
  - 服务是全局单例：`DEERFLOW_URL` 固定 `http://127.0.0.1:2026`，`start_service` 在共享的 `VENDOR_DIR` 里跑 make，`DEER_FLOW_HOME` 只在首次启动时按那条线注入；第二条线执行时 `health_check` 已通过便跳过启动，直接把任务文件写进自己的 home——运行中的服务绑的是第一条线的 home/模型/Key，第二条线的任务永远不会被它看到，却同样返回"已提交真实执行"。这是跨线串扰 + 假装跑通的组合。
  - `start_service` 依赖 `make`，但设置向导不检测 make，Windows 默认无 make；打包目标恰是 Windows exe。
  - 适配层从不返回 `cost_cny`，`app/server.py` 仅在 result 带成本时记账，故真实 DeerFlow 任务成本恒为 0，日预算护栏对真实执行不起作用（与 B6 竞态叠加更危险）。
- 影响：用户以为任务在智能体里跑，实际无人执行；多线"独立运营、默认隔离"在执行层不成立；预算护栏形同虚设。直接违反"不能降级/绝不假装跑通"硬性要求。
- 修复建议：按 DeerFlow 官方 API 真实建会话/提交 run 并回收结果（或明确标注"尚未接通"并保持门禁关闭，宁可不能用不可假装）；按线隔离服务实例（独立端口/容器/DEER_FLOW_HOME）或证明单服务多租户隔离（独立 thread/user/workspace 且模型配置按线生效）；生成真正的 `config.yaml`（Key 用 `$ENV` 引用）并在启动前校验；向导增加 make/运行时检测或改走 `docker compose` 直调；从 DeerFlow token 用量回收真实成本记账。

### B2. 本地 API 无鉴权、无 CSRF/Origin/Host 防护：任意网站可盲打删线、改模型配置、批审批

- 位置：`app/server.py` 全部路由（`_dispatch/_api`，约 380-590 行）；`_read_json` 不校验 Content-Type；响应无 CSP/X-Frame-Options/X-Content-Type-Options。
- 证据：实测（真实 run.py 服务 + 探针）以跨站形态请求 `POST /api/lines`，带 `Origin: https://evil.example`、`Content-Type: text/plain`（浏览器简单请求、无预检），返回 201 成功建线。浏览器跨源读不到响应，但所有状态变更接口都可盲打：建删线审批→批准（两步都在同一恶意页面完成）、`PUT /api/lines/{id}` 改 base_url 而保留原 Key（下次执行 Key 被发往攻击者端点）、批准 payment/publish、跨线转交、改预算等。Host 头不校验，DNS rebinding 同样可达。界面可被任意站点 iframe 嵌套点击劫持（无 X-Frame-Options/CSP）。
- 影响："只监听 127.0.0.1"只防局域网，不防用户浏览器里打开的任意网页。软件持有模型 Key 与删线能力，这是出售级产品必须堵的洞。
- 修复建议：启动时生成随机本地令牌，界面通过同源注入携带、API 校验；或至少校验 Origin/Referer 与 Host 白名单（127.0.0.1:port/localhost）、要求自定义请求头触发预检并拒绝跨源；加 CSP、X-Frame-Options: DENY、X-Content-Type-Options: nosniff。删除/批准等高风险动作再加二次确认令牌。

### B3. 发票任务无真实数据时自动用内置样品完成任务；模板可切换、关键词触发，绕过门禁与停线状态

- 位置：`app/server.py:190-191`（发票分支在 setup 门禁与"线须 running"检查之前）、`:271-310`（`_is_invoice_task` 关键词匹配、`use_sample = records is None`）；`app/store.py` update_line 允许改 template。
- 证据：探针实测——未就绪（无 Docker/无 Key）、线为 stopped 时，建发票线任务"处理客户真实发票台账"（不带 records）点 run，返回 200，任务进入 review，摘要"本地发票校验引擎完成：共 8 张…使用内置样品票据"。另实测：blank 线经 PUT 改 template=invoice_ocr 后，标题含"发票"的任务同样 200 执行。摘要里虽标注样品，但任务状态机把它当作该客户任务的交付物推进到待审查/可审查通过，与真实数据任务无区别。
- 影响：样品数据冒充客户任务结果的路径真实存在，正是用户明令禁止的"模拟结果冒充真实执行"；且绕过停线（预算自动停线后发票任务仍可跑，虽不花钱但破坏停线语义）。
- 修复建议：任务执行只认显式 `input.records`；无 records 返回 400/409 明确报错，样品只能走 `/api/sample/invoice-ledger/run` 自检入口且不挂任务单；发票分支同样检查线 running；template 创建后不可改或改模板走审批并留痕；触发条件改为显式任务类型字段而非标题关键词。

### B4. 回执接口可无任何执行把任务推进到 done，与真实完成不可区分

- 位置：`app/tasks.py:192-201`（submit_receipt 允许 pending→review，注释称"人工已执行"）；`app/server.py` receipt/review 路由无门禁、无执行凭证校验。
- 证据：探针实测——未就绪状态下普通任务未 run，直接 POST receipt {summary:"我假装做完了", artifacts:["/etc/passwd"]} → review，再 review approved → done。artifacts 任意绝对路径被登记，`GET .../artifacts` 还回显 `/etc/passwd` 的大小/修改时间/存在性（任意文件元数据探测）。
- 影响：任何能调 API 者（含 B2 的跨站盲打、误操作）可伪造完成记录；看板/审查无法区分智能体执行、本地引擎、人工回执、伪造回执。审计可信度归零。
- 修复建议：receipt 仅允许 running 状态且须携带执行凭证（run 时发的一次性 token/DeerFlow run id）；确需人工回执的，单设"人工回执"类型并在任务/看板/日志中显式标注、走审批；artifacts 路径必须位于该线 artifacts 目录内，越界拒绝。

### B5. 共享素材可复制含明文 Key 的 config.json 与整库 line.db，击穿线隔离与密钥隔离

- 位置：`app/approvals.py:113-124`（`_resolve_share_source` 只校验位于来源线目录内，无敏感文件黑名单）；审批界面 `static/app.js:844-856` 不展示 payload 中的 from/to/line_id（见 I3），批准者看不清共享的到底是什么。
- 证据：探针实测——`POST /api/interactions/share {path:"config.json"}` 返回 201，批准后目标线 `artifacts/shared/config.json` 内含明文 `sk-SECRETKEY123456`；`path:"line.db"` 同样 201（整线任务/记忆/成本/日志可整库外带）。路径穿越与符号链接逃逸则被正确拦截（`../../../../etc/passwd`、指向 /etc/hosts 的软链均 400）。
- 影响：一条线被攻陷/误批即可拿到另一条线的模型 Key 与全部数据；"默认隔离"承诺失效。出售场景下客户数据与 Key 混线是事故级问题。
- 修复建议：共享源白名单限定 `artifacts/` 子目录（且排除 shared 回流），硬拒绝 config.json、line.db、deerflow-home 等；审批单界面完整展示来源线、目标线、绝对路径、文件大小/哈希；共享副本登记来源与过期/撤销机制。

### B6. 审批与任务执行无原子状态迁移：并发可重复批准、重复执行、重复计费

- 位置：`app/approvals.py:209-225`（approve 先读状态、再执行、后更新，无 CAS/锁）；`app/server.py:175-270`（run_task 先查 pending、后置 running）；服务为 ThreadingHTTPServer 多线程。
- 证据：探针实测——同一跨线转交审批 8 线程并发 approve，**8 次全部成功，目标线生成 8 个相同任务**；同一任务 4 线程并发 run（适配层替身），适配层被调用 4 次、成本记 4 笔（spent=8.0，应为 2.0），多余线程在回执阶段报错但钱已花。双击批准按钮、前端重试、恶意跨站连打（B2）都能触发；delete/payment 类重复执行后果更重。
- 影响：审批"批准后才执行、只执行一次"语义不成立；预算与成本账不可信。
- 修复建议：状态迁移用原子 UPDATE（`WHERE status='pending'` 并检查 rowcount）或全局/按单锁；执行动作加幂等键；run_task 同理以 `pending/rejected→running` 原子抢占为准，抢不到返回 409。

---

## 重要

### I1. 设置向导"就绪"判定与适配层门禁不一致，可假就绪；模型验证是"任意一条线"且结论永不过期

- 位置：`app/server.py:56-115` vs `app/deerflow_adapter.py:32-73`。
- 证据：探针实测——vendor 目录只放一个 LICENSE 文件，setup 的 deerflow_vendor 即 ok=True，而适配层 vendor_status 为 False；伪造 docker 命令存在但 `docker info` 失败时，setup 的 docker ok=True，适配层为 False；model_api 只要求任意一条线 verified，执行某条未验证的线时适配层只查"配置齐全"（base_url/model/has_key）不查 verified。verified 结论落库后永不复检，Key 被吊销/服务下线后向导仍显示就绪（改配置会作废，这点是对的）。
- 影响：界面解锁、用户以为就绪，执行时才被适配层 409 挡回，或拿着未验证的错 Key 真跑扣费。门禁可信度受损。
- 修复建议：setup 与适配层共用同一套检测函数；docker 必须 `docker info` 成功；vendor 校验关键路径清单（backend/frontend/config.example/LICENSE）；执行门禁按"本线 verified"判定；verified 设有效期或执行前轻量复检。

### I2. check-model 可被用作 SSRF 且把 Key 发给重定向目标；检测失败还会覆盖/清空已保存的好配置

- 位置：`app/server.py:117-163`（check_model）、check-model 路由保存逻辑（约 470-485 行）。
- 证据：探针实测——base_url 指向 `http://127.0.0.1:<内部端口>/admin/internal`，服务真实发出 `GET /admin/internal/models` 并带 `Authorization: Bearer <Key>`；目标返回 200 非 JSON 也判定 ok=True；302 重定向到另一端口后，Authorization 头被原样转发到重定向目标；http 明文 base_url 不警告，Key 可明文过网。更糟：对已验证的线发起一次失败检测（空 Key、错地址），接口仍"saved":true，把已保存的 base_url/model/api_key 覆盖为空、verified 清除——一次误操作毁掉好配置。
- 影响：结合 B2，恶意页面可借本机服务探测内网并外带 Key 到指定端点；正常用户也会被失败检测坑。
- 修复建议：默认拒绝私网/回环 base_url（本地模型场景需显式勾选"本地端点"并警告）；禁用或校验重定向（跨源不转发 Authorization）；非 https 且非回环时强警告/拒绝；200 必须解析出模型列表且包含目标模型才算通过；检测失败不保存、不覆盖，保存与检测拆成两步并要求确认。

### I3. 审批体系可绕过申请校验直创审批单；发布/付款/外发无执行器但界面称"已批准并执行"；审批界面不展示关键信息

- 位置：`app/server.py` `POST /api/approvals` 直通 `approvals.create_approval`；`app/approvals.py:195-206`（publish/payment/send_external 只记 authorized）；`static/app.js:855`（读 `a.from_line` 而非 `a.payload.from_line`，恒显示"— → —"）、`:880`（toast"已批准并执行"）。
- 证据：探针实测——直创 cross_line 审批单填不存在的 from_line，批准成功并在目标线建任务，绕过 request_transfer 的同线/存在性校验；payment 审批批准后仅返回 authorized 说明，无任何付款动作，但前端提示"已批准并执行"。删线审批在界面上内容列为"—"、来源目标为"— → —"，批准者不知道删的是哪条线。
- 影响：审批作为安全边界被直创接口掏空；用户对发布/付款形成"已执行"误判；盲批删线可误删。
- 修复建议：删除通用直创接口或按 type 做与 request_* 等价的校验；无执行器的类型在界面与结果中明示"仅授权记录、未执行"，或补齐执行器再上线；审批列表完整展示 payload 关键字段（线名、路径、金额、摘要）。

### I4. 审批执行失败语义不完整：部分执行后审批单永久卡死 pending

- 位置：`app/approvals.py:152-225`、`app/store.py:365-382`（delete_line 先删 DB 记录提交、再 rmtree）。
- 证据：探针以替身模拟 rmtree 失败：approve 抛 OSError，线注册表已删、目录仍在、审批单保持 pending；重试 approve 因"线不存在"抛 KeyError，审批单永远 pending 无法了结。share 同理先 copyfile 后登记，登记失败则文件已复制但无授权记录、重试覆盖。cross_line 建任务成功但日志失败也会重复建任务（与 B6 叠加）。
- 影响：数据处于半删/半共享状态且无恢复路径，看板待审批数失真。
- 修复建议：执行动作设计为可重入/幂等（删线先移入回收站目录再删注册表，失败可回滚或续删）；审批单增加 failed 状态与失败原因、允许人工关闭；多步动作记录进度。

### I5. 权限开关是假功能；克隆静默复制 Key 与验证结论；预算可被设为 0/无穷大关闭护栏

- 位置：`static/app.js:42-47,551-578`（PERMISSIONS 开关提交 permissions/acceptance）；`app/store.py` update_line 完全忽略 permissions/acceptance 字段；`app/store.py:333-348` clone_line；预算校验仅 `>=0`。
- 证据：探针实测——PUT 带 permissions/acceptance 返回 200，但 GET 回读两者均为 null，界面却提示"线设置已保存"，重开线开关全部复位；克隆线 has_api_key=True 且掩码与原线相同、verified 一并复制，无任何提示/审批；budget_daily_cny 传 Inf 返回 201 且预算为 inf（护栏永不触发），传 0 为"无上限"且无警告，改预算/改模板/改模型均不走审批。
- 影响：用户以为关掉了联网/代码执行/跨线权限，实际后端根本不存不执行——权限类假功能比没有更危险；Key 在不知情下扩散到副本线。
- 修复建议：权限字段落库并在执行层真正强制（或先从界面移除，未实现不展示）；克隆默认不复制 Key（或弹窗明示并确认）；预算上限设合理最大值、0/关闭护栏需二次确认并留痕；敏感配置变更记审计日志。

### I6. 输入校验与资源限制不足：无请求体上限/超时，异常输入返回 500

- 位置：`app/server.py:359-372`（_read_json 按 Content-Length 全量读入内存）；ThreadingHTTPServer 无线程上限、handler 无 socket 超时；各字段无长度上限。
- 证据：探针实测——budget 传 NaN 返回 500；岗位卡 id 重复返回 500 IntegrityError（好在事务回滚、原岗位卡未丢）；name 传数组被 str() 成 `"['x']"` 存入；budget 传字符串返回英文 float 报错。Content-Length 巨大/慢速发送可长期占用线程与内存（代码审查结论，未做压力实测以免影响本机）。
- 影响：本机内存紧张环境下易被大请求打挂；500 与英文报错损害可售品质。
- 修复建议：请求体上限（如 2MB，超限 413）、读超时、线程池上限；数值字段校验有限数（拒 NaN/Inf）；字符串字段类型与长度校验；唯一约束冲突转 400 中文提示。

### I7. 数据落盘权限与位置：仅 config.json 是 600，目录/数据库靠 umask；默认数据在安装目录内，卸载留 Key

- 位置：`app/store.py:129-141`（write_config）、`default_data_dir`（项目 data/）；`packaging/installer.iss` UninstallDelete 只删 logs。
- 证据：探针实测权限——config.json 0o600 ✓，但线目录/数据目录 0o770、global.db/line.db 0o640（随 umask 变化，其他本机用户可读任务/成本/日志）；write_config 先截断后 chmod，已有宽权限文件存在短暂窗口，且跟随符号链接（config.json 被换成软链可截断目标文件）；Windows 上 chmod 600 基本无效，靠 ACL 而安装脚本未设置。打包后默认数据目录位于安装目录 `_internal/data`（PyInstaller onedir 布局推断），装到 Program Files 时不可写、升级/卸载语义混乱；卸载默认保留数据即保留明文 Key 在原地，用户不知情。
- 影响：多用户机器上数据泄露；出售后客户换机/卸载残留 Key 是合规风险。
- 修复建议：数据目录默认放用户目录（%LOCALAPPDATA%/~/Library 等）并在向导明示路径；目录 700、DB 600，Windows 设 ACL；Key 优先走系统凭据库（DPAPI/Keychain）；卸载提供"同时删除数据与 Key"选项；write_config 用 O_NOFOLLOW/先建临时文件再原子改名。

### I8. 打包可把开发机密钥打进安装包；XLSX 在打包版永远缺失；构建不可复现、无产物冒烟

- 位置：`packaging/app.spec:55`（打包 progress.md 内部开发记录）、`:66-80`（vendor 全量 walk，排除表不含 .env/config.yaml/.deer-flow/*.key）、`:96` hiddenimports 无 openpyxl；`packaging/build_*.sh/.bat` pip 未锁版本、无测试/冒烟步骤。
- 证据：按 spec 逻辑实测统计——vendor 将打入 4866 个文件、95.3MB，当前含 .env.example（无真实 .env/config.yaml，属侥幸）；一旦开发机在 vendor 里跑过 DeerFlow 生成 .env/config.yaml/.deer-flow，真实 Key 与运行数据会被打进对外安装包。spec 前置检查只要求 LICENSE 存在，不查 backend/frontend/config.example，比适配层还松（与 I1 同源）。后端零依赖导致打包版无 openpyxl，样品台账永远只有 CSV，与 API.md"产出台账 CSV/XLSX"不符——虽有如实标注，但按用户"不降级"标准属功能缺口。构建脚本 `pip install pyinstaller>=6,<7` 与升级 pip 均未锁版/校验和，无构建后启动冒烟与签名步骤（README 有签名说明但脚本不执行）。
- 影响：出售时一次误打包即泄露自有 Key；客户拿到与文档不符的功能；构建结果不可复现。
- 修复建议：vendor 打包改白名单并硬排除 .env*（.example 除外）、config.yaml、.deer-flow、*.key/*.pem、credentials*，打包前扫描疑似密钥并中止；不打包 progress.md；openpyxl 正式内置并声明许可（COMPONENTS 已列候选）；锁 PyInstaller 版本、构建后自动跑测试+起服务冒烟；出售前签名纳入流水线。

### I9. 适配层进程与任务生命周期粗糙：启动进程成孤儿、管道可堵死、任务卡 running 无回收

- 位置：`app/deerflow_adapter.py:111-138`（Popen 后不保存句柄、无 stop_service、stdout=PIPE 健康后无人排空、超时不杀进程）；`app/server.py` run 后 running 状态无超时/取消/重启恢复。
- 证据：代码审查——make/docker 输出持续写入 PIPE，64KB 缓冲写满后子进程阻塞，服务假死；软件退出不停止 DeerFlow，Key 仍留在其进程环境中；health_check 只认"任意服务返回 2xx"（探针证实 404 返回 ok=False，但任意 200 服务会被误认作 DeerFlow，DEERFLOW_URL 还可被环境变量指向远程）。任务提交后若回执永不来，任务永久 running、不可重跑（run 返回 409），重启软件也不恢复。
- 影响：长时运行稳定性与可运维性差；误认服务导致任务发往错误进程。
- 修复建议：子进程输出重定向到日志文件、保存句柄并随软件退出清理、提供 stop；健康检测校验 DeerFlow 身份特征（特定端点/响应字段）；任务 running 超时标记与人工重置入口；启动时扫描并提示遗留 running 任务。

### I10. 台账 CSV/XLSX 公式注入；发票数值校验可放过 NaN 行

- 位置：`app/invoice.py` write_ledger 直接写原始字符串；validate_records 数值处理。
- 证据：探针实测——vendor=`=2+5+cmd|' /C calc'!A0`、item=`@SUM(1+1)` 原样写入 CSV，Excel 打开可触发公式执行；qty=NaN 的记录 anomalies 为空、被计为 clean 行，expected_total=NaN。
- 影响：样品线正是要交付客户台账的场景，公式注入可让客户打开文件即中招；NaN 行冒充正常行损害校验可信度。
- 修复建议：CSV/XLSX 导出对以 `= + - @ \t \r` 开头的单元格加单引号前缀或空格转义；数值入口拒绝 NaN/Inf 并标记异常；税率/金额做合理域校验（见 G5）。

---

## 一般

- G1 错误语义：多处 500 本应 400（NaN 预算、岗位卡 id 重复），部分错误信息为英文（float 转换），KeyError 信息带引号。统一异常映射与中文文案。
- G2 类型宽松：name/goal 等字段任意类型被 str() 强转存入（数组变 `"['x']"`）；roles sort 非数字会抛错。补类型校验与长度上限（与 I6 一并）。
- G3 SQLite 使用：`with conn` 不关闭连接（靠 GC），无 WAL，list_lines 对每线单独查 spent_today（N+1）；并发写靠 busy_timeout 5 秒硬扛，超时即 500。建议连接上下文管理器关闭、开 WAL、聚合查询。
- G4 HTTP 细节：响应带 `Server: BaseHTTP/0.6 Python/3.12.3` 版本指纹；静态文件无 Cache-Control；HEAD/OPTIONS 返回默认 501 HTML。出售版应收敛。
- G5 发票校验健全性：税率传 13（而非 0.13）不提示、负数量/负金额不标记、重复发票号大小写/全半角不归一。样品数据下结论正确，但真实客户数据需补。
- G6 包体积：vendor 全量 4866 文件/95.3MB 进安装包（含 frontend 源码、tests、samples），安装慢、杀毒扫描面大。按运行必需裁剪并做清单化（与 I8 白名单一并）。

## 建议

- S1 密钥管理升级：系统凭据库（Windows DPAPI）存 Key，config.json 只存引用；掩码只露尾 2 位即可（现露首尾各 2 位）。
- S2 审计日志防篡改：结构化日志加哈希链，审批/配置变更/执行全留痕，支持导出审计包——出售给客户做账场景是卖点。
- S3 vendor 供应链：记录 DeerFlow 上游 commit 与文件清单哈希，启动/打包时校验完整性；THIRD_PARTY_NOTICES 与实际打包清单自动对账；生成 SBOM。
- S4 补安全回归测试：CSRF/Origin、共享黑名单、审批/执行竞态、门禁按线判定、check-model 重定向与失败不覆盖、CSV 公式注入、NaN/Inf 输入——本报告每条阻断/重要都应有一条测试锁死。
- S5 幂等与恢复：所有状态变更接口支持幂等键；数据目录定期自动备份与一键恢复；删线先入回收站保留期。
- S6 出售前清单：代码签名、隐私说明（数据/Key 存放位置与删除方式）、Docker Desktop 许可提示、DeerFlow 商标使用边界（COMPONENTS 已提及，需法务确认）。

---

## 已验证无问题项（方法）

| 项 | 结论 | 方法 |
|---|---|---|
| 只监听 127.0.0.1 | ✓ | 真实起 run.py，ss 确认 127.0.0.1:18765；make_server 对非 127.0.0.1 host 直接抛错 |
| 未就绪任务执行门禁 | ✓（普通任务） | 探针+单测：409 带 missing 清单，任务保持 pending 未被假装执行 |
| 删线/转交/共享批准前不执行 | ✓（正常路径） | 单测+探针：DELETE 返回 409 生成审批单、批准前线/任务/共享均不存在；拒绝后不产生副作用 |
| 线隔离（目录/DB/任务/成本/日志） | ✓ | 单测 test_isolation；克隆不复制任务/成本 |
| Key 掩码/导出/导入 | ✓ | 单测+探针：GET 只回 `sk****56`，导出 JSON 无明文且无 api_key 字段，导入忽略明文 Key 且未验证 |
| config.json 权限 600 | ✓（Linux） | 单测+探针 stat 实测 0o600 |
| check-model 真实请求 | ✓ | 本地 stub 实测收到 GET /v1/models 与 Bearer 头；模型不存在/连不上如实报失败；响应不回显 Key |
| HTTP 日志不泄 Key | ✓ | log_message 只记方法与去 query 路径；探针服务日志无 Key |
| 静态文件路径穿越 | ✓ | 探针 5 种变体（../、%2e%2e、..%2f）全部 404；resolve+parents 校验写法正确 |
| SQL 注入 | ✓ | 全部参数化（f-string 仅拼白名单列名）；探针注入 line id/status/线名均未攻破 |
| 共享路径越界/软链逃逸 | ✓ | 探针：线目录外路径与指向 /etc/hosts 的软链均 400（但线目录内敏感文件未拦，见 B5） |
| 预算超限自动停线 | ✓（记账后） | 单测：超限 auto_stopped、ensure_can_run 抛 BudgetExceeded；但真实 DeerFlow 成本恒 0，见 B1 |
| 样品台账标注 | ✓ | engine=local_invoice_validator、界面与结果明示非智能体执行、3 类异常（重复/税率缺失/金额不勾稽 140.45 vs 150.00）校验正确 |
| 适配层缺失不假装成功 | ✓ | 单测：load_adapter 失败返回 503，任务保持 pending |
| 产品代码无模拟模式 | ✓（grep） | app/ 与 static/ 无 mock/fake 运行路径，替身只在 tests；但 B1/B3/B4 构成事实上的假装跑通路径 |
| vendor 完整性（现状） | ✓ | plain read：LICENSE(MIT)、backend/、frontend/、config.example.yaml 存在，config_version=72 与适配层一致；但检测逻辑过松，见 I1 |
| 前端 XSS 转义 | ✓ | app.js esc() 覆盖主要用户字段渲染（线名/任务/审批等） |

## 未能验证项（如实标注）

- DeerFlow 真实任务执行与 Docker 沙箱隔离：本机无 Docker/API Key，且按要求未执行 vendor 代码。B1 结论基于适配层代码路径，修复后需在装 Docker+真实 Key 的机器上端到端复验（任务真进 DeerFlow、产物真回收、成本真记账、多线真隔离）。
- Windows 实机：exe 构建、安装/卸载、ACL 权限、make 缺失影响、数据目录可写性均未实测。
- 大请求/慢连接的实际影响（I6）：仅代码审查，未做压力测试。
