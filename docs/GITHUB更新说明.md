# GitHub 仓库与全自动更新说明（v1.5.6）

你的私有仓库已经建好：`ckck321/smart-office-agent`。软件默认就指向这个仓库，不用再填仓库名。仓库是私有的，软件检查更新时需要一个只读 Token；Token 只填在软件里、只存本机，不要发到聊天里。

## 最简单推送：GitHub Desktop（推荐）

1. 解压「智能办公室Agent-Git仓库.zip」，得到一个文件夹。
2. 打开 GitHub Desktop，菜单 `File → Add local repository`，选择刚解压的文件夹。
3. 点右上角 `Publish repository`；如果它让你选仓库，选已有的 `ckck321/smart-office-agent` 并保持 Private。
4. 以后有新提交时，点 `Push origin` 即可。标签会随发布一起推送；若界面只推分支，再在命令行执行 `git push origin --tags`。

## 命令行三行

在解压后的仓库文件夹里打开终端，执行：

```bash
git remote add origin https://github.com/ckck321/smart-office-agent.git
git push -u origin main
git push origin --tags
```

推送时按 GitHub 提示在浏览器登录授权，不要把密码或 Token 发给任何人。

## 软件里一键更新

1. 打开软件，点右上角「检查更新」。
2. 仓库已默认填好 `ckck321/smart-office-agent`。因为是私有仓库，第一次在 Token 框填只读 Token 后保存；以后不用再填。
3. 有新版点「下载并准备更新」，下载校验通过后关闭软件再重新打开，自动完成更新。`data/` 与 `knowledge/` 原样保留，知识库不用重新吸收。

## 以后发新版

改 `app/version.py` 版本号，提交并打标签后推送：

```bash
git tag v1.5.6
git push origin main --tags
```

GitHub Actions 会自动测试、打包并发布 Release。也可以本地运行 `python3 packaging/release.py` 后手动上传 Release。

## 更新安全规则

- 只从 `ckck321/smart-office-agent`（或你改填的仓库）下载，只访问 GitHub 域名。
- Release 必须提供便携包 SHA256，校验不过拒绝安装。
- 更新前界面确认；替换前备份旧程序到 `.update-backup/`，失败自动回滚；`data/`、`knowledge/` 永不覆盖。
- `.gitignore` 已排除数据、知识库、Key、本机配置、缓存、数据库、打包产物和 DeerFlow 上游本体。

本地开发需要 DeerFlow vendor 时：

```bash
git clone https://github.com/bytedance/deer-flow vendor/deer-flow
cd vendor/deer-flow && git checkout bb78b6d65010565d93c09bc05d86e3e5fdd68116
```

## v1.5.6 全自动更新（不用手动）
- 自动更新开关默认开：启动后与每 6 小时后台检查，有新版自动下载、校验 SHA256 并暂存。
- 界面顶部提示「新版已准备好，重启自动更新」：点「立即重启更新」一键完成；点「下次启动再说」则下次打开自动完成。data/knowledge 保留，失败回滚。
- 「检查更新」按钮保留，可随时手动查。
- 私有仓库只需授权一次：软件设置里有四步只读 Token 引导（Contents Read-only，只选本仓库），保存后以后全自动。仓库改公开则免 Token，但代码任何人可见。

## v1.6.5 压缩包带版本号

便携包/源码包文件名含版本号（`智能办公室Agent-Windows便携版-vX.Y.Z.zip`、`智能办公室Agent-源码-vX.Y.Z.zip`）；Release 资产与 SHA256SUMS 同步，更新器优先认带版本号便携包并兼容旧名。

## v1.6.6 启动卡死紧急修复

带版本号便携包覆盖保留 data/knowledge；之后自动更新。

## v1.6.7 upgrade 探查硬截止

探查 5 秒超时延期打开界面；一键修复真正清锁；压缩包带版本号。


## v1.7.0 热升级分级
更新下载校验后与当前程序逐文件哈希对比：只改 `_internal/app`、
`_internal/static`、`_internal/docs`、`_internal/run.py`、README、
THIRD_PARTY_NOTICES、使用说明为 TierA，可点横幅「不关窗口热升级」
（停后端→换文件→重启后端→界面自动刷新，失败回滚）；含 exe/
运行时/vendor 变更为 TierB，需重开一次。v1.6.7→v1.7.0 本身含
桌面程序变更，需重启一次，之后小更新可热升级。重试 5 次仍失败
会隔离更新清单、旧版正常打开，在软件里点检查更新重新下载即可。
