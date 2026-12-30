# 智能办公室 Agent Windows 桌面壳

Go + go-webview2（纯 Go，MIT）编写的独立桌面窗口程序，
便携包根目录的 `智能办公室Agent.exe`，带专属图标（app.ico，
三条业务线轨道+节点，多尺寸 16–256）。

- 双击：单实例检查（重复双击聚焦已有窗口）→ 隐藏启动
  `_internal/runtime/pythonw.exe _internal/run.py` → 弹出独立
  应用窗口（标题「智能办公室 Agent v1.0.0」，1440×900，可最大化，
  无地址栏、无浏览器标签），先显示加载页（带版本号），
  服务就绪后自动进入界面。
- 关闭窗口即停止服务进程树。
- 系统缺 WebView2 运行时：回退 Edge `--app` 独立窗口，
  再不行打开默认浏览器并中文提示安装 WebView2 运行时。
- `智能办公室Agent.exe --stop`：按 pid 文件停止服务进程树。
- 启动失败弹中文提示框；日志写
  `%APPDATA%\MultiLineAgent\logs\launcher.log`。

## 版本号

版本单一来源是 `app/version.py`。`version.go`（窗口标题/加载页）
与 `versioninfo.json`（exe 文件属性：产品名「智能办公室 Agent」、
文件/产品版本）由 `packaging/build_portable.py` 打包时从版本源
同步生成，请勿手改；改版本只改 `app/version.py` 后重新打包。

构建（任意平台交叉编译 Windows amd64；推荐直接跑
`python3 packaging/build_portable.py` 一键打包）：

```sh
cd packaging/launcher
go install github.com/josephspurrier/goversioninfo/cmd/goversioninfo@latest
goversioninfo -o resource_windows_amd64.syso versioninfo.json
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 \
  go build -trimpath -ldflags "-H windowsgui -s -w" -o 智能办公室Agent.exe .
```

`resource_windows_amd64.syso` 同时嵌入 app.ico（图标组 ID 1，
窗口 IconId=1）与版本信息资源，exe 属性里可见产品名与版本号。
