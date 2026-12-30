// 智能办公室 Agent Windows 桌面壳（WebView2 独立窗口，无浏览器、无黑框）。
//
// 双击：单实例检查 → 隐藏启动 _internal/runtime/pythonw.exe 服务 →
// 弹出独立应用窗口（标题「智能办公室 Agent」、专属图标），窗口内先显示
// 加载页，服务就绪后自动进入界面。关闭窗口即停止服务进程树。
// 系统缺 WebView2 运行时时回退 Edge --app 独立窗口（无地址栏），
// 壳进程等待 Edge 窗口关闭后才停止服务，不留孤儿进程。
// --stop：按 pid 文件停止服务进程树（先校验进程身份，防 PID 复用误杀）。
//
// 安全与健壮性（v1.3.3）：
//   - 每实例随机秘密 MLA_BOOT_SECRET + 一次性引导码 MLA_BOOTSTRAP_CODE
//     经环境变量注入后端；壳先以秘密换会话验证，再让窗口首跳
//     /api/auth/bootstrap?code=… 换 HttpOnly 会话 cookie 进入界面，
//     未认证的本机其他程序拿不到本地令牌。
//   - 已有本软件服务在 8765 运行（旧版/孤儿）时校验版本与进程身份：
//     身份可确认则停止并以当前版本+新秘密重启（升级不跑旧服务）；
//     身份不可确认绝不误杀，改用其他端口启动。
//   - 8765 被其他程序占用时自动换端口（8766…）并传给后端。
//   - 后端（及 Edge 回退）加入 Job Object（KILL_ON_JOB_CLOSE）：
//     壳进程无论正常关闭还是崩溃，子进程随之终止，不留孤儿。
//   - pid 文件记录 pid+exe 路径+进程创建时间+端口+版本，停止前
//     逐项核对（OpenProcess/QueryFullProcessImageName/GetProcessTimes）。
package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	webview2 "github.com/jchv/go-webview2"
)

const (
	appName     = "智能办公室 Agent"
	defaultPort = 8765
)

// 窗口标题带版本号（appVersion 见 version.go，源头 app/version.py）。
var title = "智能办公室 Agent v" + appVersion

var (
	user32        = syscall.NewLazyDLL("user32.dll")
	messageBoxW   = user32.NewProc("MessageBoxW")
	findWindowW   = user32.NewProc("FindWindowW")
	setForeground = user32.NewProc("SetForegroundWindow")
	showWindow    = user32.NewProc("ShowWindow")
	shell32       = syscall.NewLazyDLL("shell32.dll")
	shellExecuteW = shell32.NewProc("ShellExecuteW")
	kernel32      = syscall.NewLazyDLL("kernel32.dll")
	createMutexW  = kernel32.NewProc("CreateMutexW")
	getLastError  = kernel32.NewProc("GetLastError")
	createJobW    = kernel32.NewProc("CreateJobObjectW")
	setJobInfo    = kernel32.NewProc("SetInformationJobObject")
	assignJob     = kernel32.NewProc("AssignProcessToJobObject")
	openProcess   = kernel32.NewProc("OpenProcess")
	queryImage    = kernel32.NewProc("QueryFullProcessImageNameW")
	getProcTimes  = kernel32.NewProc("GetProcessTimes")
	closeHandle   = kernel32.NewProc("CloseHandle")
)

func msgBox(text string, icon uintptr) {
	t, _ := syscall.UTF16PtrFromString(title)
	b, _ := syscall.UTF16PtrFromString(text)
	messageBoxW.Call(0, uintptr(unsafe.Pointer(b)),
		uintptr(unsafe.Pointer(t)), icon)
}

var exeRoot string

// restartForUpdate 一键重启更新标志（监视线程写、主流程读，原子访问）。
var restartForUpdate atomic.Bool

func restartRequestPath() string {
	return filepath.Join(exeRoot, "update-restart-request.json")
}

// consumeRestartRequest 检测并消费后端写的一键重启更新请求。
func consumeRestartRequest() bool {
	if _, err := os.Stat(restartRequestPath()); err != nil {
		return false
	}
	_ = os.Remove(restartRequestPath())
	restartForUpdate.Store(true)
	logLine("收到一键重启更新请求，关窗重启")
	return true
}

// relaunchForUpdate 停后端后重新拉起 exe，新进程启动时
// applyPendingUpdate 自动完成替换（保留 data/knowledge，失败回滚）。
func relaunchForUpdate(b *backend) {
	if b != nil {
		b.stop()
		b.cmd = nil
	}
	// 等旧后端退出、单实例锁释放后再拉起（新进程也会等待锁）。
	time.Sleep(800 * time.Millisecond)
	cmd := exec.Command(filepath.Join(exeRoot, "智能办公室Agent.exe"))
	cmd.Dir = exeRoot
	if err := cmd.Start(); err != nil {
		logLine("重启更新拉起新进程失败：%v", err)
		msgBox("新版已准备好，但自动重开失败。\n请双击软件图标打开，即自动完成更新；数据与知识库保留。", 0x40)
	}
}

func portableMode() bool {
	// v1.5.3 极简：默认「数据随软件走」，软件文件夹可写就存
	// data/knowledge，不用点迁移；只有用户关掉开关（留下
	// 数据在本机.txt）或文件夹不可写时才用本机 AppData。
	if exeRoot == "" {
		return false
	}
	if _, err := os.Stat(filepath.Join(exeRoot, "数据在本机.txt")); err == nil {
		return false
	}
	if err := os.MkdirAll(filepath.Join(exeRoot, "data"), 0o755); err != nil {
		return false
	}
	probe := filepath.Join(exeRoot, "data", ".write-probe")
	if err := os.WriteFile(probe, []byte("ok"), 0o644); err != nil {
		return false
	}
	_ = os.Remove(probe)
	return true
}

func appDataDir() string {
	if portableMode() {
		return filepath.Join(exeRoot, "data")
	}
	base := os.Getenv("APPDATA")
	if base == "" {
		base, _ = os.UserHomeDir()
	}
	return filepath.Join(base, "MultiLineAgent")
}

func pidFile() string { return filepath.Join(appDataDir(), "launcher.pid") }

func logLine(format string, args ...any) {
	_ = os.MkdirAll(filepath.Join(appDataDir(), "logs"), 0o755)
	f, err := os.OpenFile(filepath.Join(appDataDir(), "logs", "launcher.log"),
		os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return
	}
	defer f.Close()
	fmt.Fprintf(f, "[%s] %s\n", time.Now().Format("2006-01-02 15:04:05"),
		fmt.Sprintf(format, args...))
}

// ---------- 进程身份（防 PID 复用误杀） ----------

type pidRecord struct {
	Pid     int    `json:"pid"`
	Exe     string `json:"exe"`
	Created uint64 `json:"created_filetime"`
	Port    int    `json:"port"`
	Version string `json:"version"`
}

func readPidRecord() (pidRecord, bool) {
	data, err := os.ReadFile(pidFile())
	if err != nil {
		return pidRecord{}, false
	}
	var rec pidRecord
	if json.Unmarshal(data, &rec) == nil && rec.Pid > 0 {
		return rec, true
	}
	// 兼容旧版纯 pid 格式（无创建时间，身份校验从严走路径匹配）
	if pid, err := strconv.Atoi(strings.TrimSpace(string(data))); err == nil && pid > 0 {
		return pidRecord{Pid: pid}, true
	}
	return pidRecord{}, false
}

func writePidRecord(rec pidRecord) {
	_ = os.MkdirAll(appDataDir(), 0o755)
	data, _ := json.Marshal(rec)
	_ = os.WriteFile(pidFile(), data, 0o644)
}

// processIdentity 返回 pid 的 exe 全路径与创建时间（FILETIME）。
func processIdentity(pid int) (string, uint64, bool) {
	const processQueryLimited = 0x1000
	h, _, _ := openProcess.Call(processQueryLimited, 0, uintptr(pid))
	if h == 0 {
		return "", 0, false
	}
	defer closeHandle.Call(h)
	buf := make([]uint16, 1024)
	size := uint32(len(buf))
	r, _, _ := queryImage.Call(h, 0, uintptr(unsafe.Pointer(&buf[0])),
		uintptr(unsafe.Pointer(&size)))
	if r == 0 {
		return "", 0, false
	}
	exe := syscall.UTF16ToString(buf[:size])
	var created, exited, kernel, user [2]uint32
	r, _, _ = getProcTimes.Call(h,
		uintptr(unsafe.Pointer(&created)), uintptr(unsafe.Pointer(&exited)),
		uintptr(unsafe.Pointer(&kernel)), uintptr(unsafe.Pointer(&user)))
	if r == 0 {
		return exe, 0, false
	}
	return exe, uint64(created[1])<<32 | uint64(created[0]), true
}

// identityMatches 校验 pid 确为 pid 文件记录的那个后端进程：
// exe 路径须为本软件 runtime 下的 pythonw.exe；记录了创建时间时
// 必须精确一致（PID 被复用时创建时间必然不同，绝不误杀）。
func identityMatches(rec pidRecord) bool {
	exe, created, ok := processIdentity(rec.Pid)
	if !ok {
		return false
	}
	lower := strings.ToLower(filepath.Clean(exe))
	if filepath.Base(lower) != "pythonw.exe" ||
		!strings.Contains(lower, filepath.Join("_internal", "runtime")) {
		return false
	}
	if rec.Exe != "" &&
		!strings.EqualFold(filepath.Clean(exe), filepath.Clean(rec.Exe)) {
		return false
	}
	if rec.Created != 0 && created != rec.Created {
		return false
	}
	return true
}

func killTree(pid int) {
	cmd := exec.Command("taskkill", "/PID", strconv.Itoa(pid), "/T", "/F")
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
	_ = cmd.Run()
}

// stopRecorded 仅在身份校验通过时停止 pid 文件记录的进程。
func stopRecorded() bool {
	rec, ok := readPidRecord()
	if !ok {
		return false
	}
	if !identityMatches(rec) {
		logLine("pid 文件进程身份校验未通过（pid=%d），拒绝停止以防误杀", rec.Pid)
		return false
	}
	killTree(rec.Pid)
	_ = os.Remove(pidFile())
	logLine("已停止记录的后端进程 pid=%d port=%d version=%s",
		rec.Pid, rec.Port, rec.Version)
	return true
}

func stop() {
	if stopRecorded() {
		msgBox("智能办公室 Agent 已停止。", 0x40)
		return
	}
	if _, ok := readPidRecord(); ok {
		_ = os.Remove(pidFile()) // 失效记录清掉，避免下次误判
		msgBox("未能确认记录中进程的身份，为防误杀没有停止任何进程。\n"+
			"如软件仍在运行，请关闭软件窗口，或在任务管理器中结束 pythonw.exe。", 0x30)
		return
	}
	msgBox("软件当前没有运行。", 0x40)
}

// ---------- Job Object（壳退出/崩溃不留孤儿） ----------

type jobBasicLimit struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}

type jobExtendedLimit struct {
	BasicLimitInformation jobBasicLimit
	IoInfo                [6]uint64
	ProcessMemoryLimit    uintptr
	JobMemoryLimit        uintptr
	PeakProcessMemoryUsed uintptr
	PeakJobMemoryUsed     uintptr
}

var jobHandle uintptr // 进程生命周期内保持打开，退出时由系统关闭

func initJob() {
	h, _, _ := createJobW.Call(0, 0)
	if h == 0 {
		logLine("CreateJobObject 失败，退化为关窗时手动停止子进程")
		return
	}
	info := jobExtendedLimit{}
	info.BasicLimitInformation.LimitFlags = 0x2000 // KILL_ON_JOB_CLOSE
	const jobExtendedLimitInfo = 9
	r, _, _ := setJobInfo.Call(h, jobExtendedLimitInfo,
		uintptr(unsafe.Pointer(&info)), unsafe.Sizeof(info))
	if r == 0 {
		logLine("SetInformationJobObject 失败，退化为手动停止")
		closeHandle.Call(h)
		return
	}
	jobHandle = h
}

func assignToJob(proc *os.Process) {
	if jobHandle == 0 || proc == nil {
		return
	}
	const processSetQuotaTerminate = 0x0100 | 0x0001
	h, _, _ := openProcess.Call(processSetQuotaTerminate, 0,
		uintptr(proc.Pid))
	if h == 0 {
		logLine("OpenProcess 失败 pid=%d，关窗时手动停止", proc.Pid)
		return
	}
	defer closeHandle.Call(h)
	r, _, _ := assignJob.Call(jobHandle, h)
	if r == 0 {
		logLine("AssignProcessToJobObject 失败 pid=%d，关窗时手动停止", proc.Pid)
	}
}

// ---------- 单实例与服务探测 ----------

func findAppWindow() uintptr {
	for _, t := range []string{title, appName} {
		p, _ := syscall.UTF16PtrFromString(t)
		hwnd, _, _ := findWindowW.Call(0, uintptr(unsafe.Pointer(p)))
		if hwnd != 0 {
			return hwnd
		}
	}
	return 0
}

// singleInstance 返回 false 表示已有实例在运行（并尝试聚焦其窗口）。
// v1.6.0：更新重启时旧实例可能还没完全退出，等待最多 15 秒再判定，
// 避免新进程因单实例直接退出、更新永远不执行。
func singleInstance() bool {
	name, _ := syscall.UTF16PtrFromString("MultiLineAgentDesktopShell")
	deadline := time.Now().Add(15 * time.Second)
	for {
		createMutexW.Call(0, 1, uintptr(unsafe.Pointer(name)))
		errCode, _, _ := getLastError.Call()
		if errCode != 183 { // 非 ERROR_ALREADY_EXISTS
			return true
		}
		if time.Now().After(deadline) {
			break
		}
		time.Sleep(500 * time.Millisecond)
	}
	if hwnd := findAppWindow(); hwnd != 0 {
		showWindow.Call(hwnd, 9) // SW_RESTORE
		setForeground.Call(hwnd)
	} else {
		msgBox("智能办公室 Agent 已在运行。\n"+
			"升级时请先关闭旧版窗口，再打开新版。", 0x40)
	}
	return false
}

// stopBackendForUpdate 更新替换前停旧后端：身份可确认才停；
// 仍有本软件服务在跑且停不掉时返回错误，更新延期绝不硬搬文件。
func stopBackendForUpdate() error {
	if _, isApp := probeVersion(defaultPort); !isApp {
		return nil
	}
	if !stopRecorded() {
		return fmt.Errorf("旧版服务仍在运行且进程身份不可确认，更新延期：请关闭旧版窗口后重新打开")
	}
	for i := 0; i < 40; i++ {
		if _, isApp := probeVersion(defaultPort); !isApp {
			return nil
		}
		time.Sleep(250 * time.Millisecond)
	}
	return fmt.Errorf("旧版服务未及时退出，更新延期：请关闭旧版窗口后重新打开")
}

func baseURL(port int) string {
	return "http://127.0.0.1:" + strconv.Itoa(port)
}

// probeVersion 探测端口上是否为本软件及其版本（/api/version 公开接口）。
func probeVersion(port int) (version string, isApp bool) {
	client := &http.Client{Timeout: 900 * time.Millisecond}
	resp, err := client.Get(baseURL(port) + "/api/version")
	if err != nil {
		return "", false
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 65536))
	if resp.StatusCode != 200 {
		return "", false
	}
	var info struct {
		Name    string `json:"name"`
		Version string `json:"version"`
	}
	if json.Unmarshal(body, &info) != nil || info.Name != appName {
		return "", false
	}
	return info.Version, true
}

func portFree(port int) bool {
	ln, err := net.Listen("tcp", "127.0.0.1:"+strconv.Itoa(port))
	if err != nil {
		return false
	}
	_ = ln.Close()
	return true
}

func randomHex(bytes int) string {
	buf := make([]byte, bytes)
	if _, err := rand.Read(buf); err != nil {
		// 随机源失败绝不降级为可预测秘密
		msgBox("启动失败：系统随机源不可用。", 0x10)
		os.Exit(1)
	}
	return hex.EncodeToString(buf)
}

// exchangeSession 用每实例秘密向后端换会话，验证秘密注入生效。
func exchangeSession(port int, secret string) bool {
	req, err := http.NewRequest(http.MethodPost,
		baseURL(port)+"/api/auth/session", strings.NewReader("{}"))
	if err != nil {
		return false
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-MLA-Boot-Secret", secret)
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 65536))
	return resp.StatusCode == 200
}

// ---------- 加载/错误页 ----------

var loadingHTML = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>智能办公室 Agent v` + appVersion + `</title><style>
body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;
justify-content:center;background:#0b101c;color:#e5e7eb;
font-family:"Segoe UI","Microsoft YaHei",sans-serif}
.logo{font-size:34px;font-weight:700;letter-spacing:2px}
.logo span{color:#2dd4bf}
.bar{width:260px;height:6px;border-radius:3px;background:rgba(255,255,255,.12);
margin:28px 0 14px;overflow:hidden}
.bar i{display:block;height:100%;width:40%;border-radius:3px;background:#2dd4bf;
animation:slide 1.2s ease-in-out infinite alternate}
@keyframes slide{from{transform:translateX(0)}to{transform:translateX(160px)}}
p{color:#9ca3af;font-size:14px;margin:0}
</style></head><body>
<div class="logo">智能办公室 <span>Agent</span></div>
<p style="margin-top:10px">v` + appVersion + `</p>
<div class="bar"><i></i></div>
<p>正在启动本地服务，请稍候…</p>
</body></html>`

func errorHTML(msg string) string {
	return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>智能办公室 Agent v` + appVersion + `</title><style>
body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;
justify-content:center;background:#0b101c;color:#e5e7eb;padding:40px;
font-family:"Segoe UI","Microsoft YaHei",sans-serif;text-align:center}
h1{font-size:24px} p{color:#fca5a5;line-height:1.8;max-width:640px}
</style></head><body><h1>启动失败</h1><p>` + msg + `</p>
<p style="color:#9ca3af">关闭窗口后重新双击「智能办公室Agent.exe」可重试。</p>
</body></html>`
}

// ---------- Edge 回退（绑定生命周期，不留孤儿） ----------

// edgeAppFallback 缺 WebView2 时用 Edge --app 独立窗口打开引导地址，
// 并等待其窗口关闭后才返回（调用方随后停止后端）。
func edgeAppFallback(bootstrapURL string) bool {
	candidates := []string{
		filepath.Join(os.Getenv("ProgramFiles(x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
		filepath.Join(os.Getenv("ProgramFiles"), "Microsoft", "Edge", "Application", "msedge.exe"),
	}
	for _, edge := range candidates {
		if _, err := os.Stat(edge); err != nil {
			continue
		}
		cmd := exec.Command(edge, "--app="+bootstrapURL, "--no-first-run",
			"--user-data-dir="+filepath.Join(appDataDir(), "edge-app"))
		if err := cmd.Start(); err != nil {
			continue
		}
		assignToJob(cmd.Process)
		logLine("Edge 回退窗口已启动 pid=%d，等待其关闭", cmd.Process.Pid)
		exited := make(chan struct{})
		go func() { _ = cmd.Wait(); close(exited) }()
		// Edge 首进程可能转交子进程后退出：以窗口存在为准，
		// 进程已退出且连续多次找不到窗口才判定关闭。
		missing := 0
		for {
			if consumeRestartRequest() {
				killTree(cmd.Process.Pid)
				return true
			}
			select {
			case <-exited:
				if findAppWindow() == 0 {
					missing++
					if missing >= 3 {
						logLine("Edge 回退窗口已关闭")
						return true
					}
				} else {
					missing = 0
				}
				time.Sleep(2 * time.Second)
			case <-time.After(2 * time.Second):
			}
		}
	}
	verb, _ := syscall.UTF16PtrFromString("open")
	target, _ := syscall.UTF16PtrFromString(bootstrapURL)
	shellExecuteW.Call(0, uintptr(unsafe.Pointer(verb)),
		uintptr(unsafe.Pointer(target)), 0, 0, 1)
	return false
}

// ---------- 主流程 ----------

type backend struct {
	cmd    *exec.Cmd
	exited chan error
	port   int
	secret string
	code   string
}

func (b *backend) bootstrapURL() string {
	return baseURL(b.port) + "/api/auth/bootstrap?code=" + b.code
}

func (b *backend) stop() {
	if b.cmd != nil && b.cmd.Process != nil {
		killTree(b.cmd.Process.Pid) // 本壳启动的进程，身份确定
	}
	_ = os.Remove(pidFile())
}

// startBackend 选端口并启动后端：
// 8765 上已有本软件（任意版本）且身份可确认 → 停止后同端口重启
// （版本不一致/秘密未知都必须重启，不跑旧服务）；身份不可确认或
// 被其他程序占用 → 自动换端口，绝不误杀。
func startBackend(internal, pythonw, runPy string) (*backend, error) {
	secret := randomHex(32)
	code := randomHex(24)
	logPath := filepath.Join(appDataDir(), "logs", "launcher.log")

	if version, isApp := probeVersion(defaultPort); isApp {
		if version != appVersion {
			logLine("检测到旧版服务 v%s 在 %d 运行，准备重启为 v%s",
				version, defaultPort, appVersion)
		} else {
			logLine("检测到同版本服务在 %d 运行（秘密未知），重启以注入新秘密",
				defaultPort)
		}
		if !stopRecorded() {
			logLine("旧服务进程身份不可确认，不误杀，改用其他端口启动")
		} else {
			for i := 0; i < 20 && !portFree(defaultPort); i++ {
				time.Sleep(250 * time.Millisecond)
			}
		}
	}

	candidates := []int{}
	for p := defaultPort; p < defaultPort+10; p++ {
		candidates = append(candidates, p)
	}
	var lastErr error
	for _, port := range candidates {
		if !portFree(port) {
			logLine("端口 %d 被占用，尝试下一个", port)
			continue
		}
		logFile, _ := os.OpenFile(logPath,
			os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
		cmd := exec.Command(pythonw, runPy, "--port", strconv.Itoa(port))
		cmd.Dir = internal
		cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true}
		env := []string{}
		for _, kv := range os.Environ() {
			if strings.HasPrefix(kv, "MLA_BOOT_SECRET=") ||
				strings.HasPrefix(kv, "MLA_BOOTSTRAP_CODE=") {
				continue
			}
			env = append(env, kv)
		}
		extraEnv := []string{"MLA_PORTABLE_ROOT=" + exeRoot}
		if portableMode() {
			extraEnv = append(extraEnv,
				"MLA_DATA_DIR="+filepath.Join(exeRoot, "data"),
				"MLA_KNOWLEDGE_DIR="+filepath.Join(exeRoot, "knowledge"))
		}
		cmd.Env = append(append(env, extraEnv...),
			"MLA_BOOT_SECRET="+secret, "MLA_BOOTSTRAP_CODE="+code)
		if logFile != nil {
			cmd.Stdout = logFile
			cmd.Stderr = logFile
		}
		if err := cmd.Start(); err != nil {
			lastErr = err
			continue
		}
		assignToJob(cmd.Process)
		exited := make(chan error, 1)
		go func() { exited <- cmd.Wait() }()
		b := &backend{cmd: cmd, exited: exited, port: port,
			secret: secret, code: code}
		// 等待就绪并校验版本一致（防端口竞态下连到别人的服务）
		deadline := time.Now().Add(30 * time.Second)
		ready := false
		for time.Now().Before(deadline) {
			if version, isApp := probeVersion(port); isApp {
				if version == appVersion {
					ready = true
				} else {
					logLine("端口 %d 上服务版本 v%s 与壳 v%s 不一致",
						port, version, appVersion)
				}
				break
			}
			select {
			case err := <-exited:
				lastErr = fmt.Errorf("服务退出：%v", err)
				deadline = time.Time{} // 跳出等待，换端口重试
			default:
				time.Sleep(300 * time.Millisecond)
			}
		}
		if !ready {
			killTree(cmd.Process.Pid)
			if lastErr == nil {
				lastErr = fmt.Errorf("服务 30 秒内未就绪（端口 %d）", port)
			}
			continue
		}
		if !exchangeSession(port, secret) {
			b.stop()
			return nil, fmt.Errorf("启动器秘密换会话失败，后端认证异常")
		}
		_, created, _ := processIdentity(cmd.Process.Pid)
		writePidRecord(pidRecord{Pid: cmd.Process.Pid, Exe: pythonw,
			Created: created, Port: port, Version: appVersion})
		logLine("后端已就绪 port=%d pid=%d version=v%s（秘密换会话成功）",
			port, cmd.Process.Pid, appVersion)
		return b, nil
	}
	if lastErr == nil {
		lastErr = fmt.Errorf("8765-8774 端口均被占用")
	}
	return nil, lastErr
}

func main() {
	if exe, err := os.Executable(); err == nil {
		exeRoot = filepath.Dir(exe)
	}
	for _, arg := range os.Args[1:] {
		if arg == "--stop" || arg == "-stop" {
			stop()
			return
		}
	}
	// v1.6.0：先拿单实例锁（等待旧实例退出）再自愈/更新，
	// 旧窗口还开着时绝不替换程序文件。
	if !singleInstance() {
		return
	}
	prepareForUpdate = stopBackendForUpdate
	if recoverInterruptedUpdate() {
		return // 已恢复完整程序并拉起，当前进程退出
	}
	if applyPendingUpdate() {
		return // 已更新并启动新版，旧进程退出
	}
	// 清掉上次运行残留的重启请求，只认本次运行的请求；
	// 必须在后端启动前清，避免误删用户刚点的请求。
	_ = os.Remove(restartRequestPath())
	initJob()

	exe, err := os.Executable()
	if err != nil {
		msgBox("启动失败：无法定位软件目录。", 0x10)
		return
	}
	root := filepath.Dir(exe)
	internal := filepath.Join(root, "_internal")
	pythonw := filepath.Join(internal, "runtime", "pythonw.exe")
	runPy := filepath.Join(internal, "run.py")
	for _, p := range []string{pythonw, runPy} {
		if _, err := os.Stat(p); err != nil {
			msgBox("启动失败：软件文件不完整，缺少\n"+p+
				"\n\n请完整解压新版压缩包，覆盖到当前软件文件夹（保留 data 与 knowledge，不要删除），不要在压缩包里直接双击。", 0x10)
			return
		}
	}
	_ = os.MkdirAll(filepath.Join(appDataDir(), "logs"), 0o755)
	logPath := filepath.Join(appDataDir(), "logs", "launcher.log")

	b, err := startBackend(internal, pythonw, runPy)
	if err != nil {
		msgBox(fmt.Sprintf("启动失败：%v\n\n请查看日志：\n%s", err, logPath), 0x10)
		return
	}
	defer b.stop() // 关窗口/回退窗口关闭后停止后端；崩溃时 Job Object 兜底

	// 独立桌面窗口（WebView2 真壳，无地址栏、无浏览器标签）。
	w := webview2.NewWithOptions(webview2.WebViewOptions{
		Debug:    false,
		DataPath: filepath.Join(appDataDir(), "webview2"),
		WindowOptions: webview2.WindowOptions{
			Title:  title,
			Width:  1440,
			Height: 900,
			IconId: 1, // rsrc 嵌入的 app.ico 资源 ID
			Center: true,
		},
	})
	if w == nil {
		// 缺 WebView2 运行时：Edge --app 独立窗口回退，绑定生命周期。
		if !edgeAppFallback(b.bootstrapURL()) {
			msgBox("本机缺少 WebView2 运行时，已用默认浏览器打开。\n"+
				"安装微软 WebView2 运行时后即可使用独立桌面窗口。\n"+
				"关闭浏览器页面后，软件服务会随本提示确认后停止。", 0x40)
		}
		if restartForUpdate.Load() {
			relaunchForUpdate(b)
		}
		return
	}
	defer w.Destroy()
	// 全自动更新一键重启：后端写 update-restart-request.json 后，
	// 壳监视到即关窗、停后端、重新启动 exe（启动时 applyPendingUpdate
	// 自动完成替换，保留 data/knowledge，失败回滚）。
	go func() {
		for {
			time.Sleep(400 * time.Millisecond)
			if consumeRestartRequest() {
				// 关键：go-webview2 的 Terminate() 是 PostQuitMessage，
				// 只投递到调用线程；在监视线程直接调用主窗口收不到，
				// 表现为点「立即重启更新」没反应。必须 Dispatch 到
				// 主线程执行，WM_QUIT 才会结束 w.Run()。
				w.Dispatch(func() { w.Terminate() })
				return
			}
		}
	}()
	w.SetSize(1024, 640, webview2.HintMin)
	w.Navigate("data:text/html;charset=utf-8," + url.PathEscape(loadingHTML))
	// 后端已就绪且秘密换会话验证通过，首跳一次性引导地址换 cookie。
	go func() {
		time.Sleep(350 * time.Millisecond)
		w.Dispatch(func() { w.Navigate(b.bootstrapURL()) })
	}()
	w.Run() // 关闭窗口后返回，defer 停止后端
	if restartForUpdate.Load() {
		relaunchForUpdate(b)
	}
}
