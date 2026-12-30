# 专家深审修复报告 v1.7.0（2026-12-30）

## 结论先行

v1.6.7 → v1.7.0 已完成专家深审 P0 修复、功能强化、热升级与易用性
改造。**注意：v1.6.7→v1.7.0 含桌面程序（启动器）变更，需重启一次
完成更新，界面与使用说明均如实文案；之后只改 Python/界面/文档的
小更新可不关窗口热升级。** 数据与知识库原样保留，不用重新吸收。

验证：Python 全量测试 450 项全绿（含新增 `tests/test_expert_v170.py`
23 项）；Go 启动器 `go vet`（Windows 交叉）通过、Windows 测试二进制
编译通过（本机为 Linux，Go 测试未能在本机执行，见未验证项）；
真实运行种子数据截图在 `docs/ui-screenshots/v170/`（向导 AMD 预设、
模型池非对话排除+热升级横幅、办公室、派活、640px 窄屏）。

## P0 逐项修复与证据

### 知识库
- 索引：新增 idx_chunks_doc / idx_docs_updated / category / status /
  sha / source_path / stored，旧库补一次后读路径免 DDL
  （`_schema_current` 校验索引存在）。
- list_docs：分类/搜索过滤下推 SQL（旧版先 LIMIT 200 再过滤会漏），
  LIKE 转义，统计单次聚合 + 5 秒缓存（键含库 mtime/size，写入失效）。
- PDF：随包内置 pypdf 7.4.2（BSD-3-Clause，固定 SHA256 入包）优先
  提取；兜底改线性扫描 stream/endstream（单流 8MB 上限、有界括号
  扫描），删除跨二进制嵌套量词正则。
- OCR：能力包装到 `data/capability_env/rapidocr` 时隔离目录临时入
  sys.path 导入（旧版直接 import 永找不到），调用点传 data_root。

### 模型调配
- 非对话过滤：MinerU/OmniVoice/CosyVoice/PaddleOCR/Docling/语音/
  图像/视频/嵌入等标记扩充，Qwen-Omni 多模态不误杀；配置/锁定模型
  是非对话时自动改用缓存对话模型或跳过并说明；界面标注「非对话
  N 个已排除」，锁定下拉禁用非对话项。
- 免费硬分层：尝试顺序 free < backup < main 硬排（旧版只是加分，
  复杂任务会先花主力额度），层内按分，每家 ≤3、总 ≤12。
- 成本记账：条目可填输入/输出单价（元/百万 token），按真实
  prompt/completion token 记账；免费层恒 ¥0，未填单价如实标
  「成本未知」不编造。DeerFlow `usage_metadata` 汇总计入
  （旧版只看顶层 usage，真实用量恒未知）。
- 敏感按任务：显式标记优先；未标记按内容关键词（客户/合同/投标/
  财务/发票/密钥等）保守判定并给出理由；派活对话框可手动标记敏感。

### MCP
- latest 锁定：目录 40 条版本全部锁定（2026-12-30 从 npm/PyPI
  官方注册表核实），无 latest 安装路径。
- 安全参数真下发：MongoDB `--readOnly`、Supabase
  `--read-only --project-ref=…`、DBHub/Slack/Docling
  `--transport stdio`、Chrome `--no-usage-statistics` 等进入真实
  启动命令；可执行名与包名不一致时显式指定入口。
- 安装成功判定：核对隔离目录实际产物版本（npm package.json /
  PyPI dist-info），不符不标记已安装；连通测试通过才标
  「已安装并连通 ✓」，失败如实标注，自动安装不假装可用。
- AGPL/GPL 不自动装：能力包与 MCP 自动推荐均排除，须用户确认。
- 真注册 DeerFlow：分配到线的 MCP 写本线
  `extensions_config.json`（官方 mcpServers 格式），密钥只写
  `$MLA_MCP_*` 环境变量引用、值经进程环境注入，0600 原子写；
  未连通测试的在描述中如实标注。
- 新增目录项（不堆数量）：DBHub 2.9.0（MIT，多数据库查询，须用
  只读账号——只读模式不能替代账号权限）、百度地图 1.0.5（MIT，
  `BAIDU_MAP_API_KEY`，BD09 坐标提示）。

### 更新与热升级
- 分级清单：更新包与当前程序逐文件哈希对比，只改
  `_internal/app|static|docs`、run.py、README、NOTICES、使用说明
  为 TierA，其余 TierB；清单写 tier/changed_count。
- TierA 热升级：窗口不关，启动器停后端 → 备份并替换变更文件 →
  完整性校验 → 重启后端 → 界面自动刷新；任一步失败整批回滚并
  重启旧后端。启动器再次逐文件核对，TierB 变更伪装 TierA 会被拒。
- TierB：现有重启替换流程，横幅如实说明需重开一次。
- 成功率：`update-stats.json` 记录 attempts/successes/failures/
  hot_successes，设置页显示历史成功率与热升级成功次数。
- VBS 编码：改纯 ASCII 脚本（枚举父目录 exe）+ UTF-16LE BOM，
  WScript 不再按 ANSI 解码中文乱码。
- SHA 校验格式：兼容 GitHub digest 大小写/空白、说明中文件名同行
  或后 3 行、SHA256SUMS「hex 文件名」行。
- 重试逃生：更新重试达 5 次隔离清单（改名 .disabled），旧版正常
  打开，界面指引重新检查更新或完整覆盖。
- 大小写保留：data/knowledge 大小写不敏感保留；包内仅大小写不同
  的路径拒绝（Windows 会互相覆盖）。
- zip 上限：条目 ≤20000、总解压 ≤1GB、单文件 ≤512MB、压缩比
  >200 且 >10MB 拒绝（Python 与 Go 双侧）。
- 重定向剥离 token：跨主机重定向去掉 Authorization，目标限
  GitHub 域。
- 版本一致校验：资产名版本号与 Release 标签不一致拒绝自动安装。

### UI 与易用性
- Token 链接监听泄漏：删除 30 秒轮询里重复 addEventListener，
  只在绑定时注册一次。
- 版本号裁切：品牌标题可换行、chip 不收缩不裁切；640px 侧栏
  全宽、标题一行完整显示（截图验证）。
- 响应式：表格横向滚动、顶栏动作换行、窄屏按钮均分、弹窗不溢出。
- 建线语音字面量：模板字面量内 `">"+icon("mic")+…` 改
  `${icon("mic")}`，不再显示字面代码。
- 模型池导航：高亮与标题保留「模型池」，滚动到模型池卡片。
- 派活：目的必填（红框+聚焦+白话提示）、按钮吸底、敏感标记开关。
- 首次向导 AMD 预设：默认选中 AMD Radeon Cloud，地址/模型/说明
  一次填好，已有账号粘贴 rc- Key 即可；填 Key 自动去空格。
- 状态清楚：更新横幅按 Tier 显示热升级/重开文案，设置页显示
  更新成功率，模型池显示非对话排除数与今日成本。

### 启动
- 迁移单例锁：进程内按数据根加锁，超时延期不阻塞界面。
- 后台任务门闩：迁移未完成不启动吸收/自动安装恢复/调度，完成后
  补启动；单飞防重复初始化。
- 读路径 DDL：WAL 每库只设一次、线库 schema 每进程只建一次、
  知识库 schema 当前时免 DDL。

### 开源集成（许可证核查，clean-room）
- 随包内置：pypdf 7.4.2 BSD-3-Clause、openpyxl 3.1.5 MIT +
  et_xmlfile 2.0.0 MIT（固定版本+SHA256，声明见
  THIRD_PARTY_NOTICES 第 12 节）。
- 能力包：python-pptx 1.0.2 MIT 隔离安装（依赖二进制轮子体积大，
  不随包）；PDF 工具包由 PyMuPDF（AGPL）改 pypdf，XLSX 工具包
  openpyxl 随包。
- MCP 目录新增 DBHub / 百度地图（均 MIT，见上）。

## 未验证 / 仍需实机确认（如实）

- Windows 实机：热升级全流程（停后端换文件重启刷新）、TierB
  重启替换、VBS 一键修复、WebView2 窗口效果——本机为 Linux，
  Go 仅交叉编译+vet+测试二进制编译，未在 Windows 执行。
- 真实 Key：AMD/DeepSeek 真实拉模型与调用未用用户 Key 验证
  （Key 只进软件不进聊天）；模型池截图为种子数据。
- DeerFlow 真实任务执行与 MCP 工具真调用未验证（注册文件格式与
  环境注入已单测，真实后端需依赖准备+实机）。
- 代码签名未做，SmartScreen 可能提示未知发布者。
- `.github/workflows/release.yml` 未推送（连接凭据无 Workflows
  权限），不影响自动更新。

## 交付物

- 带版本号便携包与源码包、SHA256SUMS、RELEASE-NOTES 在
  `~/workspace/your_files/release-v1.7.0/`，并发布 GitHub Release
  v1.7.0（资产名/SHA 与更新器识别口径核对见 your_files 报告）。
- 截图：`docs/ui-screenshots/v170/`（6 张，真实运行种子数据；
  热升级横幅为 TierA 待更新状态的真实界面渲染）。
