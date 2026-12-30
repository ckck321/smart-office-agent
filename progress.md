# 多线 Agent 桌面软件 — 开发进度

## 目标
exe 形态软件，内置 DeerFlow（MIT）+ 优秀开源组件优化；多条线独立运营、人工独立设置、默认隔离、授权后可交互；先自己用，合适了再卖。

## 硬性验收标准（用户追加）
- **不能出现降级情况**：不接受降级/模拟模式作为交付形态。完整功能：DeerFlow 完整集成、多线隔离与交互、沙箱、记忆、技能、审批、预算护栏按完整版实现。
- 前提缺失（模型 API Key、沙箱未就绪、Windows 环境）时：首次设置向导引导补齐 + 真实连通性检测；未补齐明确报错停在设置环节，绝不假装跑通、不用模拟结果冒充真实执行。
- 模拟只能用于自动化测试替身，不能作为用户可见运行模式。
- 打包尽量内置/自动检测运行时依赖；无法内置的（模型账号；Docker 本体仅 Docker 沙箱模式需要）在安装/首次启动检测并给补齐路径。
- 最终报告单列：完整功能清单、每项验证证据、仍需用户 Windows + 真实 API Key 才能完成的最终验证项。未验证如实标注，但不做成产品降级功能。

## 环境事实
- Linux VM，Python 3.12、Node 24、git 可用；无 Docker；内存紧张（可用约 0.46GiB）；磁盘充足。
- 无模型 API Key，不索要、不写密钥。
- DeerFlow 浅克隆进行中（vendor/deer-flow）。

## 架构决策
- 后端：Python 标准库（http.server + sqlite3），零第三方运行时依赖，保证 PyInstaller 打包可靠、内存占用低。
- 前端：原生 HTML/CSS/JS 中文界面，本地 Web UI 作为桌面壳内核。
- 数据隔离：全局库只存线注册表与跨线交互/审批记录；每条线独立目录 + 独立 SQLite（任务、记忆、成本、日志）。
- DeerFlow：vendor 浅克隆 + 适配层（配置生成、进程启动器、健康检测、任务桥接）；设置向导检测沙箱模式与模型连通性，未就绪禁止进入执行。
- 样品线：文档/OCR 发票台账，本地确定性校验引擎真实运行（非模拟），产出台账与异常清单。
- 打包：PyInstaller spec + Inno Setup 脚本 + 构建说明；Linux 本机验证启动与测试，Windows 构建标注待实机验证。

## 状态
- [x] 读设计方案与框架对比
- [x] DeerFlow 浅克隆与许可证核查
- [x] 后端核心（多线/任务/审批/预算/日志/导出导入/设置向导门禁）
- [x] 前端中文界面
- [x] DeerFlow 适配层 + 样品线引擎
- [x] 打包脚本与说明
- [x] 自动化测试全绿 + 样品端到端
- [x] 专家审核 x2（架构安全 / 产品价值）→ 修 bug / 实施优化 → 复测
- [x] 最终报告

## 阻塞/待最终验证（非降级，是验证条件）
- 真实模型 API Key 下的 DeerFlow 真实任务执行（本机无 Key）。
- Windows 实机安装包构建与安装/卸载验证（本机 Linux）。
- 本地沙箱真实执行验证（Windows+真实Key）；Docker 沙箱为可选增强，选用时再验其隔离。

## 下一步
派子智能体并行：后端核心、前端界面、打包与组件核查；协调者做 DeerFlow 集成与集成验收。

## 完成记录
- 43 测试全绿，样品端到端实测，专家审核 x2 完成，阻断/重要项修复复测。详见 docs/FINAL-REPORT.md。
- 待最终验证：本地沙箱真实执行验证（Windows+真实Key）与 exe 实机构建；Docker 为可选增强。

## UI 升级（2026-12-29，用户追加要求）
- [x] 3D 办公室：Three.js 0.188.0 本地内置（MIT，743KB，离线无 CDN）；左线导航/中3D场景/右详情/底时间线/顶全局状态
- [x] 岗位不固定：实际几个岗位显示几个工位/形象/状态卡，增删实时增减，1/4/8 岗截图验证
- [x] 形象区分：总控耳麦/研究眼镜长发/制作鸭舌帽/审查围巾 + 自定义岗位自动配色配饰，可在岗位设置选形象/配色
- [x] 忙碌动画绑定真实状态（/api/office/status 推导 busy/attention/failed/celebrate/queued/idle/offline），不假忙碌
- [x] 岗位制定向导：模板库/复制/自定义，字段含职责/不负责/输入/交付物/工具/权限边界/验收/汇报/形象；无交付物或验收不许保存
- [x] 填内容自动生成岗位：模型已验证时结构化生成（严格校验），否则按流程确定性拆分并如实标注；预览增删改名排序+流程图+3D预览，确认一键创建；已有线可补充不覆盖
- [x] 动效开关/减少动态/关3D用2D卡（信息完整）/后台暂停渲染
- [x] 测试 43 -> 63 全绿；截图 docs/ui-screenshots/（宽屏忙碌/窄窗/1岗/8岗/向导预览），控制台干净
- [x] 专家审核 x2（UI/UX 无阻断重要5；性能/安全阻断2重要6）-> 全部修复/优化 -> 复测 63 全绿，详见 docs/UI-UPGRADE-REPORT.md

## 本地沙箱 + 界面主题（2026-12-29 用户决策）
- [x] 沙箱模式选择：local 默认（LocalSandboxProvider，无需 Docker，风险勾选确认落库后解锁）/ docker 可选增强（Docker 必填检测）/ cloud 预留未接入不解锁；GET/PUT /api/setup/sandbox，切换即时判定
- [x] 护栏：mounts 只挂本线 artifacts/materials、local 禁 bash、hitl 未知工具拒绝、声明式越界请求走 sandbox_access 审批（批准前不执行、一次性放行）；DeerFlow 内部工具无本软件拦截点的边界已如实标注
- [x] 适配层按模式生成 config 与启动命令（local=make dev 本地进程+依赖预检明确报错，docker=make docker-start，cloud 报错）
- [x] 界面主题 ink/cloud/forest/sunset/system 设置向导预览卡切换，GET/PUT /api/setup/theme 落库，加载先应用防闪烁
- [x] 测试 63 -> 81 全绿（新增 test_sandbox.py 18 项）
- 待最终验证：本地沙箱真实执行验证（Windows+真实Key）；Docker 可选增强。

## v2 视觉重做 + 本地沙箱 + 多主题（2026-12-29）
- [x] 设计系统重做：四主题（墨夜/云白/森系/落日+跟随系统）设置手动切换、落库、3D氛围随主题
- [x] 3D场景/角色精致化：diorama办公室、双屏真实状态、表情发型服装分层、缓动动画
- [x] 本地沙箱：默认LocalSandboxProvider、无需Docker、风险确认落库、目录限定+审批护栏
- [x] 专家视觉审计两轮7.3→7.8 + 第三轮最小修复；81 tests全绿
- [ ] v2真机截图终验（本机Chrome被WebGL策略拦截，v2截图未产出）
- [ ] Windows实机：本地沙箱真实执行+exe构建

## 2026-12-29 便携版修复（用户实机反馈 bat/黑框/检测未通过）
- 无黑框：根目录「多线Agent.exe」（pythonw 内核+._pth+site-packages 启动器），重复双击只开浏览器；停止软件.vbs；故障排查 bat 保留；http 日志写数据目录 logs/http.log 不刷屏。
- vendor/deer-flow 全量内置便携包（排除 .git/缓存/tests），向导 DeerFlow 检测通过（解压实测）。
- 向导顶部两步引导（第1步沙箱确认/第2步填 Key）+锚点按钮+高亮；门禁未放宽。
- 便携版 46,074,786 字节 SHA256 e6bb0cffb697fe5fc27ac0e22e96b23941eda50d9321b8dfe40104573319cd3a；源码包 5,974,345 字节 SHA256 4012455e1496d6a0901674a9a37a5ed1af10c2c0d14d19d2589cf5465aabe76e；81 tests 全绿。
- 未验证：Windows 实机双击 exe、DeerFlow 后端依赖安装与真实执行。

## 2026-12-29 桌面化改造（用户对比原生便携版反馈）
- 启动器改为真 WebView2 桌面壳（go-webview2 纯 Go，MIT）：双击弹独立窗口
  （标题「多线 Agent」1440×900 可最大化、无地址栏），加载页→界面，
  关窗口停服务，单实例聚焦，缺 WebView2 运行时回退 Edge --app。
- 专属图标（三条业务线轨道+节点，16–256 多尺寸 ico）经 rsrc 嵌入 exe，
  窗口 IconId=1，favicon 同步新设计；图标附 _internal/app.ico。
- 根目录保持 exe+使用说明+_internal；便携版 49,695,657 字节
  SHA256 88e6ca0baab9e5db8c77f470fc012e4053f3e5a5cf18d057685ff7d6c8ee50ca；
  源码包 6,031,182 字节 SHA256 3cc66840ed41a47bdc6815c476ceeaec32a3f66891b3054dcca256b9689a204f；
  81 tests 全绿，Windows 实机窗口效果未验证。

## 2026-12-29 开关式体验（用户线管理截图反馈）
- 示例线开关：线管理顶部三条示例（发票台账/电商内容包/研究报告）最右侧 toggle，
  打开真实生成示例线（岗位+4 示例任务落库、运行中、一条人工执行中如实标注、
  「示例」徽标），重复打开不重复建；关闭停用并移除，含用户自加内容先确认。
  空白线保留为新建入口，右上角「＋ 新建线」醒目入口。
- 自建线线列表右侧启停开关，真实绑定 start/stop。
- 跨线交互开关：每对有向关系一行右侧 toggle，默认全关隔离；打开=人工授权，
  该方向转交/共享直接生效不再走审批单，关闭恢复隔离；发布/付款/外发/删除
  仍走审批；开关记审计日志、落库持久化（cross_links 表）。
- 新增 app/switches.py + 接口 GET /api/examples、POST /api/examples/{key}/toggle、
  GET /api/interactions/links、POST /api/interactions/link；docs/API.md 同步。
- 新增 tests/test_switches.py 12 项，全量 93 tests 全绿。
- 截图 docs/ui-screenshots/v2/lines-examples-switches.png、
  interactions-switches.png（Playwright+SwiftShader 真实运行，已看图）。

## 2026-12-29 派活入口 + 改名「智能办公室 Agent」（用户截图反馈）
- 派活入口：3D 办公室右上角醒目「＋ 派活」、岗位卡「＋ 给该岗位派活」、
  岗位详情派活按钮、任务页派活按钮；派活对话框含目的大文本框（文字/
  语音转文字 Web Speech API zh-CN 实时转写+录音状态，能力检测不支持
  如实提示）、上传资料（点击+拖拽多文件、图片缩略图、20MB/类型白名单，
  存该线 materials/ 并与任务 input.materials 关联、执行上下文引用路径）、
  常用模板一键填充、交付物格式、截止时间、优先级、预算上限、参考链接、
  总控自动拆分开关、草稿自动保存、字数/必填校验、提交去向提示。
- 任务：priority/deliverable 落库（旧库迁移补列）、cancelled 状态、
  取消/转派接口、任务列表取消/转派/打回重做、未就绪派活如实排队提示。
- 改名：界面品牌/窗口标题/exe（智能办公室Agent.exe）/压缩包/使用说明/
  README/加载页全改「智能办公室 Agent」；数据目录保持
  %APPDATA%\MultiLineAgent 不变，旧数据不丢。
- 测试 93 -> 103 全绿（新增 test_dispatch.py 10 项）；截图
  docs/ui-screenshots/v2/dispatch-dialog.png、office-renamed-dispatch.png。
- 未验证：Windows 实机窗口与 WebView2 内语音识别可用性（代码做能力
  检测，不支持时提示打字/输入法语音）；DeerFlow 真实执行依赖未预装。

## 2026-12-29 主题入口醒目化 + 软件版本号 v1.0.0（用户截图反馈）
- 主题入口：页面右上角顶栏「主题 · 当前主题名」下拉（色点+名称，
  在 3D 场景/动效开关旁，所有页面一致可见），点开列出
  墨夜/云白/森系/落日/跟随系统（色点+描述+选中勾），点选即时
  切换并落库；与设置向导主题卡共用 PUT /api/setup/theme，
  applyTheme 统一同步两处选中状态，点外/Esc 关闭。
- 版本号 v1.0.0（首个桌面版）：单一来源 app/version.py；
  显示于品牌区徽标、侧栏底部、设置向导「关于」区（软件名+
  版本+数据目录）、窗口标题与加载页、README/使用说明；
  接口 GET /api/version，setup/status 带 version/app 字段；
  exe 文件属性经 goversioninfo 嵌入产品名「智能办公室 Agent」
  与文件/产品版本（图标组 ID 1 不变），桌面壳 version.go/
  versioninfo.json 由 packaging/build_portable.py 从版本源同步。
- 一键打包脚本 packaging/build_portable.py：同步版本、编译桌面壳、
  组装便携包（根目录 exe+使用说明+_internal）与源码包、安全扫描、
  zip 完整性、解压按包结构启动实测版本/主题接口。
  顺带修复 _internal 停止脚本/故障排查脚本仍指向旧 exe 名的问题。
- 测试 103 -> 111 全绿（新增 test_theme_version.py 8 项：版本源
  一致性、版本接口、主题切换同步落库、右上角控件接线）；
  截图 docs/ui-screenshots/v2/topbar-theme-menu.png（真实运行，
  下拉打开状态，已看图；实测切换森系后标签/设置卡同步、
  刷新持久化、点外/Esc 关闭、控制台无错误）。
- 未验证：Windows 实机窗口与 exe 属性显示（本机 Linux，
  已验 PE 版本资源字符串与图标组 ID）；exe 未代码签名；
  DeerFlow 真实执行依赖未预装。

## 2026-12-29 晚间主动检查：v1.0.1 修复 DeepSeek 预设已下线模型名
- 发现 v1.0.0 预设模型名 deepseek-chat 已被 DeepSeek 官方下线（2026-07-24 退役，现只认 deepseek-flash / deepseek-v4-pro），用户填 Key 检测必失败。
- 修复：预设改为 base_url https://api.deepseek.com + model deepseek-flash，说明文字同步并写入峰谷价格（闲时输入 ¥1/输出 ¥4 每百万 token，高峰工作日 9–12、14–18 翻倍）；新增 tests/test_provider_presets.py 防回归；版本升 v1.0.1（版本测试不再硬编码版本号）。
- 验证：全量 113 tests 全绿；build_portable.py 重新打包双包，安全扫描与包结构启动验证通过，zip 内 app.js 已确认新预设。

## 2026-12-29 UI 动效升级 v1.0.2（ui_motion_design 技能落地）
- 新技能 ~/workspace/custom-skills/ui_motion_design/（SKILL.md+skill.yaml，
  clean-room 自写）：缓动参数表、弹簧物理、液态玻璃、数字滚动、拖拽
  FLIP 让位、开关回弹、入场 stagger、微交互、性能/减少动态规矩、
  8 库来源与许可证表（Animate UI/React Bits 为 MIT+Commons Clause
  非纯开源、Motion+/Magic UI Pro 付费附加如实标注）；skill_search
  中英文均可检索命中。
- 界面应用 5 项（原生 JS/CSS，未引入任何外部库代码）：①统一缓动/
  时长令牌（--ease-out/--ease-in-out/--ease-spring/--ease-spring-soft
  +--dur-*）；②开关弹簧回弹+按压拉伸（大开关/权限小开关，开启态
  锚定右缘）；③数字滚动（顶栏执行中/待审批/今日成本轮询变化才滚、
  看板大数字从 0 滚入，rAF easeOutQuint 可打断、等宽数字）；④液态
  玻璃（四主题 --glass-* 令牌，顶栏/主题菜单/弹窗/办公室面板真
  backdrop-filter+内高光，静态 stat 卡只用光泽高光边保性能）；
  ⑤卡片 stagger 入场（stat/示例行/岗位卡，40ms 步进、240ms 封顶）。
  尊重 prefers-reduced-motion 与顶栏动效开关（双通道关闭动画、
  数字直接落定）。
- 版本升 v1.0.2（app/version.py 单一源，界面兜底/README/API/
  installer/launcher 同步）；THIRD_PARTY_NOTICES 新增第 9 节登记
  动效灵感来源与许可证（未引入代码，clean-room 原生实现）。
- 测试 113 -> 122 全绿（新增 tests/test_ui_motion.py 9 项）；
  Playwright+SwiftShader 截图 docs/ui-screenshots/v2/motion-*.png
  6 张已看图（看板墨夜/云白、stagger 中途帧、办公室、线管理开关、
  玻璃主题菜单）；运行时探针确认弹簧曲线/玻璃 backdrop/数字落定/
  动效关闭后 animation:none，控制台无错误。
- 未验证：Windows 实机 WebView2 动效手感与帧率；拖拽让位只入
  技能未上界面（无排序场景，避免无键盘等价的拖拽）。

## v1.1.0 新建线深度改造（2026-12-29）
- 七步向导（目标/输入渠道/流程/护栏/验收/岗位预览/试运行），好坏例子、
  实时五维规则评分（标注非 AI）、一键套用建议；线宪章落库注入执行上下文；
  岗位校验拒绝无交付物/无验收/自验收；派活偏离警告；模板带完整宪章、
  示例线可复制改造。app/charter.py。
- 白话优化双轨（模型/模板如实标注，防编造校验，逐项对照确认），
  岗位能力包注入。app/optimizer.py。样品「帮我把发票整理好别出错」
  模板优化质量 33→100。
- 自学习闭环：打回/取消/改派/失败/超支记样本，复盘小调整自动记版本、
  大调整待确认，纠正沉淀规则注入，度量标注样本量。app/learning.py。
- 模型池免费优先路由：主力+官方免费清单 9 家（AMD Radeon Cloud
  Token Factory 置首，含注册网址/步骤/额度/数据政策/状态标记），
  耗尽/429/402 自动切换直至主力，敏感只走主力，业务描述默认只走主力
  （开关可放开免费层并明示风险）。app/model_pool.py，Key 存
  data/model_pool.json 0600，公开视图掩码。
- 替用户想到的优化已实施：首次使用清单、成本预估、全局搜索、
  快捷键、通知中心；其余入 docs/ROADMAP.md。
- 测试 122 -> 147 全绿（新增建线/学习 16 + 模型池 9）。
- 截图 docs/ui-screenshots/v2/v110-*、wizard-*、learning-*、model-pool-*。
- 待：专家审核修复后重新打包 v1.1.0 并验证包结构与安全扫描。
- 专家审核（独立子智能体）发现 3 阻断并已修复：任务执行接入模型池
  （候选依次尝试、限速/额度失败切换、敏感默认只主力、allow_free_tasks
  开关放开免费层）；岗位六件事+能力包真注入 DeerFlow prompt 且注入文本
  服务端重建防隐藏指令；白话优化防编造扩展全字段（数字/平台/机构词）、
  模板交付对象标待确认不计分。重要项修复：岗位校验防假独立审查、
  低分建线需显式确认、模型池显式选择才联网、优化数组不压扁、
  自学习预算调整真上调预算+复盘全状态去重、模型池 https 校验/
  敏感硬规则只主力/400 不切换/失败计数。测试 154 全绿。
- v1.1.0 打包完成：便携包 55,449,419 字节 SHA256
  1fdf5f907c37a678dda6910430216513d4add5a55570a03f0a865723df2e3022；
  源码包 12,170,797 字节 SHA256
  54d5ef9c688694017734e31d45696a2564b7c89dc2df617966d9d9d5aba85839；
  安全扫描与包结构启动验证通过。

## v1.2.1（2026-12-29）
- 视频制作能力包分类 8 包（FFmpeg/faster-whisper/edge-tts/Piper/
  Pillow/Remotion/短视频流水线/手机压缩），许可证核实标注。
- 岗位建议理由 why/why_text + 内置技能五部分全面化，界面醒目展示，
  手动修改标注需复核；167 tests 全绿。

## v1.2.2 产出质量门禁（2026-12-29）
- 文档高级排版模板库 5 类（方案/招投标/报告/报价/合同）：封面/目录/
  页眉页脚/页码/表格/图表/字体层级/配色，样品 HTML/PDF 已生成截图。
- 质量档位标准 70/高级 85/旗舰 92（建线可选、成本提示），回执自动
  规则评分落库 task.quality，低于阈值审查不能通过须打回重做；
  文档/软件/图纸/视频/数据各有标准清单，低分联动自学习沉淀规则。
- 界面任务列表/详情/产物质量徽标与检查结果，能力包库质量标准入口
  与样品生成；执行上下文注入质量门禁。app/quality.py。
- 测试新增 test_quality_gate 22 项。

## v1.3.0 开源模块集成（2026-12-29）
- SKILL.md 互通：能力包导出 Agent Skills 标准 SKILL.md（name/
  description frontmatter+五部分正文），外部 SKILL.md 校验标准字段+
  危险指令风险扫描后导入赋予岗位；clean-room 不复制外部技能内容。
- MCP 市场：精选目录 8 个离线可用 + 官方 MCP Registry
  （registry.modelcontextprotocol.io/v0.1，实测连通）在线搜索；
  许可证/权限/风险逐项标注，一键安装到隔离目录（npx/uvx 命令
  装前明示、用户确认、包名/参数校验），stdio JSON-RPC 连通测试，
  赋予岗位注入执行上下文。
- LiteLLM 可选后端：实测本体 wheel 55.3MB、含依赖下载约 96MB/61 包，
  不内置；集成页一键装隔离目录（只装 MIT 核心库，不用
  litellm[proxy] 商业包）后可切传输层，免费优先/敏感只走主力
  不变。评估 docs/LITELLM-EVALUATION.md。
- Mem0 可选记忆（默认关，Apache-2.0）：检测/引导安装，数据本地
  data/mem0，召回注入上下文，未装不假装可用。
- OpenHands 可选编码执行器（默认关，MIT）：检测/引导，执行走
  sandbox_access 审批一次性放行、本线目录内运行。
- 本地模型：Ollama 11434/Jan 1337 真实检测，加入模型池免费条目
  排云端免费层之前，敏感仍只走主力。
- 集成设置页+MCP 市场页；THIRD_PARTY_NOTICES 第 10 节登记；
  新增 tests/test_integrations.py 19 项，全量 208 全绿；截图
  docs/ui-screenshots/v2/v130-mcp-market.png、v130-integrations.png
  （Playwright 真实运行，已看图，控制台无错误）。
- v1.3.0 打包完成：packaging/build_portable.py 便携版+源码双包，
  安全扫描与包结构启动验证通过（/api/version v1.3.0）。

## v1.3.1 自动安装模式（2026-12-29）
- 设置开关 auto_install 默认开（集成设置）：建线确认能力包后工具型
  内置包自动后台安装隔离目录+样品测试，进度界面显示，失败报错给
  手动命令；重型只引导，自定义包不自动装。
- MCP 建线自动推荐分配岗位：精选低风险自动安装+连通测试+赋予；
  中/高权限停待确认，用户确认后安装。岗位详情显示技能/MCP 状态；
  任务执行前检查缺失触发安装并 409 明确报错。安装日志落库，
  一键卸载。app/autoinstall.py。
- 新增 tests/test_autoinstall.py 9 项，全量 217 全绿；截图
  docs/ui-screenshots/v2/v131-autoinstall-progress.png。

## v1.3.2 任务进度可视化 + UI 深度优化（2026-12-29）
- 真实阶段进度：排队→执行→审查→完成四段刻度（非伪造百分比），
  阶段+当前动作+已用时，事件来自状态/日志/审查历史/产物。
  app/progress.py；办公室/看板/任务列表接口带 progress。
- 过程动态图：线内流程图高亮当前岗位、交接光点、打回回流提示；
  3D 气泡与岗位卡迷你进度段；看板「进行中任务」总览；
  任务详情过程记录时间线。
- UI 优化（专家审查 6.9 分落地）：警告去重（侧栏一行状态点）、
  去 emoji 图标、空状态结构、骨架/忙碌样式、正文行宽封顶、
  移动端时间线不隐藏；修复敏感 GET 前端未带令牌的 403 bug。
- 新增 tests/test_task_progress.py 5 项；截图 v132-progress-*.png。

## v1.3.3 公司职能部门分类（2026-12-29）
- 新增分类：会计财务 5、行政办公 3、人事管理 4、工程项目 4、
  法律合规 4（明示不替代律师），采购扩充至 6；能力包总数 109。
  app/catalog_functions.py，clean-room 知识包+核实开源工具
  （Beancount GPL-2.0 锁版本/GnuCash/OrangeHRM/OpenProject 重型引导）。
- 岗位模板新增会计/采购/行政/人事/工程/法务；建线流程推断识别
  职能业务自动拆岗；自动匹配关键词与五部分技能齐全。
- 新增 tests/test_function_departments.py 6 项；截图
  docs/ui-screenshots/v2/v133-function-departments.png。

## 技能库与 MCP 目录扩充（2026-12-29，随 v1.3.3）
- 能力包 44→86（新增 42，核实官方仓库/许可证/维护；新分类通用办公
  8 包），其后职能部门分类扩至 109。app/catalog_extra.py。
- MCP 精选 8→38（新增 30，8 分类，中文关键词/适用岗位/需自备 Key
  明示，高风险预填安全参数），市场页分类筛选。app/mcp_extra.py。
- 收录标准与淘汰记录 docs/CATALOG-STANDARDS.md；新增
  tests/test_catalog_expansion.py 8 项；截图 v133-*-market.png。

## v1.3.3 打包/桌面壳/性能修复（2026-12-29）
- 包瘦身：vendor 只带 DeerFlow 后端白名单（1402 文件，前端/demo/
  changelog/helm/docs 截图出包），docs 只带 md；便携包
  58MB→22.70MB（21.65MiB，≤32MB），源码包 17MB→0.98MB；
  包内最长路径 162 字符。
- 随包 pip 26.3.1 官方 wheel（SHA256 固定）经 python312._pth
  注入，包内 python -m pip 可用，能力包/集成安装路径无需改代码；
  打包验证断言 wheel 哈希+_pth+zipimport 运行 pip --version。
- runtime 改 python.org 官方固定版本下载+SHA256 校验入包，
  不再从旧包提取；goversioninfo 锁 v1.7.0。
- 桌面壳：每实例随机秘密+一次性引导码换会话、旧版服务身份
  校验后重启、8765 占用自动换端口、Job Object 防孤儿、
  PID+创建时间+exe 路径身份校验防误杀、Edge 回退绑定生命周期。
- 升级保护：使用说明置顶先关软件再覆盖；schema 版本检测
  （PRAGMA user_version）+迁移前自动备份全部 db（保留 3 份）。
- 静态资源 ETag/私有 no-cache 再验证+gzip+304，首页 no-store；
  3D 失焦降帧归前端同事（本轮未动 static 逻辑，仅版本号兜底）。
- DeerFlow 依赖评估：后端依赖数百 MB 预装不可行（超体积目标），
  提供准备DeerFlow执行环境.bat 一键按 uv.lock 同步（uv 固定
  版本+哈希），全栈执行限制在使用说明如实标注。
- 全量 tests 314 全绿（新增 test_packaging_fixes 7 项）；
  未签名、Windows 实机窗口/真实执行仍未验证。

## v1.4.0 五路专家深度审核与修复（2026-12-29）
- 专家评分：架构安全4.5/10、产品72/100、UI7.8/10、产出质量52/100、性能打包5.5/10。
- 安全阻断全修：启动器秘密认证、敏感GET认证、DeerFlow配置指纹、权限映射工具、Mem0按线隔离、Key绑定origin、SSRF/fake-IP、MCP目录白名单、沙箱授权原子消费、建线/导入事务、共享符号链接、崩溃恢复。
- 质量门禁抗刷分：AI味规则检测、剥离注释样式、重复封顶、空模板49分、审查复评哈希绑定、类型锁定、本体验证、五类模板做真。
- 前端：令牌全覆盖、allow_local、向导草稿、折叠、术语白话、云白昼景、空态构图、emoji换SVG、质量分透明。
- 打包：便携包58MB→22.7MB、随包pip、桌面壳秘密/Job Object/PID校验、runtime官方哈希、升级备份。
- 314 tests全绿，v1.4.0打包验证通过。报告：~/workspace/your_files/智能办公室Agent-深度审核与优化报告.md

## v1.4.1 销售分类补齐（2026-12-29）
- 新增「销售管理」分类 9 包，能力包总数 109→118：CRM 方法包、
  EspoCRM（AGPL-3.0 重型引导）、Twenty（AGPL-3.0，Enterprise
  文件商业许可明示）、报价跟进、销售话术（无AI味/不虚假宣传）、
  市场竞品分析、销售合同与回款跟踪、渠道经销商管理、
  Mautic 线索培育（GPL-3.0-or-later 重型引导）。
- 销售岗位模板（前端）+建线流程推断识别销售业务自动拆岗；
  自动匹配关键词分配销售岗，五部分技能与质量门禁口径齐全。
- 新增 tests/test_sales_category.py 7 项；截图
  docs/ui-screenshots/v2/v141-sales-market.png。

## v1.4.2 便携知识库（2026-12-29）
- 知识库页：拖拽/选择文件与文件夹导入（PDF/Word/Excel/PPT/txt/md/
  csv/json/图片，单文件≤50MB），本地提取分块 SQLite FTS5 索引
  （中文二元组补分词），分类标签、内容哈希去重、搜索预览出处、
  删除、统计；图片 OCR 仅 RapidOCR 已装时启用，否则如实待 OCR。
- 自动吸收：用户明确授权文件夹后启动/手动增量扫描（路径+大小+
  修改时间判定，源文件消失标记 missing），进度与失败清单；
  绝不全盘扫描，磁盘根目录拒绝授权。
- 学习调用：任务执行自动检索知识库注入上下文并标注
  [知识库N《标题》]引用；敏感资料在免费模型候选时排除注入；
  无命中提示补充资料。
- 便携模式：知识库页一键迁移，数据进软件文件夹 data/、知识库进
  knowledge/（相对 exe 路径，移动硬盘换盘符可用），复制合并不
  覆盖、原数据保留；可选迁移不保存 Key，丢失风险与加密说明明示；
  桌面壳认「便携模式.txt」标记切换数据目录。包内含空 knowledge/
  文件夹与说明。新增 tests/test_knowledge.py 5 项；截图
  docs/ui-screenshots/v2/v142-knowledge.png（真实运行种子数据）。

## v1.4.3 知识库吸收完善（2026-12-29）
- 吸收默认手动：不打开自动开关绝不自动搜集（含启动时）；手动点
  立即吸收才扫；用户手动打开自动后立即+定时增量搜集，关掉立即停。
- 授权范围可选指定文件夹或全盘（盘符），全盘二次确认明示范围，
  扫描清单预览（文档/图片计数），避开系统/临时/敏感目录与软件自身。
- 进度条：总数/已扫/新增/更新/未变跳过/重复跳过/失败/百分比/
  已用时/预计剩余/当前文件，动态轮询，可暂停/继续/取消。
- 去重增量：内容哈希指纹，已吸收不重复搜集，变化才更新。
- 图片全覆盖：入库缩略图（Pillow 生成或原图引用），按文件名/标签/
  分类检索；RapidOCR 未装标注待 OCR 并引导能力包一键安装。
- 新增 tests/test_knowledge_absorb.py 6 项；截图
  docs/ui-screenshots/v2/v143-knowledge-absorb.png。

## v1.5.0 主界面可见升级 + 运营中心（2026-12-29）
- 侧栏导航重组：工作台（办公室/业务线/任务/审批/跨线）/资源
  （知识库/能力包/MCP/模型池）/系统（运营中心/总控台/首次向导/
  设置与集成/样品自检），分组标题+图标+徽标，选中态强调条。
- 顶栏状态中心胶囊：就绪/未就绪缺项、执行中、待审批、今日成本、
  知识库量、健康度，真实数据数字滚动。
- 办公室信息面板置于场景上方：进行中任务进度、本线健康度、
  快捷派活/新建线/吸收资料/一键诊断、向导进度提醒。
- 新增运营中心：①一键诊断（环境/Key/沙箱/依赖/知识库/模型池/
  磁盘/备份/健康逐项+修复引导）②首次运行3分钟向导（真实状态
  判定）③成本余额看板（按线/岗位/模型/日期+免费额度估算）
  ④结果文件软件内预览（文档/表格/图片/视频/PDF，产物清单白名单）
  ⑤定时任务每日/每周自动派活（调度线程，执行走门禁）
  ⑥自动备份提醒+一键恢复（导入新线不覆盖、不含Key）
  ⑦线健康度看板（规则评分）。任务总览页新增。
- app/operations.py；截图 v150-before-office / v150-office-main /
  v150-office-cloud / v150-operations-*.png（真实运行种子数据）。
- 新增 tests/test_operations_v150.py 8 项，全量 340 全绿。

## v1.5.1 升级无缝衔接（2026-12-29）
- 程序与数据分离：升级包不含 data/knowledge 数据库；覆盖旧文件夹
  保留便携 data/knowledge/标记，AppData 模式直接沿用用户目录。
- 启动识别旧应用/schema 版本，迁移前整批备份 global/各线/知识库
  数据库与 Key 配置到 backups/pre-migration-*（保留最近 3 份，
  manifest 可恢复），增量迁移后校验业务线/任务/知识库/Key 数量，
  失败整批回滚并中止启动。界面顶部显示迁移进度、步骤与备份路径。
- 知识库 schema 版本化；旧索引直接沿用，FTS 不一致只用已有 chunks
  重建，chunks 缺失只用 knowledge/files 库内副本重建，绝不重新
  扫描吸收源文件。样品源文件删除后升级仍可检索。
- 新版解压到新文件夹：当前为空自动检测同级旧便携文件夹并接管；
  旧 data/knowledge 拷入新版漏拷标记，桌面壳与后端自动识别补标记。
  当前已有真实数据时不自动合并，避免覆盖。
- 新增 app/upgrade.py 与 tests/test_upgrade_seamless.py 8 项；
  截图 docs/ui-screenshots/v2/v151-upgrade-migration.png。

## v1.5.2 便携模式判定修复（2026-12-30）
- 用户截图：显示「便携模式」但路径仍在 AppData。根因：启动器每次
  都设置 MLA_PORTABLE_ROOT（告知软件文件夹位置），后端误把环境
  变量存在当作已迁移。修复：按实际数据/知识库路径判定
  portable/appdata/mixed，Store 与知识库同口径。
- 未迁移如实显示「本机模式（数据在这台电脑上）」+白话说明；
  已便携路径显示「软件文件夹\data / knowledge」相对位置并附
  实际位置；按钮与当前模式匹配（已便携禁用迁移、已本机禁用
  切回，文案明示）；重复迁移/切换为无操作提示不要求重启。
- 新增 tests/test_portable_mode_display.py 5 项；
  截图 docs/ui-screenshots/v2/v152-portable-mode-fixed.png。

## v1.5.3 便携极简化（2026-12-30）
- 用户反馈便携模式太复杂且已放移动硬盘：默认「数据随软件走」，软件文件夹可写时数据/知识库自动存 data/knowledge，首次启动自动复制已有本机数据进来（复制不删原数据、不覆盖已有、不重复吸收）。
- 界面只留一个开关「数据随软件走（移动硬盘）」默认开，关掉才用本机；去掉迁移/切回按钮与勾选，Key 安全一句提示。
- 启动器默认便携（仅 数据在本机.txt 存在或文件夹不可写时回退本机）。

## v1.5.4 GitHub 更新（2026-12-30）
- 软件内更新入口：顶栏「检查更新」+关于区更新中心，配置
  GitHub 仓库一次，Releases API 查新版/说明，确认后下载
  便携包校验 SHA256 暂存 .update/，重启时启动器替换程序
  保留 data/knowledge、备份旧程序、失败回滚；进度条动态；
  私有仓库 Token 只存本机 0600 不回显。只访问 GitHub 域名，
  无校验值拒绝安装，解压防越界。
- Git 仓库整理：.gitignore、release.py、Actions 发布工作流、
  docs/GITHUB更新说明.md；本地 init+首提交+标签，未推送
  （无用户凭据），交付 Git 仓库包与一步推送说明。
- 新增 app/updater.py、packaging/launcher/update.go、
  tests/test_github_update.py 6 项（模拟 Release）。

## v1.5.5 默认更新仓库（2026-12-30）
- 用户已创建私有仓库 ckck321/smart-office-agent。本地 Git 完成首次提交（v1.5.4）与标签；软件默认更新仓库改为该仓库，升 v1.5.5 并打标签。
- 交付 Git 仓库 zip 与 bundle、最简单推送说明（GitHub Desktop/命令行三行）；未推送、无凭据，私有仓库 Token 只由用户填入软件本机。

## v1.5.6 全自动更新（2026-12-30）
- 用户说「我不要手动」：自动更新默认开，启动/每6小时后台检查 GitHub Release，有新版自动下载校验暂存，顶部提示一键重启或下次启动自动完成，保留 data/knowledge 失败回滚；检查更新按钮保留。私有仓库首次只读 Token 四步引导，公开仓库免 Token 说明。

## v1.5.7 模型自动调配（2026-12-30）
- 填 Key 后自动 GET {base}/models 拉取可用模型并缓存（AMD 等 OpenAI 兼容服务商均可），模型池条目显示可用模型数/列表，可刷新；失败如实报错保留旧缓存不编造；旧版已填 Key 未拉取的条目打开模型池自动补拉。
- 自动调配默认开：按任务类型（简单/复杂/代码/文档/视频）+ 成本/免费额度/限速启发式选模型，简单便宜快、复杂强模型、代码优先代码模型、文档优先长上下文、视频优先视觉模型；失败先切同服务商备用模型再切其它家/主力；敏感只主力硬规则不变。
- 可手动锁定模型（锁定后不自动换，失败仍切换并说明），可关自动调配；实际模型与调配理由在任务详情、模型池「最近一次调配」、用量日志三处可见；新增 tests/test_model_dispatch.py。

- 知识库吸收提速（同版合并）：智能排除 SDK/依赖/缓存/构建产物默认开可关，文档优先、图片快速入库延后 OCR/缩略图、批量事务、分类 ETA、未完成任务持久化重启续吸；新增 tests/test_knowledge_fast_absorb.py，截图 docs/ui-screenshots/v2/v157-knowledge-fast-absorb.png。

## v1.6.1 吸收看门狗（2026-12-30）
- 用户截图吸收 42.5%（31294/73594，文档 31294/31320、图片
  0/42274）停住不动。根因：小文件优先导致文档尾部剩最大文件，
  单文件读取/解析无超时，暂停只能等当前文件结束。
- 修复：单文件隔离准备（小文本线程放弃、大文件/Office/PDF
  子进程杀进程），超时（20 秒+2 秒/MB，上限 120 秒）自动跳过
  记失败并继续、阶段切换到图片；提取文本/Office 解压/PDF 页数
  上限；心跳、当前文件耗时/上限、看门狗状态、超时数界面可见；
  暂停立即生效、继续时线程不在增量续吸。子进程结果写文件避免
  stdout 管道死锁。新增 tests/test_knowledge_watchdog161.py 5 项。
- 指导用户：先暂停再继续恢复；更新后自动续吸不重复。

## v1.6.2 立即重启更新修复（2026-12-30）
- 用户 v1.6.0 点「立即重启更新」没反应。根因：go-webview2
  Terminate()=PostQuitMessage 只投递调用线程，启动器监视
  goroutine 直接调用主窗口收不到。修复 w.Dispatch 主线程
  Terminate、atomic 标志、Edge 回退响应、残留请求后端启动前
  清理、重拉 exe 设工作目录失败白话弹窗。
- 前端即时反馈+10 秒未重开兜底+防重复绑定；后端重启请求
  原子写失败白话。新增 tests/test_restart_update162.py。
- 注意：旧启动器 bug 无法自愈，用户需手动关窗重开应用
  pending（v1.6.1），再手动一次升 v1.6.2，之后一键重启正常。

## v1.6.3 重启后打不开自愈（2026-12-30）

用户重启电脑后软件打不开了；文件夹截图 exe/_internal/data/knowledge
齐全、data 刚更新，疑进程隐藏/单实例误判。修复 mutex 句柄泄漏、
窗口唤醒、后台无窗口进程确认接管、残留锁清理、MZ/PK 完整性、
pending 包恢复、后端重试上限、失败弹窗+日志+一键修复入口。
Windows 实机待用户确认（当前已装旧版需先手动覆盖/更新到本版才生效）。

## v1.6.4 启动迁移锁修复（2026-12-30）

用户日志 v1.6.3 store.py _run_upgrade 数据迁移失败 database is
locked 中止启动。根因残留旧后端 pythonw 持写锁。修复：启动器
cleanupStaleState 先结束同路径残留 pythonw（全路径精确匹配）；
Store 迁移前 _wait_db_writable 探锁等待重试、连接 busy_timeout
30 秒+WAL；结构已最新迁移延期不中止（界面白话+一键修复指引，
启动恢复写操作同步延期），结构需迁移时白话报错。新增
tests/test_upgrade_locked164.py 3 项。指导用户任务管理器结束
pythonw 再开，或覆盖本版后双击（启动器自动清理残留）。

## v1.6.5 压缩包带版本号（2026-12-30）

便携/源码 zip 文件名含版本号，Release 资产、SHA256SUMS、更新器匹配同步，兼容旧名与 GitHub 转名，源码包不误选。

## v1.6.6 启动卡死紧急修复（2026-12-30）

- 健康探针先就绪、Store 后台初始化、阶段/日志实时显示；去除启动全库 quick_check。
- 60 秒超时清残留重试、端口占用换端口、一键修复重开后旧进程退出。

## v1.7.0 专家深审修复+热升级（2026-12-30）
- 知识库索引/list_docs SQL过滤+统计缓存/PDF内置pypdf/OCR隔离路径；模型非对话过滤（MinerU/OmniVoice等）/免费硬分层/成本记账/DeerFlow usage_metadata/敏感按任务；MCP版本全锁定/安全参数真下发/安装产物核对/AGPL不自动装/真注册DeerFlow extensions_config（密钥只写环境引用）；更新VBS ASCII+UTF16LE/SHA多格式/重试5次隔离逃生/大小写保留/zip上限/重定向剥离授权/版本一致校验；UI Token监听泄漏/版本号裁切/响应式/建线语音字面量/模型池导航/派活吸底目的必填+敏感开关/向导默认AMD预设；启动迁移单例锁/后台门闩/读路径免DDL。
- 热升级分级：TierA（只改Python/static/docs）窗口不关停后端换文件重启刷新失败回滚，TierB（exe/运行时/vendor）重开一次，成功率显示。v1.6.7→v1.7.0含启动器变更需重启一次如实文案，之后小更新热升级。
- 开源：随包pypdf 7.4.2 BSD/openpyxl 3.1.5+et_xmlfile MIT固定哈希，python-pptx能力包，MCP新增DBHub 2.9.0/百度地图1.0.5（MIT）。报告docs/EXPERT-REVIEW-v1.7.0.md，截图docs/ui-screenshots/v170/。Python 450测试全绿；Go Windows交叉vet+测试二进制编译通过，Windows实机热升级/真实Key/DeerFlow真执行待实机确认。
