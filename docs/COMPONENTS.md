# 组件清单与核查表

> 口径：先自己用、合适了再卖。因此凡许可证不适合将来出售/再分发的组件，
> 一律标**可选外接**（用户自行安装、软件只做检测与对接），绝不内置进
> 安装包。体积只写量级，不编造精确数字；不确定的标“待核实”，出售前
> 必须按锁定版本逐项复核许可证与传递依赖。
> 核查日期：2026-12-29。当前后端为 Python 标准库零第三方运行时依赖
> （见 progress.md 架构决策），下表“候选”指规划中可能引入的组件。

## 总表

| 组件 | 用途 | 官方来源 | 许可证 | 体积量级 | 处置 |
|---|---|---|---|---|---|
| Three.js | 3D 办公室场景渲染 | npm 官方包 three@0.188.0（threejs.org） | MIT | 本地打包压缩后 743KB（static/vendor/three.module.min.js） | **内置**（离线可用，不走 CDN；LICENSE 随包） |
| DeerFlow | 智能体运行时（沙箱/记忆/技能/子智能体） | github.com/bytedance/deer-flow | MIT | 源码数十 MB 级（待克隆后核实）；其依赖与沙箱镜像另计 | **内置**（vendor 源码 + LICENSE） |
| Python 3.12 + 标准库 | 后端运行时（http.server/sqlite3） | python.org | PSF License（宽松，可商用再分发） | 运行时数十 MB 级 | **内置**（随 PyInstaller 打包） |
| SQLite | 每线独立数据库 | sqlite.org | 公有领域（Public Domain） | MB 级（随 Python 内置） | **内置** |
| PyInstaller | 打包工具（构建期） | pyinstaller.org / GitHub | GPL-2.0-or-later + bootloader 例外（允许打包闭源/商用程序） | 构建期工具，不计入产物主体 | 构建期使用，产物含其 bootloader（例外条款覆盖） |
| Inno Setup 6 | Windows 安装包制作（构建期） | jrsoftware.org | Inno Setup License（可免费商用分发其生成的安装程序，细则待出售前复核） | 构建期工具 | 构建期使用 |
| openpyxl | XLSX 台账导出（候选） | foss.heptapod.net/openpyxl / PyPI | MIT | MB 级以下 | 候选内置（见下） |
| FFmpeg | 音视频处理（候选） | ffmpeg.org | LGPL-2.1-or-later；启用 GPL 组件的构建为 GPL | 数十 MB 级（静态构建） | **可选外接**优先；如内置只许 LGPL 构建 |
| RapidOCR（+ONNX Runtime） | 本地 OCR（候选，发票线） | github.com/RapidAI/RapidOCR | Apache-2.0（ONNX Runtime 为 MIT；PaddleOCR 模型 Apache-2.0） | 含模型与运行时数十 MB 级 | 候选内置/可选下载（见下） |
| PaddleOCR（完整版） | 本地 OCR（候选） | github.com/PaddlePaddle/PaddleOCR | Apache-2.0（代码与模型） | 含 PaddlePaddle 框架数百 MB～GB 级 | **不内置**完整版；用 RapidOCR 路线替代 |
| Playwright | 浏览器自动化（候选） | playwright.dev / microsoft/playwright | Apache-2.0（浏览器二进制各有其许可） | 库 MB 级；浏览器每个数百 MB 级 | **可选外接**（首次使用时下载浏览器） |
| n8n | 工作流自动化（候选） | n8n.io / github.com/n8n-io/n8n | **Sustainable Use License（fair-code，非开源）** | 数百 MB 级（含 Node 依赖） | **严禁内置出售**；仅可选外接自托管 |
| Docker Desktop / Docker Engine | 沙箱运行时 | docker.com | Engine 为 Apache-2.0；Desktop 为 Docker 专有条款（大型企业需付费订阅） | GB 级 | **不内置**；安装/首启检测 + 官方渠道补齐 |
| LiteLLM（核心库） | 可选模型路由后端 | github.com/BerriAI/litellm | MIT（enterprise/proxy 含商业许可，不用） | 本体 wheel 55MB，含依赖下载约 96MB/61 包（2026-12-29 实测） | **可选外接**隔离安装，不内置（见 docs/LITELLM-EVALUATION.md） |
| Mem0 | 可选长期记忆 | github.com/mem0ai/mem0 | Apache-2.0 | pip 包+向量库依赖 | **可选外接**默认关，数据本地 |
| OpenHands | 可选编码执行器 | github.com/All-Hands-AI/OpenHands | MIT | 80+ 依赖，Python 3.12/3.13 | **可选外接**默认关，执行走审批 |
| MCP 服务器 | 工具扩展市场 | registry.modelcontextprotocol.io | 逐项标注（多为 MIT） | 按服务器 | **可选外接**隔离目录安装 |
| Ollama / Jan | 本地模型运行时 | ollama.com / jan.ai | 各自开源许可 | GB 级（含模型） | **仅检测**本机已装服务 |
| 模型 API 服务 | 大模型推理 | 各服务商 | 各服务商服务条款 | —（云端） | **不内置账号**；向导填 Key + 真实连通性检测 |

## 逐项核查与理由

### DeerFlow（内置）
- MIT：可商用、可再分发，义务是保留版权与许可声明——安装包内保留
  `vendor/deer-flow/LICENSE`，并在 `THIRD_PARTY_NOTICES.md` 汇总声明。
- 安全注意：它能执行代码/调工具，沙箱隔离与审批门禁是本软件的责任；
  其传递依赖（LangGraph/LangChain 等）许可证**待核实**——出售前按
  锁定版本导出完整依赖清单逐项核查，不能只看顶层 MIT。
- 体积：源码量级待克隆完成后实测；沙箱镜像由 Docker 拉取，不进安装包。

### Python 标准库 + SQLite（内置）
- PSF License 与 SQLite 公有领域均适合商用再分发；随 PyInstaller 打包，
  保留 Python 许可声明（并入 THIRD_PARTY_NOTICES）。
- 安全注意：服务只监听 127.0.0.1（见 API.md）；SQLite 文件按线隔离存放。

### openpyxl（候选内置）
- MIT、体积小、纯 Python，适合 XLSX 导出。但当前零第三方依赖架构下，
  XLSX 也可由标准库 zipfile 手写生成；若样品线已用标准库实现，则不必
  引入。若引入：内置 + 声明 MIT，并锁定版本。

### FFmpeg（可选外接优先）
- 许可证取决于构建：默认 LGPL-2.1-or-later，一旦启用 x264 等 GPL 组件
  整个构建变 GPL。网上常见的 Windows 静态构建多为 GPL 版，**直接内置
  GPL 构建会污染出售产品的许可合规**（需履行 GPL 源码提供等义务）。
- 处置：默认可选外接——检测系统 `ffmpeg` 命令，缺失时在功能入口明确
  提示官方下载路径，不静默失败、不假装处理成功。若将来必须内置，
  只选 LGPL 构建、以独立进程调用、附许可证与源码获取方式，并复核
  所含编解码器专利风险（专利问题与版权许可分开，出售前咨询法务）。

### RapidOCR / PaddleOCR（OCR 路线二选一，选 RapidOCR）
- 两者代码与模型均为 Apache-2.0，可商用再分发（保留声明与 NOTICE）。
- 完整 PaddleOCR 拖 PaddlePaddle 框架，体积数百 MB～GB 级、打包与
  杀毒误报风险高，**不内置**。RapidOCR 用 ONNX Runtime（MIT）跑
  PaddleOCR 模型，含模型数十 MB 级，可内置或做“首次使用下载组件包”
  （下载须校验哈希、来源只用官方渠道）。
- 安全注意：OCR 输入是用户票据图片，本地处理不外发；模型文件校验
  SHA-256 防篡改。当前样品线为本地确定性校验引擎，OCR 引擎接入时
  再按此表落地，未接入前不宣称已具备 OCR 识别能力。

### Playwright（可选外接）
- 库本身 Apache-2.0，但浏览器二进制（Chromium/Firefox/WebKit）各有
  许可与数百 MB 级体积，内置会让安装包膨胀且更新频繁。
- 处置：可选外接——功能首次启用时引导用官方命令下载浏览器到用户
  数据目录；自动化访问第三方网站须遵守其服务条款与 robots/频率限制，
  涉及登录/发布等动作走本软件审批门禁。

### n8n（严禁内置出售，仅可选外接）⚠️
- Sustainable Use License 是 fair-code 而非开源许可：仅允许自身内部
  业务/非商用使用；再分发只能免费且非商用；**把 n8n 内置进出售的
  产品、或让客户在你的产品里使用 n8n 功能，均需与 n8n 签商业协议**
  （其 embed 模式）。
- 处置：不内置、不随包分发。用户自用阶段可自行自托管 n8n，本软件
  至多通过其 API/Webhook 可选对接（对接方式出售前再核查许可边界）；
  产品宣传中不得暗示内置 n8n。

### Docker（不内置，检测补齐）
- Docker Engine（Apache-2.0）与 Docker Desktop（专有条款，大型企业
  付费订阅）是两回事；Windows 上用户实际装的是 Desktop，须由用户
  从官方渠道自行安装并确认其条款。安装程序与首启向导负责检测
  （命令存在 + 服务运行）并给补齐路径，未就绪禁止执行——不降级。
- 安全注意：Docker 守护进程权限极高，沙箱挂载目录必须按线隔离、
  最小权限，不把宿主机敏感目录挂进容器。

### 模型 API（不内置账号）
- 各服务商条款、计费、数据使用政策不同；Key 只存本机、权限受限、
  不回显不写日志。出售时明确告知用户费用由其账号承担，预算护栏
  （见 API.md costs 接口）负责超支停线。

## 出售前复核清单（现在不做，但必须留痕）

1. 锁定全部依赖版本，导出传递依赖许可证清单，逐项核查（尤其
   DeerFlow 依赖树、任何 LGPL/GPL/AGPL/ fair-code 组件）。
2. THIRD_PARTY_NOTICES 填入实际 LICENSE 全文与版权行，与安装包内
   文件一致。
3. 代码签名证书、商标（产品名/图标不得与 DeerFlow、Docker、n8n 等
   商标混淆；“内置 DeerFlow”表述须符合 MIT 声明要求且不暗示官方背书）。
4. FFmpeg/编解码专利、模型服务条款、Docker Desktop 条款对目标客户
   的适用性，必要时咨询法务——本文为工程核查，不构成法律意见。

### Three.js（内置，UI 升级新增）
- 官方 npm 包 three@0.188.0，MIT 许可证，可商用再分发；义务是保留版权与许可声明。
- 本地打包方式：官方 build/three.module.js 经 esbuild bundle+minify 为
  `static/vendor/three.module.min.js`（743KB，文件头注明版本/来源/许可证），
  `static/vendor/LICENSE-three.txt` 为官方 LICENSE 全文；运行时零 CDN、离线可用。
- 打包影响：static/ 整目录进安装包，体积增加约 0.75MB（相对 vendor 137MB 可忽略）。
- 安全：纯前端渲染库，不联网、不执行外部代码；CSP 仍为 script-src 'self'。
