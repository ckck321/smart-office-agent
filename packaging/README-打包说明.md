# 打包说明（Windows 为主，Linux 附带）

## 现行路线：便携版一键打包（v1.3.3 起，推荐）

```bash
python3 packaging/build_portable.py
```

产物写入 `~/workspace/your_files/` 两包，文件名带版本号（如 `智能办公室Agent-Windows便携版-v1.6.5.zip`、`智能办公室Agent-源码-v1.6.5.zip`）：Windows 便携版 zip
（根目录只有 `智能办公室Agent.exe` + `使用说明.txt` + `_internal/`）
与源码 zip。脚本自动完成：版本同步（源头 `app/version.py`）→
goversioninfo 锁版本生成图标/版本资源 → Go 交叉编译 WebView2
桌面壳 → 官方固定版本下载并核对 SHA256 后组装 runtime
（Python 3.12.10 embeddable + pip 26.3.1 wheel 随包，
`python -m pip` 可用；绝不从旧包提取运行时）→ DeerFlow 仅后端
白名单瘦身（前端/demo/changelog/helm/docs 截图不入包，
便携包目标 ≤32MB，超限中止）→ 安全扫描 → 解压按包内结构
带启动器秘密实测版本/引导码换会话/静态 ETag+gzip/主题接口。

桌面壳要点：每实例随机秘密注入后端并换会话、一次性引导码
首跳换 cookie、已有旧版服务身份校验后重启（不跑旧服务）、
8765 占用自动换端口、Job Object 防孤儿、PID 身份校验防误杀、
Edge 回退绑定生命周期。升级用户侧硬步骤（先关软件再覆盖）
写在包内使用说明顶部；数据库 schema 迁移前自动备份。

DeerFlow 后端依赖（数百 MB）不预装：包内
`_internal/准备DeerFlow执行环境.bat` 用包内 pip 按固定版本+
哈希装 uv，再按 uv.lock 同步到数据目录；全栈执行仍需
make/Node/pnpm/nginx+前端或 Docker，如实报错不假装。

未签名：SmartScreen 拦截与签名路线见下文第四节（仍适用）。

---

## 历史路线：PyInstaller + Inno Setup（未采用，仅留档）


> 结论先行：推荐 **PyInstaller onedir + Inno Setup 安装包**。onefile 每次启动
> 解压到临时目录、易被杀毒误报、且 DeerFlow 适配层需要真实文件路径，不采用
> （取舍细节见 `app.spec` 头部注释）。本机（Linux、无 Docker、内存紧张）**没有**
> 实际构建出 exe；下方“验证状态”如实标注已验证/未验证，不声称已产出可用 exe。

## 一、产物形态

| 阶段 | 产物 | 说明 |
|---|---|---|
| PyInstaller | `dist/MultiLineAgent/`（含 `MultiLineAgent.exe` + `_internal/`） | onedir；`_internal` 内含 `static/`、`docs/`、`vendor/deer-flow/`（含其 LICENSE） |
| Inno Setup | `dist/installer/MultiLineAgent-Setup-<版本>.exe` | 对外分发只发这个安装包，不要裸发 onedir 文件夹 |

无法内置、靠检测补齐的两项（硬性要求：不降级、不假装就绪）：

- **Docker 本体**：涉及 WSL2/虚拟化与管理员权限，Docker Desktop 另有自身许可
  条款，不能塞进安装包。安装程序说明页会检测 `docker` 命令是否存在并如实
  显示；首次启动设置向导再检测 Docker 服务是否真正运行（见 `docs/API.md`
  的 `/api/setup/status`）。
- **模型账号/API Key**：不内置任何账号。首次启动向导中填写 Base URL、Key、
  模型名，向导真实请求模型服务做连通性检测；通过前任务执行接口返回 409，
  界面停留在向导，不以模拟结果冒充真实执行。

## 二、Windows 构建步骤

前置（构建机）：

1. Python 3.12 64 位（python.org 官方安装包，勾选 *Add to PATH*）。
2. Inno Setup 6（jrsoftware.org 官方渠道）。
3. 简体中文语言文件 `ChineseSimplified.isl` 放到 Inno Setup 的 `Languages`
   目录（官方翻译库提供）。缺此文件时 `installer.iss` 编译直接报错——这是
   故意的，不静默退回英文界面。
4. 项目源码完整：`run.py`、`static/`、`docs/`、`vendor/deer-flow/`（含
   LICENSE）、`THIRD_PARTY_NOTICES.md` 齐全，缺一构建中止。

构建：

```bat
cd <项目根目录>
packaging\build_windows.bat
```

脚本自动：检查 Python 与必需文件 → 建 `.venv-build` → 装 PyInstaller 6.x
（及 `requirements.txt`，若有）→ 按 `packaging/app.spec` 打 onedir →
检测到 Inno Setup 时继续编译安装包。每步失败即中止并报退出码。

手动分步（排障时用）：

```bat
python -m venv .venv-build
.venv-build\Scripts\python -m pip install "pyinstaller>=6,<7"
.venv-build\Scripts\python -m PyInstaller packaging\app.spec --noconfirm --clean
ISCC.exe packaging\installer.iss
```

可选：把正式图标放为 `packaging/app.ico`（spec 自动拾取）；正式对外版关闭
控制台窗口：构建前 `set MLA_CONSOLE=0`（自用期建议保留控制台看日志）。

构建后冒烟（Windows 实机必做，未做前不要对外分发）：

1. 双击 `dist\MultiLineAgent\MultiLineAgent.exe`，确认本地界面打开、
   设置向导出现、Docker/模型检测结果与本机实际一致。
2. 用安装包在干净机器（或虚拟机）装一遍：中文界面、桌面快捷方式（可选
   任务）、开始菜单、卸载后程序文件清除、用户数据保留。
3. 补齐 Docker + 真实 API Key 后跑一条真实任务，确认 DeerFlow 适配层
   真实执行（这是最终验证项，见下）。

## 三、Linux 构建

```bash
bash packaging/build_linux.sh   # 产物 dist/MultiLineAgent/MultiLineAgent
```

PyInstaller **不能交叉编译**：Linux 产物不是 exe，不能发给 Windows 用户；
Linux 构建仅供本机自用验证/服务器部署。

## 四、代码签名与 SmartScreen

- 未签名 exe/安装包在 Windows 上会触发 SmartScreen“未知发布者”警告，用户
  需手动“更多信息 → 仍要运行”；自用阶段可接受，**对外出售前必须签名**。
- 签名路线（任选其一，均为付费/需身份核验，待用户决策）：
  - OV 代码签名证书：签名后仍需积累下载信誉，SmartScreen 警告随信誉逐步消失；
  - EV 代码签名证书：信誉建立更快（具体政策以微软现行规则为准，购买前核实）；
  - Microsoft Azure Trusted Signing（原 Azure Code Signing）：按月订阅，
    需满足其地区/主体资格要求，购买前核实。
- 签名对象与顺序：先签 onedir 内的 exe（及自有 dll，如有），再编译安装包，
  最后签安装包本身；签名时带时间戳（`/tr` + `/td sha256`），证书过期后
  已签文件仍有效。`installer.iss` 中已预留 `SignTool` 注释行，配好 Inno
  Setup 的 SignTool 命令后取消注释。
- 不要用 UPX 压缩（spec 已关闭）：易触发杀毒误报且破坏签名完整性预期。
- 杀毒误报处理：向主流杀毒厂商提交误报申诉（各厂商有官方通道），并保留
  构建日志与哈希以便申诉；不要通过加壳/混淆“绕过”检测。

## 五、Docker 与 API Key 补齐路径（给最终用户的话术口径）

1. **Docker**：从官方渠道安装 Docker Desktop
   （https://www.docker.com/products/docker-desktop/），Windows 版需启用
   WSL2；安装后启动 Docker Desktop，等其状态为运行中，再打开本软件，
   向导会自动复检。注意 Docker Desktop 对大型企业有付费订阅条款，用户
   自行确认其许可适用性（见 `docs/COMPONENTS.md`）。
2. **模型 API Key**：在向导中为至少一条线填写模型服务的 Base URL、API Key
   与模型名，点检测——向导真实请求模型服务验证；失败会给出具体错误，
   按提示修正（地址、Key 权限、余额、网络）后重试。Key 只存本机配置
   （权限受限）、不回显明文、不写日志；不要把 Key 发给任何人代填。
3. 两项未就绪时软件停留在设置向导、拒绝执行任务——这是完整版的门禁行为，
   不是故障，也不存在“先用模拟模式凑合”的降级入口。

## 六、验证状态（如实标注）

已在本机验证（Linux，2026-12-29）：

- `app.spec` 通过 Python 语法编译检查；`build_linux.sh` 通过 `bash -n`
  语法检查。（仅语法级，未实际运行打包——本机内存紧张且 `run.py` 等
  尚在并行开发，跑重型构建无意义。）
- 组件许可证经官方/公开来源核查（见 `docs/COMPONENTS.md`，含 n8n
  Sustainable Use License、FFmpeg LGPL/GPL 构建差异）。

未验证（需 Windows 实机 + 真实环境，最终验证项）：

- Windows 上 PyInstaller 实际打包、exe 启动、界面与向导行为；
- Inno Setup 编译（含中文语言文件）、安装/卸载/快捷方式全流程；
- Docker 沙箱真实隔离、真实 API Key 下 DeerFlow 真实任务执行；
- 代码签名与 SmartScreen 实际表现（尚未购证书）；
- `vendor/deer-flow` 完整文件清单与体积（克隆/集成由协调者完成，
  spec 采用“排除 .git/node_modules/.venv 后全带”的策略，集成后需复核
  产物大小与适配层路径）。
