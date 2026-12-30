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
	// v1.6.6：健康探针先就绪；单次最多等 60 秒，超时清残留重试一次，
	// 不再 3 次×120 秒叠加停在启动页数分钟
	backendReadyTimeout = 60 * time.Second
)

// onBackendProgress 启动进度回调（窗口加载页显示），可为 nil。
var onBackendProgress func(string)

// v1.6.7：一键修复竞态标志。修复时 startBackend 协程必须立即
// 停止重试/拉起后端，否则它与修复拉起的新实例抢锁抢端口，
// 点两次修复都像没反应。
var repairing atomic.Bool
var intentionalBackendStop atomic.Bool

func backendProgress(msg string) {
	logLine("启动进度：%s", msg)
	if onBackendProgress != nil {
		onBackendProgress(msg)
	}
}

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

func hotRequestPath() string {
	return filepath.Join(exeRoot, "update-hot-request.json")
}

// consumeHotRequest 检测并消费后端写的 TierA 热升级请求。
func consumeHotRequest() bool {
	if _, err := os.Stat(hotRequestPath()); err != nil {
		return false
	}
	_ = os.Remove(hotRequestPath())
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

type healthStatus struct {
	Name    string `json:"name"`
	Version string `json:"version"`
	Ready   bool   `json:"ready"`
	Stage   string `json:"stage"`
	Detail  string `json:"detail"`
	Error   string `json:"error"`
}

func probeHealth(port int) (healthStatus, bool) {
	client := &http.Client{Timeout: 900 * time.Millisecond}
	resp, err := client.Get(baseURL(port) + "/api/health")
	if err != nil {
		return healthStatus{}, false
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 65536))
	var h healthStatus
	if json.Unmarshal(body, &h) != nil || h.Name != appName {
		return healthStatus{}, false
	}
	return h, true
}

// effectiveVersion 热升级后后端文件版本可高于壳版本：
// 有效版本取两者较大者，壳不得拒绝自己热升级出的新版后端
// （v1.7.1 后端 + v1.7.0 壳曾被误拒，60 秒启动失败）。
func effectiveVersion() string {
	if tv := treeVersion(exeRoot); semverGreater(tv, appVersion) {
		return tv
	}
	return appVersion
}

func backendAcceptable(version string) bool {
	return version != "" && !semverGreater(appVersion, version)
}

func lastLogLine() string {
	lines := strings.Split(strings.TrimSpace(logTail(3)), "\n")
	if len(lines) == 0 {
		return ""
	}
	return lines[len(lines)-1]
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
<p id="status">正在启动本地服务，请稍候…（最多等待 60 秒）</p>
<pre id="log" style="max-width:760px;white-space:pre-wrap;color:#6b7280;font-size:12px;line-height:1.6"></pre>
<button id="repair" style="display:none;margin-top:18px;padding:10px 22px;border:0;border-radius:8px;background:#0f766e;color:white;font-size:15px" onclick="window.mlaRepair&&window.mlaRepair()">一键修复并重试</button>
</body></html>`

func htmlEscape(s string) string {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;")
	return r.Replace(s)
}

func errorHTML(msg string) string {
	msg += "<br><br>日志尾部（截图发支持即可）：<br><span style=\"font-size:12px;color:#9ca3af\">" +
		strings.ReplaceAll(htmlEscape(logTail(12)), "\n", "<br>") + "</span>"
	return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>智能办公室 Agent v` + appVersion + `</title><style>
body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;
justify-content:center;background:#0b101c;color:#e5e7eb;padding:40px;
font-family:"Segoe UI","Microsoft YaHei",sans-serif;text-align:center}
h1{font-size:24px} p{color:#fca5a5;line-height:1.8;max-width:640px}
</style></head><body><h1>启动失败</h1><p>` + msg + `</p>
<button style="padding:10px 22px;border:0;border-radius:8px;background:#0f766e;color:white;font-size:15px" onclick="window.mlaRepair&&window.mlaRepair()">一键修复并重试</button>
<p style="color:#9ca3af">一键修复会结束同路径残留进程、清理锁并重开，不动 data 与 knowledge。</p>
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
	cmd     *exec.Cmd
	exited  chan error
	port    int
	version string
	secret  string
	code    string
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

	killResidualBackends() // v1.6.6：每次启动先清同路径残留，释放锁/端口
	if version, isApp := probeVersion(defaultPort); isApp {
		if version != effectiveVersion() {
			logLine("检测到服务 v%s 在 %d 运行，准备重启为 v%s（注入新秘密）",
				version, defaultPort, effectiveVersion())
		} else {
			logLine("检测到同版本服务在 %d 运行（秘密未知），重启以注入新秘密",
				defaultPort)
		}
		if !stopRecorded() {
			// v1.6.5：8765 残留占用清理——同路径残留 pythonw
			// 精确核对后结束，释放端口与数据库锁；仍占用才换端口
			killResidualBackends()
			for i := 0; i < 20 && !portFree(defaultPort); i++ {
				time.Sleep(250 * time.Millisecond)
			}
			if !portFree(defaultPort) {
				logLine("旧服务进程身份不可确认，不误杀，改用其他端口启动")
			}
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
	attempts := 0
	exitedCount := 0
	for _, port := range candidates {
		if repairing.Load() {
			return nil, fmt.Errorf("一键修复中，停止本次启动")
		}
		// 后端起不来时不再逐端口重试数分钟无窗口：最多尝试 3 次，
		// 后端连续退出 2 次判定为程序/数据问题，立即弹窗给日志。
		if attempts >= 2 || exitedCount >= 2 {
			break
		}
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
		attempts++
		if err := cmd.Start(); err != nil {
			lastErr = err
			exitedCount++
			if logFile != nil {
				logFile.Close()
			}
			continue
		}
		if logFile != nil {
			logFile.Close() // 子进程已继承句柄，父进程关闭防泄漏
		}
		assignToJob(cmd.Process)
		exited := make(chan error, 1)
		go func() { exited <- cmd.Wait() }()
		b := &backend{cmd: cmd, exited: exited, port: port,
			secret: secret, code: code}
		// 等待就绪并校验版本一致（防端口竞态下连到别人的服务）
		deadline := time.Now().Add(backendReadyTimeout)
		startedAt := time.Now()
		lastProgress := time.Time{}
		ready := false
		backendVersion := ""
		for time.Now().Before(deadline) {
			if repairing.Load() {
				killTree(cmd.Process.Pid)
				return nil, fmt.Errorf("一键修复中，停止本次启动")
			}
			if h, isApp := probeHealth(port); isApp {
				if !backendAcceptable(h.Version) {
					logLine("端口 %d 上服务版本 v%s 低于壳 v%s，拒绝旧后端", port, h.Version, appVersion)
					lastErr = fmt.Errorf("后端版本 v%s 低于桌面程序 v%s，请完整解压新版覆盖（保留 data 与 knowledge）", h.Version, appVersion)
					break
				}
				backendVersion = h.Version
				if semverGreater(h.Version, appVersion) {
					logLine("接受热升级新版后端 v%s（壳 v%s，窗口标题同步为后端版本）", h.Version, appVersion)
				}
				if h.Ready {
					ready = true
					break
				}
				if h.Stage == "error" {
					lastErr = fmt.Errorf("数据初始化失败：%s", h.Error)
					break
				}
				if time.Since(lastProgress) >= 2*time.Second {
					lastProgress = time.Now()
					backendProgress(fmt.Sprintf("正在启动… 已等待 %d 秒（最多 60 秒）\n阶段：%s %s\n%s", int(time.Since(startedAt).Seconds()), h.Stage, h.Detail, lastLogLine()))
				}
			} else if version, isApp := probeVersion(port); isApp && backendAcceptable(version) {
				backendVersion = version
				ready = true
				break // 兼容无 health 的旧后端
			}
			if time.Since(lastProgress) >= 2*time.Second {
				lastProgress = time.Now()
				backendProgress(fmt.Sprintf(
					"正在启动本地服务… 已等待 %d 秒（最多 60 秒）\n%s",
					int(time.Since(startedAt).Seconds()), lastLogLine()))
			}
			select {
			case err := <-exited:
				exitedCount++
				lastErr = fmt.Errorf("服务退出：%v（详见日志尾部）", err)
				deadline = time.Time{} // 跳出等待，换端口重试
			default:
				time.Sleep(300 * time.Millisecond)
			}
		}
		if !ready {
			killTree(cmd.Process.Pid)
			time.Sleep(600 * time.Millisecond)
			killResidualBackends()
			if lastErr == nil {
				lastErr = fmt.Errorf("服务 60 秒内未就绪（端口 %d），已清残留重试", port)
			}
			continue
		}
		if !exchangeSession(port, secret) {
			b.stop()
			return nil, fmt.Errorf("启动器秘密换会话失败，后端认证异常")
		}
		_, created, _ := processIdentity(cmd.Process.Pid)
		if backendVersion == "" {
			backendVersion = effectiveVersion()
		}
		b.version = backendVersion
		writePidRecord(pidRecord{Pid: cmd.Process.Pid, Exe: pythonw,
			Created: created, Port: port, Version: backendVersion})
		logLine("后端已就绪 port=%d pid=%d version=v%s 壳=v%s（秘密换会话成功）",
			port, cmd.Process.Pid, backendVersion, appVersion)
		return b, nil
	}
	if lastErr == nil {
		lastErr = fmt.Errorf("8765-8774 端口均被占用")
	}
	return nil, lastErr
}

// monitorBackend 后端崩溃自动恢复：非主动停止时自动重启并刷新界面。
func monitorBackend(w webview2.WebView, backendPtr *atomic.Pointer[backend],
	b *backend, internal, pythonw, runPy string) {
	err := <-b.exited
	if intentionalBackendStop.Load() || repairing.Load() ||
		restartForUpdate.Load() || backendPtr.Load() != b {
		return
	}
	logLine("后端意外退出：%v，自动恢复重启", err)
	w.Dispatch(func() {
		w.Navigate("data:text/html;charset=utf-8," + url.PathEscape(loadingHTML))
	})
	killResidualBackends()
	nb, rerr := startBackend(internal, pythonw, runPy)
	if rerr != nil {
		logLine("后端自动恢复失败：%v", rerr)
		w.Dispatch(func() {
			w.Navigate("data:text/html;charset=utf-8," +
				url.PathEscape(errorHTML("后端崩溃后自动恢复失败："+rerr.Error()+
					"<br>资料与知识库保留，请点一键修复并重试。")))
		})
		return
	}
	backendPtr.Store(nb)
	w.Dispatch(func() {
		w.SetTitle(appName + " v" + nb.version)
		w.Navigate(nb.bootstrapURL())
	})
	go monitorBackend(w, backendPtr, nb, internal, pythonw, runPy)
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
		if arg == "--repair" || arg == "-repair" {
			runRepairMode()
			return
		}
	}
	// v1.6.0：先拿单实例锁（等待旧实例退出）再自愈/更新，
	// 旧窗口还开着时绝不替换程序文件。
	if !singleInstance() {
		return
	}
	logLine("启动 v%s 文件夹=%s 数据目录=%s 便携=%v", appVersion,
		exeRoot, appDataDir(), portableMode())
	cleanupStaleState()
	prepareForUpdate = stopBackendForUpdate
	if recoverInterruptedUpdate() {
		return // 已恢复完整程序并拉起，当前进程退出
	}
	if applyPendingUpdate() {
		return // 已更新并启动新版，旧进程退出
	}
	initJob()

	exe, err := os.Executable()
	if err != nil {
		startupFailure("无法定位软件目录")
		return
	}
	root := filepath.Dir(exe)
	internal := filepath.Join(root, "_internal")
	pythonw := filepath.Join(internal, "runtime", "pythonw.exe")
	runPy := filepath.Join(internal, "run.py")
	for _, p := range []string{pythonw, runPy} {
		if _, err := os.Stat(p); err != nil {
			startupFailure("软件文件不完整，缺少 " + p +
				"。请完整解压新版覆盖当前文件夹（保留 data 与 knowledge），不要在压缩包里直接双击")
			return
		}
	}
	_ = os.MkdirAll(filepath.Join(appDataDir(), "logs"), 0o755)
	logPath := filepath.Join(appDataDir(), "logs", "launcher.log")

	_ = logPath
	// v1.6.5：窗口先打开显示启动进度，后端后台启动（最多等 120 秒），
	// 不再双击后长时间无窗口、30 秒超时误报失败。
	w := webview2.NewWithOptions(webview2.WebViewOptions{
		Debug:    false,
		DataPath: filepath.Join(appDataDir(), "webview2"),
		WindowOptions: webview2.WindowOptions{
			Title:  title,
			Width:  1440,
			Height: 900,
			IconId: 1,
			Center: true,
		},
	})
	if w == nil {
		b, err := startBackend(internal, pythonw, runPy)
		if err != nil {
			startupFailure(err.Error())
			return
		}
		defer b.stop()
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
	var backendPtr atomic.Pointer[backend]
	startShown := time.Now()
	onBackendProgress = func(msg string) {
		showRepair := time.Since(startShown) > 20*time.Second
		w.Dispatch(func() {
			w.Eval("var e=document.getElementById('status');if(e)e.textContent=" + strconv.Quote(msg) +
				";var r=document.getElementById('repair');if(r)r.style.display=" + strconv.Quote(map[bool]string{true: "block", false: "none"}[showRepair]))
		})
	}
	_ = w.Bind("mlaRepair", func() {
		if !repairing.CompareAndSwap(false, true) {
			return // 防重复点击并发修复
		}
		logLine("用户点击一键修复：停止启动重试、结束残留后端清锁后重开")
		if b := backendPtr.Load(); b != nil {
			b.stop()
		}
		killResidualBackends()
		repairAndRelaunch()
	})
	go func() {
		for {
			time.Sleep(400 * time.Millisecond)
			if consumeRestartRequest() {
				w.Dispatch(func() { w.Terminate() })
				return
			}
			if consumeHotRequest() {
				// TierA 热升级：窗口不关。停后端→换 Python/static
				// 文件→重启后端→界面自动刷新；失败回滚并重启旧后端。
				logLine("收到热升级请求，窗口不关只重启后端")
				intentionalBackendStop.Store(true)
				if b := backendPtr.Load(); b != nil {
					b.stop()
					b.cmd = nil
				}
				applied, hotErr := applyHotUpdate()
				if hotErr != nil {
					logLine("热升级未完成（已回滚）：%v", hotErr)
				} else if applied {
					logLine("热升级文件替换完成，重启后端")
				}
				killResidualBackends()
				b, err := startBackend(internal, pythonw, runPy)
				if err != nil {
					logLine("热升级后后端重启失败：%v", err)
					w.Dispatch(func() {
						w.Navigate("data:text/html;charset=utf-8," +
							url.PathEscape(errorHTML(
								"热升级后后端重启失败："+err.Error()+
									"<br>资料与知识库保留。关闭窗口后重新双击可恢复；仍不行运行 _internal 里的一键修复。")))
					})
					continue
				}
				intentionalBackendStop.Store(false)
				backendPtr.Store(b)
				w.Dispatch(func() {
					w.SetTitle(appName + " v" + b.version)
					w.Navigate(b.bootstrapURL())
				})
				go monitorBackend(w, &backendPtr, b, internal, pythonw, runPy)
			}
		}
	}()
	w.SetSize(1024, 640, webview2.HintMin)
	w.Navigate("data:text/html;charset=utf-8," + url.PathEscape(loadingHTML))
	go func() {
		b, err := startBackend(internal, pythonw, runPy)
		if err != nil {
			logLine("启动失败:%s", err.Error())
			w.Dispatch(func() {
				w.Navigate("data:text/html;charset=utf-8," +
					url.PathEscape(errorHTML(
						"启动失败："+err.Error()+
							"<br>日志："+logFilePath()+
							"<br>关闭窗口后重新双击可重试；仍不行运行 _internal 里的一键修复。")))
			})
			return
		}
		backendPtr.Store(b)
		time.Sleep(350 * time.Millisecond)
		w.Dispatch(func() {
			w.SetTitle(appName + " v" + b.version)
			w.Navigate(b.bootstrapURL())
		})
		go monitorBackend(w, &backendPtr, b, internal, pythonw, runPy)
	}()
	w.Run()
	intentionalBackendStop.Store(true)
	if b := backendPtr.Load(); b != nil {
		if restartForUpdate.Load() {
			relaunchForUpdate(b)
		} else {
			b.stop()
		}
	}

}
