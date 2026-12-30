package main

// 软件内更新的重启替换（v1.6.0 紧急重构）。
//
// 旧实现的问题：更新在单实例检查之前执行，旧窗口/旧后端还在时
// 强行搬 _internal，文件被占用导致失败回滚，并删除 pending，
// 于是关窗重开永远还是旧版；更严重时回滚不完整会缺
// _internal/runtime/pythonw.exe 直接启动失败。
//
// 新实现：
//  1. 单实例锁内执行（main.go 先拿锁并等待旧实例退出）；
//  2. 先解压到同盘暂存并做完整性校验（exe/run.py/version.py 版本
//     与清单一致/runtime/pythonw.exe/python312.dll 等齐全）；
//  3. 停掉身份可确认的旧后端，停不掉就延期，绝不硬搬被占用文件；
//  4. 同盘 rename 原子替换（不复制删除），全程写 journal；
//  5. 任一步失败整批回滚并校验旧版完整，pending 保留下次重试；
//  6. 启动自愈：发现上次更新中断导致程序不完整，自动从备份/
//     暂存恢复完整程序，data/knowledge 永不触碰。

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

const exeName = "智能办公室Agent.exe"

type updateManifest struct {
	Version   string `json:"version"`
	Zip       string `json:"zip"`
	Sha256    string `json:"sha256"`
	Repo      string `json:"repo"`
	StagedAt  string `json:"staged_at,omitempty"`
	Attempts  int    `json:"attempts,omitempty"`
	LastError string `json:"last_error,omitempty"`
}

type updateJournal struct {
	Version string `json:"version"`
	Phase   string `json:"phase"`
	Backup  string `json:"backup"`
	Stage   string `json:"stage"`
	At      string `json:"at"`
}

var (
	prepareForUpdate func() error
	launchUpdatedExe = func() error {
		cmd := exec.Command(filepath.Join(exeRoot, exeName))
		cmd.Env = append(os.Environ(), "MLA_UPDATE_APPLIED=1")
		cmd.Dir = exeRoot
		return cmd.Start()
	}
	renameRetryDelay = 300 * time.Millisecond
	renameRetries    = 12
)

func journalPath() string { return filepath.Join(exeRoot, "update-journal.json") }

func writeJSONAtomic(path string, v any) error {
	data, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

func writeUpdateResult(state string, ok, retryable bool, version, message, detail string, attempts int) {
	_ = writeJSONAtomic(filepath.Join(exeRoot, "update-result.json"), map[string]any{
		"ok": ok, "state": state, "retryable": retryable,
		"version": version, "message": message, "detail": detail,
		"attempts": attempts,
		"at":       time.Now().Format("2006-01-02T15:04:05"),
	})
}

func plainUpdateError(err error) string {
	s := strings.ToLower(err.Error())
	switch {
	case strings.Contains(s, "being used") || strings.Contains(s, "sharing violation") ||
		strings.Contains(s, "access is denied") || strings.Contains(s, "permission"):
		return "文件被占用或移动硬盘无写入权限：请先关闭旧版窗口，确认移动硬盘可写、杀毒软件未拦截，再重新打开软件自动重试"
	case strings.Contains(s, "no space"):
		return "磁盘空间不足：请清理移动硬盘空间后重新打开软件自动重试"
	default:
		return "更新未完成，已自动回滚到旧版且资料保留；重新打开软件会自动重试"
	}
}

func parseSemver(s string) ([3]int, bool) {
	s = strings.TrimSpace(strings.TrimPrefix(s, "v"))
	parts := strings.Split(s, ".")
	if len(parts) != 3 {
		return [3]int{}, false
	}
	var out [3]int
	for i, p := range parts {
		n, err := strconv.Atoi(p)
		if err != nil {
			return [3]int{}, false
		}
		out[i] = n
	}
	return out, true
}

func semverGreater(a, b string) bool {
	av, aok := parseSemver(a)
	bv, bok := parseSemver(b)
	if !aok || !bok {
		return false
	}
	for i := 0; i < 3; i++ {
		if av[i] != bv[i] {
			return av[i] > bv[i]
		}
	}
	return false
}

var versionPyRe = regexp.MustCompile(`(?m)^VERSION\s*=\s*"([^"]+)"`)

func treeVersion(root string) string {
	data, err := os.ReadFile(filepath.Join(root, "_internal", "app", "version.py"))
	if err != nil {
		return ""
	}
	m := versionPyRe.FindSubmatch(data)
	if m == nil {
		return ""
	}
	return string(m[1])
}

func validateProgramTree(root, expectVersion string) error {
	required := []string{
		exeName,
		filepath.Join("_internal", "run.py"),
		filepath.Join("_internal", "app", "version.py"),
		filepath.Join("_internal", "app", "server.py"),
		filepath.Join("_internal", "runtime", "pythonw.exe"),
		filepath.Join("_internal", "runtime", "python312.dll"),
		filepath.Join("_internal", "runtime", "python312.zip"),
		filepath.Join("_internal", "static", "index.html"),
	}
	for _, rel := range required {
		info, err := os.Stat(filepath.Join(root, rel))
		if err != nil {
			return fmt.Errorf("程序不完整，缺 %s", rel)
		}
		if info.IsDir() || info.Size() == 0 {
			return fmt.Errorf("程序不完整，%s 为空", rel)
		}
	}
	// 截断/半替换的二进制存在但已损坏：校验 PE(MZ) 与 zip(PK) 头
	for rel, magic := range map[string]string{
		exeName: "MZ",
		filepath.Join("_internal", "runtime", "pythonw.exe"):   "MZ",
		filepath.Join("_internal", "runtime", "python312.dll"): "MZ",
		filepath.Join("_internal", "runtime", "python312.zip"): "PK",
	} {
		f, err := os.Open(filepath.Join(root, rel))
		if err != nil {
			return fmt.Errorf("程序不完整，缺 %s", rel)
		}
		head := make([]byte, 2)
		_, readErr := io.ReadFull(f, head)
		f.Close()
		if readErr != nil || string(head) != magic {
			return fmt.Errorf("程序文件损坏（半替换/截断）：%s", rel)
		}
	}
	if expectVersion != "" {
		got := treeVersion(root)
		want := strings.TrimPrefix(expectVersion, "v")
		if got != want {
			return fmt.Errorf("更新包版本不一致：清单 %s，包内 %s", want, got)
		}
	}
	return nil
}

func safeJoin(base, name string) (string, error) {
	clean := filepath.Clean(filepath.FromSlash(name))
	if filepath.IsAbs(clean) || clean == ".." ||
		strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("更新包含越界路径：%s", name)
	}
	return filepath.Join(base, clean), nil
}

func extractUpdate(zipPath, dest string) (string, error) {
	r, err := zip.OpenReader(zipPath)
	if err != nil {
		return "", err
	}
	defer r.Close()
	for _, f := range r.File {
		if f.Mode()&os.ModeSymlink != 0 {
			return "", fmt.Errorf("更新包含符号链接：%s", f.Name)
		}
		target, err := safeJoin(dest, f.Name)
		if err != nil {
			return "", err
		}
		if f.FileInfo().IsDir() {
			if err := os.MkdirAll(target, 0o755); err != nil {
				return "", err
			}
			continue
		}
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return "", err
		}
		src, err := f.Open()
		if err != nil {
			return "", err
		}
		out, err := os.OpenFile(target, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o644)
		if err != nil {
			src.Close()
			return "", err
		}
		_, copyErr := io.Copy(out, src)
		src.Close()
		closeErr := out.Close()
		if copyErr != nil {
			return "", copyErr
		}
		if closeErr != nil {
			return "", closeErr
		}
	}
	entries, err := os.ReadDir(dest)
	if err != nil {
		return "", err
	}
	if len(entries) == 1 && entries[0].IsDir() {
		return filepath.Join(dest, entries[0].Name()), nil
	}
	return dest, nil
}

func renameWithRetry(src, dst string) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	var err error
	for i := 0; i < renameRetries; i++ {
		if err = os.Rename(src, dst); err == nil {
			return nil
		}
		time.Sleep(renameRetryDelay)
	}
	return err
}

func isPreservedName(name string) bool {
	return name == "data" || name == "knowledge" ||
		name == "数据在本机.txt" || name == "便携模式.txt" ||
		strings.HasPrefix(name, ".update") ||
		name == "update-pending.json" || name == "update-result.json" ||
		name == "update-restart-request.json" || name == "update-journal.json"
}

func programItemNames(src string) ([]string, error) {
	names := map[string]bool{exeName: true, "_internal": true, "使用说明.txt": true}
	entries, err := os.ReadDir(src)
	if err != nil {
		return nil, err
	}
	for _, e := range entries {
		if !isPreservedName(e.Name()) {
			names[e.Name()] = true
		}
	}
	out := make([]string, 0, len(names))
	for n := range names {
		out = append(out, n)
	}
	sort.Strings(out)
	return out, nil
}

func restoreFrom(backup string) error {
	if err := validateProgramTree(backup, ""); err != nil {
		return err
	}
	stamp := time.Now().Format("20060102-150405")
	broken := filepath.Join(exeRoot, ".update-broken", stamp)
	names, err := programItemNames(backup)
	if err != nil {
		return err
	}
	for _, name := range names {
		cur := filepath.Join(exeRoot, name)
		if _, err := os.Stat(cur); err == nil {
			if err := renameWithRetry(cur, filepath.Join(broken, name)); err != nil {
				return err
			}
		}
		if _, err := os.Stat(filepath.Join(backup, name)); err == nil {
			if err := renameWithRetry(filepath.Join(backup, name), cur); err != nil {
				return err
			}
		}
	}
	return validateProgramTree(exeRoot, "")
}

func recoverInterruptedUpdate() bool {
	if err := validateProgramTree(exeRoot, ""); err == nil {
		_ = os.Remove(journalPath())
		return false
	}
	var candidates []string
	if data, err := os.ReadFile(journalPath()); err == nil {
		var j updateJournal
		if json.Unmarshal(data, &j) == nil {
			if j.Backup != "" {
				candidates = append(candidates, j.Backup)
			}
			if j.Stage != "" {
				candidates = append(candidates, j.Stage)
			}
		}
	}
	for _, base := range []string{".update-backup", ".update"} {
		entries, _ := os.ReadDir(filepath.Join(exeRoot, base))
		sort.Slice(entries, func(i, j int) bool { return entries[i].Name() > entries[j].Name() })
		for _, e := range entries {
			if e.IsDir() {
				p := filepath.Join(exeRoot, base, e.Name())
				candidates = append(candidates, p)
				sub, _ := os.ReadDir(p)
				if len(sub) == 1 && sub[0].IsDir() {
					candidates = append(candidates, filepath.Join(p, sub[0].Name()))
				}
			}
		}
	}
	// 备份/暂存都不可用时，用 pending 更新包解压恢复完整程序
	if data, err := os.ReadFile(filepath.Join(exeRoot, "update-pending.json")); err == nil {
		var m updateManifest
		if json.Unmarshal(data, &m) == nil && m.Zip != "" {
			if zipPath, err := safeJoin(exeRoot, m.Zip); err == nil {
				work := filepath.Join(exeRoot, ".update", "recover-extract")
				_ = os.RemoveAll(work)
				if src, err := extractUpdate(zipPath, work); err == nil {
					candidates = append(candidates, src)
				}
			}
		}
	}
	for _, cand := range candidates {
		if validateProgramTree(cand, "") != nil {
			continue
		}
		if err := restoreFrom(cand); err != nil {
			writeUpdateResult("recover_failed", false, true, "",
				"程序不完整且自动恢复失败：请完整解压新版覆盖软件文件夹（保留 data 与 knowledge，不要删除）",
				err.Error(), 0)
			continue
		}
		_ = os.Remove(journalPath())
		writeUpdateResult("recovered", true, false, treeVersion(exeRoot),
			"检测到上次更新中断，已自动恢复完整程序，data 与 knowledge 原样保留", "", 0)
		if treeVersion(exeRoot) != appVersion {
			if err := launchUpdatedExe(); err == nil {
				return true
			}
		}
		return false
	}
	writeUpdateResult("incomplete", false, true, "",
		"程序文件不完整（可能缺 _internal/runtime/pythonw.exe）：请完整解压新版覆盖软件文件夹，保留 data 与 knowledge，不要删除",
		"", 0)
	return false
}

func acquireUpdateLock() (func(), bool) {
	dir := filepath.Join(exeRoot, ".update")
	_ = os.MkdirAll(dir, 0o755)
	lock := filepath.Join(dir, "apply.lock")
	for i := 0; i < 2; i++ {
		f, err := os.OpenFile(lock, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o644)
		if err == nil {
			fmt.Fprintf(f, "%d %s", os.Getpid(), time.Now().Format(time.RFC3339))
			f.Close()
			return func() { _ = os.Remove(lock) }, true
		}
		if info, err := os.Stat(lock); err == nil &&
			(!processIsApp(lockOwnerPid(lock)) ||
				time.Since(info.ModTime()) > 30*time.Minute) {
			_ = os.Remove(lock)
			continue
		}
		return nil, false
	}
	return nil, false
}

func applyPendingUpdate() bool {
	manifestPath := filepath.Join(exeRoot, "update-pending.json")
	data, err := os.ReadFile(manifestPath)
	if err != nil {
		return false
	}
	var m updateManifest
	if json.Unmarshal(data, &m) != nil || m.Zip == "" || m.Version == "" {
		writeUpdateResult("invalid", false, false, m.Version,
			"更新清单损坏，已清除；请在软件里点「检查更新」重新下载", "", m.Attempts)
		_ = os.Remove(manifestPath)
		return false
	}
	if !semverGreater(m.Version, appVersion) {
		_ = os.Remove(manifestPath)
		writeUpdateResult("already_current", true, false, m.Version,
			"已是 "+m.Version+"，无需更新", "", m.Attempts)
		return false
	}
	restartRequested := false
	if _, err := os.Stat(filepath.Join(exeRoot, "update-restart-request.json")); err == nil {
		restartRequested = true
	}
	if m.Attempts >= 5 && !restartRequested {
		writeUpdateResult("manual_needed", false, true, m.Version,
			"自动更新已重试多次未成功：请关闭旧版窗口后完整解压新版覆盖软件文件夹，保留 data 与 knowledge；或在软件里点「立即重启更新」再试一次",
			m.LastError, m.Attempts)
		return false
	}
	unlock, ok := acquireUpdateLock()
	if !ok {
		writeUpdateResult("busy", false, true, m.Version,
			"另一个更新正在进行，本次跳过，下次打开自动重试", "", m.Attempts)
		return false
	}
	defer unlock()

	deferFail := func(state string, err error) bool {
		m.Attempts++
		m.LastError = err.Error()
		_ = writeJSONAtomic(manifestPath, m)
		writeUpdateResult(state, false, true, m.Version,
			plainUpdateError(err), err.Error(), m.Attempts)
		return false
	}
	invalidFail := func(err error) bool {
		writeUpdateResult("invalid_package", false, false, m.Version,
			"更新包不完整或校验失败，已拒绝替换，旧版完好；请在软件里点「检查更新」重新下载",
			err.Error(), m.Attempts)
		_ = os.Remove(manifestPath)
		return false
	}

	zipPath, err := safeJoin(exeRoot, m.Zip)
	if err != nil {
		return invalidFail(err)
	}
	raw, err := os.ReadFile(zipPath)
	if err != nil {
		return deferFail("package_missing", fmt.Errorf("更新包暂未就绪：%w", err))
	}
	sum := sha256.Sum256(raw)
	if m.Sha256 == "" || !strings.EqualFold(hex.EncodeToString(sum[:]), m.Sha256) {
		return invalidFail(fmt.Errorf("更新包 SHA256 校验失败"))
	}
	probe := filepath.Join(exeRoot, ".update", ".write-probe")
	if err := os.WriteFile(probe, []byte("ok"), 0o644); err != nil {
		return deferFail("not_writable", err)
	}
	_ = os.Remove(probe)

	stamp := time.Now().Format("20060102-150405")
	work := filepath.Join(exeRoot, ".update", "extract-"+stamp)
	src, err := extractUpdate(zipPath, work)
	if err != nil {
		_ = os.RemoveAll(work)
		return deferFail("extract_failed", err)
	}
	defer os.RemoveAll(work)
	if err := validateProgramTree(src, m.Version); err != nil {
		return invalidFail(err)
	}
	if prepareForUpdate != nil {
		if err := prepareForUpdate(); err != nil {
			return deferFail("backend_busy", err)
		}
	}
	names, err := programItemNames(src)
	if err != nil {
		return deferFail("stage_unreadable", err)
	}
	backup := filepath.Join(exeRoot, ".update-backup", stamp)
	journal := updateJournal{Version: m.Version, Phase: "backing_up",
		Backup: backup, Stage: src, At: time.Now().Format(time.RFC3339)}
	_ = writeJSONAtomic(journalPath(), journal)

	type movedItem struct{ original, saved string }
	var moved []movedItem
	rollback := func(reason error) bool {
		for _, name := range names {
			_ = os.RemoveAll(filepath.Join(exeRoot, name))
		}
		var rbErr error
		for _, it := range moved {
			if _, err := os.Stat(it.saved); err == nil {
				if err := renameWithRetry(it.saved, it.original); err != nil {
					rbErr = err
				}
			}
		}
		if rbErr == nil {
			rbErr = validateProgramTree(exeRoot, "")
		}
		if rbErr != nil {
			journal.Phase = "rollback_incomplete"
			_ = writeJSONAtomic(journalPath(), journal)
			m.Attempts++
			m.LastError = reason.Error() + "；回滚未完成：" + rbErr.Error()
			_ = writeJSONAtomic(manifestPath, m)
			writeUpdateResult("rollback_incomplete", false, true, m.Version,
				"更新失败且回滚未完成，下次打开将自动恢复；如仍失败请完整解压新版覆盖（保留 data 与 knowledge）",
				m.LastError, m.Attempts)
			return false
		}
		_ = os.Remove(journalPath())
		return deferFail("rolled_back", reason)
	}
	for _, name := range names {
		cur := filepath.Join(exeRoot, name)
		if _, err := os.Stat(cur); err != nil {
			continue
		}
		saved := filepath.Join(backup, name)
		if err := renameWithRetry(cur, saved); err != nil {
			return rollback(fmt.Errorf("备份旧程序 %s 失败：%w", name, err))
		}
		moved = append(moved, movedItem{cur, saved})
	}
	journal.Phase = "swapping"
	_ = writeJSONAtomic(journalPath(), journal)
	for _, name := range names {
		staged := filepath.Join(src, name)
		if _, err := os.Stat(staged); err != nil {
			continue
		}
		if err := renameWithRetry(staged, filepath.Join(exeRoot, name)); err != nil {
			return rollback(fmt.Errorf("替换 %s 失败：%w", name, err))
		}
	}
	journal.Phase = "verifying"
	_ = writeJSONAtomic(journalPath(), journal)
	if err := validateProgramTree(exeRoot, m.Version); err != nil {
		return rollback(fmt.Errorf("替换后完整性校验失败：%w", err))
	}
	_ = os.Remove(manifestPath)
	_ = os.Remove(filepath.Join(exeRoot, "update-restart-request.json"))
	_ = os.Remove(zipPath)
	_ = os.Remove(journalPath())
	writeUpdateResult("updated", true, false, m.Version,
		"已更新到 "+m.Version+"，data 与 knowledge 原样保留；旧程序备份在 .update-backup/"+stamp,
		"", m.Attempts)
	if err := launchUpdatedExe(); err != nil {
		writeUpdateResult("updated_manual_open", true, false, m.Version,
			"已更新到 "+m.Version+"，请双击软件图标打开", err.Error(), m.Attempts)
		return false
	}
	return true
}
