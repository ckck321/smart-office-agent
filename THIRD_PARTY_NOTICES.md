# 第三方许可声明（THIRD_PARTY_NOTICES）

> 本文件随安装包分发（安装根目录与 `_internal/` 各一份），也是安装程序
> 的许可页来源。组件处置口径见 `docs/COMPONENTS.md`：标“可选外接/不内置”
> 的组件不在本包内分发，不在此声明之列（用户自行安装时适用其自身条款）。
>
> 【协调者待办】出售/对外分发前：把下方各占位替换为锁定版本对应的
> LICENSE 全文与实际版权行，并补齐 DeerFlow 传递依赖的声明；
> 占位未填时不得对外分发。

---

## 1. DeerFlow

- 来源：https://github.com/bytedance/deer-flow
- 许可证：MIT License
- 包内位置：`vendor/deer-flow/`（其 `LICENSE` 文件随包分发，勿删除）

```
MIT License

Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
Copyright (c) 2025-2026 DeerFlow Authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## 2. Python

- 来源：https://www.python.org
- 许可证：Python Software Foundation License（PSF License）

【占位：填入所用 Python 版本的 LICENSE 全文或官方许可文本链接与
版权声明。】

## 3. SQLite

- 来源：https://www.sqlite.org
- 许可证：公有领域（Public Domain），作者声明放弃版权。

【占位：填入 SQLite 官方公有领域声明原文。】

## 4. PyInstaller（bootloader）

- 来源：https://pyinstaller.org
- 许可证：GPL-2.0-or-later，并附 bootloader 例外条款，允许使用其
  打包并分发闭源/商用程序。

【占位：填入 PyInstaller 许可与例外条款说明。】

## 5. Three.js

- 来源：https://www.npmjs.com/package/three （官方包 three@0.188.0）
- 许可证：MIT License
- 包内位置：`static/vendor/three.module.min.js`（本地打包压缩，离线可用），
  许可证全文同时见 `static/vendor/LICENSE-three.txt`。

```
The MIT License

Copyright © 2010-2026 three.js authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

## 6. 其他随包组件（按实际引入增删）

| 组件 | 版本（锁定后填） | 许可证 | 声明位置 |
|---|---|---|---|
| pypdf | 7.4.2 | BSD-3-Clause | 随包内置，见第 12 节 |
| openpyxl | 3.1.5 | MIT | 随包内置，见第 12 节 |
| et_xmlfile | 2.0.0 | MIT | 随包内置，见第 12 节 |
| RapidOCR / ONNX Runtime / PaddleOCR 模型（若内置） | 待填 | Apache-2.0 / MIT / Apache-2.0 | 本节附全文与 NOTICE |
| DeerFlow 传递依赖（逐项） | 待填 | 待逐项核查 | 本节逐项附声明 |

【占位：每引入一个随包组件，在此追加一节：名称、来源、版本、
许可证全文/版权行。Apache-2.0 组件须同时保留其 NOTICE 文件内容。】

## 7. 不随包分发、仅检测对接的外部软件

以下软件由用户自行从官方渠道安装，适用其自身条款，本产品不分发
其副本：Docker Desktop / Docker Engine、FFmpeg（可选外接时）、
Playwright 浏览器（可选下载时）、n8n（用户自托管时，其
Sustainable Use License 不允许内置进出售产品，见 docs/COMPONENTS.md）、
各模型 API 服务（用户自备账号与 Key）。

## 8. go-webview2（桌面壳，随便携版 exe 分发）

- 来源：https://github.com/jchv/go-webview2（纯 Go WebView2 绑定，
  含 go-winloader、golang.org/x/sys 依赖）
- 许可证：MIT License，Copyright (c) 2020 John Chadwick；
  Some portions Copyright (c) 2017 Serge Zaitsev
- Microsoft Edge WebView2 Runtime 为微软组件，由 Windows 系统
  提供（Windows 11 内置，Windows 10 多随 Edge 安装），本产品
  不分发其副本；缺失时启动器回退 Edge --app 窗口并提示安装。
- 图标嵌入工具 akavel/rsrc（构建期工具，不随包分发）。

## 9. UI 动效设计灵感来源（未引入其代码，clean-room 原生实现）

v1.0.2 界面动效（缓动令牌、开关弹簧回弹、数字滚动、液态
玻璃质感、卡片入场）为原生 JS/CSS 自行实现，未复制、未打包
下列任何项目的代码或组件，因此不构成对其许可证的再分发；
此处如实登记灵感来源与许可证，供后续评估引入时核查
（2026-12-29 核实官方仓库）：

| 项目 | 仓库 | 许可证 | 备注 |
|---|---|---|---|
| Liquid Glass React | rdev/liquid-glass-react | MIT | 玻璃质感灵感；原生以 backdrop-filter 近似 |
| Motion | motiondivision/motion | MIT（Motion+ 付费附加） | 弹簧/缓动设计语言参考；未用付费内容 |
| NumberFlow | barvian/number-flow | MIT | 数字滚动参考；原生 rAF 实现 |
| dnd kit | clauderic/dnd-kit | MIT | 拖拽让位参考（本版未上拖拽排序） |
| Animate UI | imskyleen/animate-ui | MIT + Commons Clause | 非纯开源：不可出售/再分发组件本身；未引入 |
| React Bits | DavidHDev/react-bits | MIT + Commons Clause | 同上限制；未引入 |
| Magic UI | magicuidesign/magicui | MIT（Pro 付费模板另售） | 未引入，未用 Pro 内容 |
| Bézier Easing | gre/bezier-easing | MIT | 缓动曲线原理参考 |

## 10. v1.3.0 开源集成模块（可选外接，不随包分发）

以下模块**不打包进便携版/源码包**，由用户在软件内确认后从官方源
（PyPI/npm）下载到本机隔离目录，或自行从官方渠道安装；适用其自身
许可证。软件只登记元数据（名称/来源/许可证/权限说明），clean-room
不对齐内容只对齐公开格式标准（Agent Skills SKILL.md、MCP Registry
server.json），不复制外部技能或服务器代码。

| 模块 | 来源 | 许可证 | 处置 |
|---|---|---|---|
| LiteLLM（核心库） | github.com/BerriAI/litellm | MIT（enterprise 目录与 litellm[proxy] 含商业许可，本软件不装不用） | 可选后端，隔离安装 |
| Mem0（mem0ai） | github.com/mem0ai/mem0 | Apache-2.0 | 可选记忆后端，默认关，数据本地 |
| OpenHands | github.com/All-Hands-AI/OpenHands | MIT | 可选编码执行器，默认关，执行走审批 |
| MCP 服务器（精选/Registry） | registry.modelcontextprotocol.io 及各仓库 | 逐项标注（官方参考服务器多为 MIT，Playwright MCP 为 Apache-2.0） | 市场一键装到隔离目录 |
| Ollama / Jan | ollama.com / jan.ai | 各自开源许可；模型权重看各模型许可 | 仅检测本机已装服务 |
| Agent Skills 格式 | agentskills.io（Anthropic 发起的开放标准） | 格式开放；导入的 SKILL.md 内容版权归原作者 | 导入/导出互通，风险扫描 |

## 公司职能部门能力包（v1.3.3 登记，2026-12-29 核实）

知识型为 clean-room 方法内置，不复制外部内容；工具/重型仅登记来源与
许可证，软件内按需安装/官方引导，不随包分发其代码。

| 项目 | 来源 | 许可证 | 用途 |
|---|---|---|---|
| Beancount | github.com/beancount/beancount | GPL-2.0 | 文本复式记账（工具型，pip 锁版本） |
| GnuCash | github.com/Gnucash/gnucash | GPL-2.0-or-later | 复式记账软件（重型引导） |
| OrangeHRM Starter | github.com/orangehrm/orangehrm | GPL-3.0-or-later | 人事系统（重型引导，高级功能付费） |
| OpenProject Community | github.com/opf/openproject | GPL-3.0 | 工程项目管理（重型引导，企业版付费） |

## 11. pip（随便携版 runtime 分发，v1.3.3 起）

- 来源：https://pypi.org/project/pip/（官方 wheel 原样随包，
  `runtime/pip-26.3.1-py3-none-any.whl`，SHA256
  5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb，
  经 python312._pth 加入 sys.path 使 `python -m pip` 可用）
- 版本：26.3.1（锁定，升级须同步更新 packaging/build_portable.py
  的版本/URL/SHA256 并重新验证）
- 许可证：MIT License，Copyright (c) The pip developers；
  wheel 内含其 LICENSE 文件（pip-26.3.1.dist-info/licenses/），
  随包分发勿删除。pip 内置 vendored 依赖适用各自许可证，
  见 wheel 内 pip/_vendor 各包的许可证文件。


## 12. v1.7.0 随包内置与目录新增（2026-12-30 官方源核实）

随 Windows 便携包分发（固定版本+SHA256 从 PyPI 官方文件入包，
许可证全文在各包 dist-info 内随包保留）：
- pypdf 7.4.2，BSD-3-Clause，PDF 文本提取。
- openpyxl 3.1.5，MIT，XLSX 读写；依赖 et_xmlfile 2.0.0，MIT。

不随包、软件内确认后从官方源隔离安装/目录登记：
- python-pptx 1.0.2，MIT（能力包，依赖 Pillow/XlsxWriter/lxml/
  typing-extensions 隔离安装）。
- DBHub（@bytebase/dbhub 2.9.0），MIT，MCP 目录项；须用只读
  数据库账号连接，只读模式不能替代账号权限。
- 百度地图 MCP（@baidumap/mcp-server-baidu-map 1.0.5），MIT，
  MCP 目录项；坐标为 BD09，与 WGS84/GCJ02 混用需转换。
MCP 目录其余条目版本已逐项锁定并在软件内标注许可证；
AGPL/GPL 条目不自动安装，须用户确认。
