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
	Version      string   `json:"version"`
	Zip          string   `json:"zip"`
	Sha256       string   `json:"sha256"`
	Repo         string   `json:"repo"`
	StagedAt     string   `json:"staged_at,omitempty"`
	Attempts     int      `json:"attempts,omitempty"`
	LastError    string   `json:"last_error,omitempty"`
	Tier         string   `json:"tier,omitempty"`
	ChangedFiles []string `json:"changed_files,omitempty"`
	ChangedCount int      `json:"changed_count,omitempty"`
	HotUpgrade   bool     `json:"hot_upgrade,omitempty"`
}

// zip 解压上限（防 zip 炸弹）与热升级分级范围，与 app/updater.py 同口径
const (
	maxZipEntries      = 20000
	maxZipUncompressed = 1024 * 1024 * 1024
	maxZipSingleFile   = 512 * 1024 * 1024
	maxZipRatio        = 200
	maxUpdateAttempts  = 5
)

func isTierAPath(rel string) bool {
	rel = filepath.ToSlash(rel)
	switch rel {
	case "_internal/run.py", "_internal/README.md",
		"_internal/THIRD_PARTY_NOTICES.md", "使用说明.txt":
		return true
	}
	for _, pfx := range []string{"_internal/app/", "_internal/static/",
		"_internal/docs/"} {
		if strings.HasPrefix(rel, pfx) {
			return true
		}
	}
	return false
}

func recordUpdateStat(ok bool, version string, hot bool) {
	path := filepath.Join(exeRoot, "update-stats.json")
	stats := map[string]any{"attempts": 0, "successes": 0,
		"failures": 0, "hot_successes": 0}
	if data, err := os.ReadFile(path); err == nil {
		_ = json.Unmarshal(data, &stats)
	}
	num := func(k string) int {
		if v, ok := stats[k].(float64); ok {
			return int(v)
		}
		return 0
	}
	stats["attempts"] = num("attempts") + 1
	if ok {
		stats["successes"] = num("successes") + 1
		if hot {
			stats["hot_successes"] = num("hot_successes") + 1
		}
	} else {
		stats["failures"] = num("failures") + 1
	}
	stats["last_version"] = version
	stats["last_at"] = time.Now().Format("2006-01-02T15:04:05")
	if ok {
		stats["last_result"] = "ok"
	} else {
		stats["last_result"] = "failed"
	}
	delete(stats, "success_rate")
	delete(stats, "success_rate_label")
	_ = writeJSONAtomic(path, stats)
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
	if len(r.File) > maxZipEntries {
		return "", fmt.Errorf("更新包条目过多（%d），已拒绝解压", len(r.File))
	}
	var totalUncompressed uint64
	seenLower := map[string]string{}
	for _, f := range r.File {
		totalUncompressed += f.UncompressedSize64
		if totalUncompressed > maxZipUncompressed {
			return "", fmt.Errorf("更新包解压后过大，已拒绝（防 zip 炸弹）")
		}
		if f.UncompressedSize64 > maxZipSingleFile {
			return "", fmt.Errorf("更新包单文件过大：%s，已拒绝", f.Name)
		}
		if f.CompressedSize64 > 0 && f.UncompressedSize64 > 10*1024*1024 &&
			f.UncompressedSize64/f.CompressedSize64 > maxZipRatio {
			return "", fmt.Errorf("更新包压缩比异常：%s，已拒绝（防 zip 炸弹）", f.Name)
		}
		// 大小写保留：Windows 不区分大小写，仅大小写不同的路径
		// 会互相覆盖，拒绝而非静默丢文件
		lower := strings.ToLower(filepath.ToSlash(f.Name))
		if prev, dup := seenLower[lower]; dup && prev != f.Name {
			return "", fmt.Errorf(
				"更新包含仅大小写不同的路径（%s / %s），已拒绝", prev, f.Name)
		}
		seenLower[lower] = f.Name
	}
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
		_, copyErr := io.Copy(out, io.LimitReader(src, maxZipSingleFile+1))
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
	// 大小写不敏感：用户文件夹里 Data/KNOWLEDGE 同样是数据，
	// 绝不能被当程序文件搬走（Windows 文件系统不区分大小写）
	lower := strings.ToLower(name)
	return lower == "data" || lower == "knowledge" ||
		name == "数据在本机.txt" || name == "便携模式.txt" ||
		strings.HasPrefix(lower, ".update") ||
		lower == "update-pending.json" || lower == "update-result.json" ||
		lower == "update-restart-request.json" ||
		lower == "update-journal.json" ||
		lower == "update-hot-request.json" ||
		lower == "update-stats.json"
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
	if !semverGreater(m.Version, effectiveVersion()) {
		_ = os.Remove(manifestPath)
		writeUpdateResult("already_current", true, false, m.Version,
			"已是 "+m.Version+"，无需更新", "", m.Attempts)
		return false
	}
	if m.Attempts >= maxUpdateAttempts {
		// 重试逃生：达上限隔离清单，软件正常打开旧版不再每次
		// 启动都重试卡住；用户可在软件里点检查更新重新下载，
		// 或完整解压新版覆盖（保留 data 与 knowledge）。
		quarantine := filepath.Join(exeRoot, "update-pending.disabled.json")
		_ = os.Rename(manifestPath, quarantine)
		_ = os.Remove(filepath.Join(exeRoot, "update-restart-request.json"))
		recordUpdateStat(false, m.Version, false)
		writeUpdateResult("manual_needed", false, true, m.Version,
			"自动更新已重试多次未成功，已暂停自动重试，旧版可正常使用。"+
				"请在软件里点「检查更新」重新下载，或完整解压新版覆盖"+
				"软件文件夹（保留 data 与 knowledge）",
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
	recordUpdateStat(true, m.Version, false)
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

// applyHotUpdate TierA 热升级：窗口不关，只换 Python/static/docs
// 文件。调用方（main）负责先停后端、成功后重启后端并刷新界面；
// 任一步失败整批回滚旧文件，调用方重启旧后端，资料永不触碰。
// 返回 (applied, error)。清单不是 TierA 或实际变更含 TierB
// 文件时拒绝（防清单被篡改把 exe 变更伪装成热升级）。
func applyHotUpdate() (bool, error) {
	manifestPath := filepath.Join(exeRoot, "update-pending.json")
	data, err := os.ReadFile(manifestPath)
	if err != nil {
		return false, fmt.Errorf("没有待热升级的新版")
	}
	var m updateManifest
	if json.Unmarshal(data, &m) != nil || m.Zip == "" || m.Version == "" {
		return false, fmt.Errorf("更新清单损坏，请点检查更新重新下载")
	}
	if m.Tier != "A" {
		return false, fmt.Errorf("这一版含桌面程序变更，不能热升级，请重启更新")
	}
	if !semverGreater(m.Version, effectiveVersion()) {
		_ = os.Remove(manifestPath)
		return false, fmt.Errorf("已是 %s，无需更新", m.Version)
	}
	unlock, ok := acquireUpdateLock()
	if !ok {
		return false, fmt.Errorf("另一个更新正在进行，请稍后再试")
	}
	defer unlock()
	zipPath, err := safeJoin(exeRoot, m.Zip)
	if err != nil {
		return false, err
	}
	raw, err := os.ReadFile(zipPath)
	if err != nil {
		return false, fmt.Errorf("更新包暂未就绪：%w", err)
	}
	sum := sha256.Sum256(raw)
	if m.Sha256 == "" || !strings.EqualFold(hex.EncodeToString(sum[:]), m.Sha256) {
		recordUpdateStat(false, m.Version, true)
		return false, fmt.Errorf("更新包 SHA256 校验失败，已拒绝热升级")
	}
	stamp := time.Now().Format("20060102-150405")
	work := filepath.Join(exeRoot, ".update", "hot-extract-"+stamp)
	src, err := extractUpdate(zipPath, work)
	if err != nil {
		_ = os.RemoveAll(work)
		return false, err
	}
	defer os.RemoveAll(work)
	if err := validateProgramTree(src, m.Version); err != nil {
		recordUpdateStat(false, m.Version, true)
		return false, err
	}
	// 逐文件对比：只换内容变化的 TierA 文件；发现 TierB 变更拒绝
	type change struct{ rel, staged, current, backup string }
	var changes []change
	backupRoot := filepath.Join(exeRoot, ".update-backup", "hot-"+stamp)
	err = filepath.Walk(src, func(p string, info os.FileInfo, err error) error {
		if err != nil || info.IsDir() {
			return err
		}
		rel, _ := filepath.Rel(src, p)
		relSlash := filepath.ToSlash(rel)
		if isPreservedName(strings.Split(relSlash, "/")[0]) {
			return nil
		}
		current := filepath.Join(exeRoot, rel)
		stagedData, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		if curData, err := os.ReadFile(current); err == nil &&
			sha256.Sum256(curData) == sha256.Sum256(stagedData) {
			return nil // 未变化
		}
		if !isTierAPath(relSlash) {
			return fmt.Errorf("变更含桌面程序/运行时文件 %s，不能热升级，请重启更新", relSlash)
		}
		changes = append(changes, change{rel, p, current,
			filepath.Join(backupRoot, rel)})
		return nil
	})
	if err != nil {
		return false, err
	}
	// 备份旧文件后逐个原子替换；失败整批回滚
	var done []change
	rollback := func(reason error) (bool, error) {
		for _, c := range done {
			_ = os.Remove(c.current)
			if _, err := os.Stat(c.backup); err == nil {
				_ = renameWithRetry(c.backup, c.current)
			}
		}
		recordUpdateStat(false, m.Version, true)
		writeUpdateResult("hot_rolled_back", false, true, m.Version,
			"热升级未完成，已自动回滚到旧版且资料保留；可点重启更新完成",
			reason.Error(), m.Attempts)
		return false, reason
	}
	for _, c := range changes {
		if _, err := os.Stat(c.current); err == nil {
			if err := renameWithRetry(c.current, c.backup); err != nil {
				return rollback(fmt.Errorf("备份 %s 失败：%w", c.rel, err))
			}
		}
		done = append(done, c)
		if err := renameWithRetry(c.staged, c.current); err != nil {
			return rollback(fmt.Errorf("替换 %s 失败：%w", c.rel, err))
		}
	}
	if err := validateProgramTree(exeRoot, m.Version); err != nil {
		return rollback(fmt.Errorf("热升级后完整性校验失败：%w", err))
	}
	_ = os.Remove(manifestPath)
	_ = os.Remove(zipPath)
	recordUpdateStat(true, m.Version, true)
	writeUpdateResult("hot_updated", true, false, m.Version,
		"已热升级到 "+m.Version+"（窗口未关），data 与 knowledge 原样保留；"+
			"旧文件备份在 .update-backup/hot-"+stamp, "", m.Attempts)
	return true, nil
}
