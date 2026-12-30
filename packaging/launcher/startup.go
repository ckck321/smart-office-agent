package main

// 启动自愈与一键修复（v1.6.3，重启电脑后打不开紧急修复）。
//
// 排查结论（无实机弹窗/日志时按代码路径逐项堵）:
//  1. 单实例 mutex 旧实现每轮 CreateMutex 都不关句柄:新进程自己
//     持有的句柄会让 mutex 在旧实例退出后继续存在,等待永远超时,
//     误报「已在运行」且不打开窗口。修复:失败句柄立即关闭再重试,
//     成功句柄全程持有。
//  2. 重启/断电后残留 launcher.pid、.update/apply.lock、
//     update-restart-request.json、update-journal.json:启动时按
//     进程身份校验清理失效残留,绝不误杀 PID 复用的无关进程。
//  3. 后端起不来时旧实现逐端口重试 10 次×30 秒,双击后数分钟
//     无窗口无提示。修复:限制尝试次数,失败弹窗白话说明+日志
//     路径+日志尾部,并提供「一键修复并重试」。
//  4. WebView2/Edge 配置目录损坏或被锁:--repair 时改名隔离
//     (不删 data/knowledge),下次启动自动重建。
//  5. 更新半替换/runtime 损坏:见 update.go 完整性校验(MZ/PK
//     头)+ 从备份/暂存/pending 更新包恢复。

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

var mutexHandle uintptr // 成功获取的单实例 mutex,进程生命周期持有

var (
	enumWindowsW   = user32.NewProc("EnumWindows")
	getWindowTextW = user32.NewProc("GetWindowTextW")
	getWindowPidW  = user32.NewProc("GetWindowThreadProcessId")
	isWindowVisW   = user32.NewProc("IsWindowVisible")
	bringTopW      = user32.NewProc("BringWindowToTop")
	snapshotW      = kernel32.NewProc("CreateToolhelp32Snapshot")
	procFirstW     = kernel32.NewProc("Process32FirstW")
	procNextW      = kernel32.NewProc("Process32NextW")
)

// wakeAppWindow 枚举顶层窗口,找到本软件窗口(标题含软件名且进程
// 身份可确认,或标题精确匹配)就恢复显示并置前。窗口被最小化/
// 隐藏/移到屏外时双击图标应能唤醒,而不是无反应。
func wakeAppWindow() bool {
	found := uintptr(0)
	cb := syscall.NewCallback(func(hwnd, _ uintptr) uintptr {
		buf := make([]uint16, 512)
		n, _, _ := getWindowTextW.Call(hwnd, uintptr(unsafe.Pointer(&buf[0])), uintptr(len(buf)))
		if n == 0 {
			return 1
		}
		text := syscall.UTF16ToString(buf[:n])
		if !strings.Contains(text, appName) {
			return 1
		}
		var pid uint32
		getWindowPidW.Call(hwnd, uintptr(unsafe.Pointer(&pid)))
		if int(pid) != os.Getpid() && !processIsApp(int(pid)) && text != title && text != appName {
			return 1
		}
		found = hwnd
		return 0
	})
	enumWindowsW.Call(cb, 0)
	if found == 0 {
		if hwnd := findAppWindow(); hwnd != 0 {
			found = hwnd
		}
	}
	if found == 0 {
		return false
	}
	showWindow.Call(found, 5) // SW_SHOW(隐藏窗口先显示)
	showWindow.Call(found, 9) // SW_RESTORE(最小化恢复)
	bringTopW.Call(found)
	setForeground.Call(found)
	logLine("已唤醒已有窗口 hwnd=%d", found)
	return true
}

type processEntry32 struct {
	Size            uint32
	Usage           uint32
	ProcessID       uint32
	DefaultHeapID   uintptr
	ModuleID        uint32
	Threads         uint32
	ParentProcessID uint32
	PriClassBase    int32
	Flags           uint32
	ExeFile         [260]uint16
}

// findShellProcesses 枚举本软件壳进程(身份按 exe 全路径核对),
// 用于「后台进程在跑但窗口不见了」时自愈,绝不误杀无关进程。
func findShellProcesses() []int {
	h, _, _ := snapshotW.Call(0x2, 0) // TH32CS_SNAPPROCESS
	if h == 0 || h == ^uintptr(0) {
		return nil
	}
	defer closeHandle.Call(h)
	var out []int
	entry := processEntry32{}
	entry.Size = uint32(unsafe.Sizeof(entry))
	r, _, _ := procFirstW.Call(h, uintptr(unsafe.Pointer(&entry)))
	for r != 0 {
		pid := int(entry.ProcessID)
		if pid != os.Getpid() && processIsApp(pid) {
			if exe, _, ok := processIdentity(pid); ok &&
				strings.EqualFold(filepath.Base(exe), exeName) {
				out = append(out, pid)
			}
		}
		entry.Size = uint32(unsafe.Sizeof(entry))
		r, _, _ = procNextW.Call(h, uintptr(unsafe.Pointer(&entry)))
	}
	return out
}

// findResidualBackends 枚举同路径残留后端 pythonw（exe 全路径须与
// 本软件 _internal/runtime/pythonw.exe 精确一致，防误杀其他软件的
// pythonw）。残留后端吸收写库会锁住数据库，导致新版迁移
// database is locked 中止启动（v1.6.3 实机日志）。
func findResidualBackends() []int {
	h, _, _ := snapshotW.Call(0x2, 0)
	if h == 0 || h == ^uintptr(0) {
		return nil
	}
	defer closeHandle.Call(h)
	want := filepath.Join(exeRoot, "_internal", "runtime", "pythonw.exe")
	var out []int
	entry := processEntry32{}
	entry.Size = uint32(unsafe.Sizeof(entry))
	r, _, _ := procFirstW.Call(h, uintptr(unsafe.Pointer(&entry)))
	for r != 0 {
		pid := int(entry.ProcessID)
		if pid != os.Getpid() {
			if exe, _, ok := processIdentity(pid); ok &&
				strings.EqualFold(filepath.Clean(exe), filepath.Clean(want)) {
				out = append(out, pid)
			}
		}
		entry.Size = uint32(unsafe.Sizeof(entry))
		r, _, _ = procNextW.Call(h, uintptr(unsafe.Pointer(&entry)))
	}
	return out
}

// killResidualBackends 启动前结束同路径残留 pythonw 并等其退出，
// 释放数据库锁。仅在已拿到单实例锁（无正常窗口）后调用。
func killResidualBackends() []string {
	procs := findResidualBackends()
	if len(procs) == 0 {
		return nil
	}
	logLine("发现同路径残留后端 pythonw %v，结束以释放数据库锁", procs)
	for _, pid := range procs {
		killTree(pid)
	}
	deadline := time.Now().Add(10 * time.Second)
	for time.Now().Before(deadline) && len(findResidualBackends()) > 0 {
		time.Sleep(400 * time.Millisecond)
	}
	if left := findResidualBackends(); len(left) > 0 {
		logLine("锁持有者仍未退出 pid=%v（同路径 pythonw），请任务管理器结束", left)
	} else {
		logLine("锁持有者已退出，数据库锁已释放")
	}
	return []string{"残留的旧后端进程（释放数据库锁）"}
}

// acquireMutexOnce 尝试获取单实例 mutex;已被占用时关闭本次句柄
// 再返回 false(关键:不关句柄会让 mutex 永不消失)。
func acquireMutexOnce() bool {
	name, _ := syscall.UTF16PtrFromString("MultiLineAgentDesktopShell")
	h, _, _ := createMutexW.Call(0, 1, uintptr(unsafe.Pointer(name)))
	errCode, _, _ := getLastError.Call()
	if h == 0 {
		return false
	}
	if errCode == 183 { // ERROR_ALREADY_EXISTS
		closeHandle.Call(h)
		return false
	}
	mutexHandle = h
	return true
}

func releaseMutex() {
	if mutexHandle != 0 {
		closeHandle.Call(mutexHandle)
		mutexHandle = 0
	}
}

// singleInstance:已有实例先唤醒窗口(立即,不干等);窗口不见但
// 后台壳进程还在(隐藏/卡住)时,经用户确认结束它并接管启动;
// 更新重启场景旧实例正在退出则短暂等待其释放。
func singleInstance() bool {
	if acquireMutexOnce() {
		return true
	}
	if wakeAppWindow() {
		return false
	}
	// 旧实例可能正在退出(更新重启/关窗):等最多 8 秒
	deadline := time.Now().Add(8 * time.Second)
	for time.Now().Before(deadline) {
		time.Sleep(400 * time.Millisecond)
		if acquireMutexOnce() {
			return true
		}
		if wakeAppWindow() {
			return false
		}
	}
	procs := findShellProcesses()
	_, backendAlive := probeVersion(defaultPort)
	logLine("单实例冲突且无窗口:shell进程=%v 后端存活=%v", procs, backendAlive)
	if len(procs) > 0 {
		if msgBoxYesNo("检测到智能办公室 Agent 在后台运行,但窗口不见了。\n\n" +
			"点「是」结束后台进程并重新打开(数据与知识库保留,吸收会续上);\n" +
			"点「否」取消。\n日志:" + logFilePath()) {
			for _, pid := range procs {
				killTree(pid)
			}
			deadline = time.Now().Add(10 * time.Second)
			for time.Now().Before(deadline) {
				time.Sleep(400 * time.Millisecond)
				if acquireMutexOnce() {
					cleanupStaleState()
					return true
				}
			}
		}
		return false
	}
	msgBox("智能办公室 Agent 似乎已在运行,但找不到窗口。\n\n"+
		"请先在任务管理器确认没有「智能办公室Agent.exe」残留进程,"+
		"有则结束它后重新双击打开。\n"+
		"仍打不开请截图本弹窗和软件文件夹发给支持。\n日志:"+logFilePath(), 0x30)
	return false
}

func logFilePath() string {
	return filepath.Join(appDataDir(), "logs", "launcher.log")
}

// processIsApp 判断 pid 是否为本软件进程(壳 exe 或 runtime
// pythonw),用于残留锁/pid 的身份校验,防 PID 复用误判。
func processIsApp(pid int) bool {
	if pid <= 0 || pid == os.Getpid() {
		return pid == os.Getpid()
	}
	exe, _, ok := processIdentity(pid)
	if !ok {
		return false
	}
	base := strings.ToLower(filepath.Base(exe))
	if base == strings.ToLower(exeName) {
		return true
	}
	return base == "pythonw.exe" &&
		strings.Contains(strings.ToLower(filepath.Clean(exe)),
			filepath.Join("_internal", "runtime"))
}

// lockOwnerPid 解析锁文件首字段 pid(apply.lock 格式 "pid 时间")。
func lockOwnerPid(path string) int {
	data, err := os.ReadFile(path)
	if err != nil {
		return 0
	}
	fields := strings.Fields(string(data))
	if len(fields) == 0 {
		return 0
	}
	pid, _ := strconv.Atoi(fields[0])
	return pid
}

// cleanupStaleState 清理重启/断电/崩溃残留(须在拿到单实例锁后
// 调用,避免误删正在运行实例的状态)。返回已清理项说明。
// cleanupStaleWalShm v1.6.7：无残留进程时清理 stale -shm
// （共享内存索引，删后 SQLite 按 -wal 重建）；-wal 含未落盘
// 数据绝不删除，只记录大小供诊断。
func cleanupStaleWalShm() []string {
	if len(findResidualBackends()) > 0 {
		return nil
	}
	patterns := []string{
		filepath.Join(exeRoot, "data", "global.db"),
		filepath.Join(exeRoot, "knowledge", "knowledge.db"),
	}
	if lines, err := filepath.Glob(filepath.Join(exeRoot, "data", "lines", "*", "line.db")); err == nil {
		patterns = append(patterns, lines...)
	}
	var done []string
	for _, db := range patterns {
		if wal, err := os.Stat(db + "-wal"); err == nil && wal.Size() > 0 {
			logLine("WAL 残留 %s 大小=%d（保留，下次打开自动恢复）", db+"-wal", wal.Size())
		}
		if err := os.Remove(db + "-shm"); err == nil {
			done = append(done, "残留的数据库共享内存索引")
			logLine("已清理 stale -shm %s", db+"-shm")
		}
	}
	return done
}

func cleanupStaleState() []string {
	var done []string
	done = append(done, killResidualBackends()...)
	done = append(done, cleanupStaleWalShm()...)
	// 失效 pid 文件:进程不存在或身份不符(PID 已复用)即清
	if rec, ok := readPidRecord(); ok && !identityMatches(rec) {
		if err := os.Remove(pidFile()); err == nil {
			done = append(done, "失效的进程记录")
			logLine("已清理失效 pid 文件 pid=%d(进程不存在或身份不符)", rec.Pid)
		}
	}
	// 更新锁:持锁进程已不在/不是本软件/超过 30 分钟即清
	// (重启电脑后锁文件必然残留,不能让它堵住更新与自愈)
	lock := filepath.Join(exeRoot, ".update", "apply.lock")
	if info, err := os.Stat(lock); err == nil {
		owner := lockOwnerPid(lock)
		if !processIsApp(owner) || time.Since(info.ModTime()) > 30*time.Minute {
			if err := os.Remove(lock); err == nil {
				done = append(done, "残留的更新锁")
				logLine("已清理残留更新锁 owner=%d age=%s", owner,
					time.Since(info.ModTime()).Round(time.Second))
			}
		}
	}
	// 上次运行的重启请求只认本次运行,启动前清掉
	if err := os.Remove(restartRequestPath()); err == nil {
		done = append(done, "残留的重启请求")
	}
	// 程序完整时 journal 已无意义,清掉避免误判半替换
	if validateProgramTree(exeRoot, "") == nil {
		if err := os.Remove(journalPath()); err == nil {
			done = append(done, "已完成的更新记录")
		}
	}
	if len(done) > 0 {
		logLine("启动自愈清理:%s", strings.Join(done, "、"))
	}
	return done
}

func logTail(n int) string {
	data, err := os.ReadFile(logFilePath())
	if err != nil {
		return "(暂无日志)"
	}
	lines := strings.Split(strings.TrimRight(string(data), "\n"), "\n")
	if len(lines) > n {
		lines = lines[len(lines)-n:]
	}
	return strings.Join(lines, "\n")
}

// startupFailure 白话失败弹窗:原因+日志路径+日志尾部,并提供
// 「一键修复并重试」(是=修复后重开,否=关闭)。
func startupFailure(reason string) {
	logLine("启动失败:%s", reason)
	text := "启动失败:" + reason + "\n\n" +
		"软件文件夹:" + exeRoot + "\n" +
		"日志文件:" + logFilePath() + "\n\n" +
		"最近日志:\n" + logTail(6) + "\n\n" +
		"点「是」一键修复并重试(结束残留 pythonw 释放数据库锁/清理残留锁/恢复程序/重建窗口缓存," +
		"不动 data 与 knowledge);点「否」关闭。\n" +
		"仍打不开请截图本弹窗和软件文件夹发给支持。"
	if msgBoxYesNo(text) {
		repairAndRelaunch()
	}
}

func msgBoxYesNo(text string) bool {
	t, _ := syscall.UTF16PtrFromString(title)
	b, _ := syscall.UTF16PtrFromString(text)
	// MB_YESNO|MB_ICONWARNING|MB_DEFBUTTON1
	r, _, _ := messageBoxW.Call(0, uintptr(unsafe.Pointer(b)),
		uintptr(unsafe.Pointer(t)), 0x04|0x30)
	return r == 6 // IDYES
}

// repairAndRelaunch 一键修复:清理残留、恢复半替换程序、隔离
// 损坏的窗口缓存,然后重新拉起软件。data/knowledge 永不触碰。
func repairAndRelaunch() {
	actions := cleanupStaleState()
	prepareForUpdate = stopBackendForUpdate
	if recoverInterruptedUpdate() {
		return // 已恢复并拉起完整程序
	}
	if err := validateProgramTree(exeRoot, ""); err != nil {
		msgBox("一键修复未能恢复完整程序:"+err.Error()+"\n\n"+
			"请完整解压新版压缩包,覆盖到当前软件文件夹"+
			"(保留 data 与 knowledge,不要删除),再双击打开。\n"+
			"日志:"+logFilePath()+"\n"+
			"仍不行请截图本弹窗和软件文件夹发给支持。", 0x10)
		return
	}
	// 窗口缓存损坏/被锁会导致窗口打不开:改名隔离,启动时重建
	stamp := time.Now().Format("20060102-150405")
	for _, name := range []string{"webview2", "edge-app"} {
		p := filepath.Join(appDataDir(), name)
		if _, err := os.Stat(p); err == nil {
			if err := os.Rename(p, p+".broken-"+stamp); err == nil {
				actions = append(actions, "隔离损坏的窗口缓存 "+name)
			}
		}
	}
	if len(actions) == 0 {
		actions = append(actions, "未发现残留问题,已重置启动状态")
	}
	logLine("一键修复完成:%s,重新拉起", strings.Join(actions, "、"))
	releaseMutex()
	cmd := exec.Command(filepath.Join(exeRoot, exeName))
	cmd.Dir = exeRoot
	if err := cmd.Start(); err != nil {
		msgBox(fmt.Sprintf("修复完成但重开失败:%v\n请双击软件图标打开。\n日志:%s",
			err, logFilePath()), 0x30)
		return
	}
	// v1.6.6：旧进程必须退出，否则新进程单实例检查只会唤醒旧的
	// 启动/错误窗口，一键修复看起来毫无反应。
	os.Exit(0)
}

// runRepairMode --repair 入口(_internal/一键修复.vbs 调用):
// 软件开着时先提示关闭,避免修复与运行实例冲突。
func runRepairMode() {
	deadline := time.Now().Add(5 * time.Second)
	for !acquireMutexOnce() {
		if time.Now().After(deadline) {
			msgBox("软件正在运行,请先关闭软件窗口,再运行一键修复。", 0x30)
			return
		}
		time.Sleep(400 * time.Millisecond)
	}
	repairAndRelaunch()
}
