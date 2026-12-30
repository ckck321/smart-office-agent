package main

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func writeTree(t *testing.T, root, version string) {
	t.Helper()
	files := map[string]string{
		exeName:                              "MZexe-" + version,
		filepath.Join("_internal", "run.py"): "run",
		filepath.Join("_internal", "app", "version.py"):        "VERSION = \"" + version + "\"\n",
		filepath.Join("_internal", "app", "server.py"):         "server",
		filepath.Join("_internal", "runtime", "pythonw.exe"):   "MZpythonw",
		filepath.Join("_internal", "runtime", "python312.dll"): "MZdll",
		filepath.Join("_internal", "runtime", "python312.zip"): "PKzip",
		filepath.Join("_internal", "static", "index.html"):     "<html>",
		"使用说明.txt": "说明" + version,
	}
	for rel, body := range files {
		p := filepath.Join(root, rel)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

func makeUpdateZip(t *testing.T, root, version string, omit string) (string, string) {
	t.Helper()
	stage := filepath.Join(root, "pkg-src")
	writeTree(t, stage, version)
	if omit != "" {
		_ = os.Remove(filepath.Join(stage, omit))
	}
	zipPath := filepath.Join(root, ".update", "update-v"+version+".zip")
	if err := os.MkdirAll(filepath.Dir(zipPath), 0o755); err != nil {
		t.Fatal(err)
	}
	f, err := os.Create(zipPath)
	if err != nil {
		t.Fatal(err)
	}
	zw := zip.NewWriter(f)
	err = filepath.Walk(stage, func(p string, info os.FileInfo, err error) error {
		if err != nil || info.IsDir() {
			return err
		}
		rel, _ := filepath.Rel(root, p)
		// 包内顶层文件夹模拟真实便携包结构
		arc := filepath.Join("智能办公室Agent-Windows便携版",
			rel[len("pkg-src")+1:])
		w, err := zw.Create(filepath.ToSlash(arc))
		if err != nil {
			return err
		}
		data, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		_, err = w.Write(data)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := zw.Close(); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
	_ = os.RemoveAll(stage)
	raw, _ := os.ReadFile(zipPath)
	sum := sha256.Sum256(raw)
	manifest := updateManifest{Version: "v" + version,
		Zip:    ".update/update-v" + version + ".zip",
		Sha256: hex.EncodeToString(sum[:]), Repo: "ckck321/smart-office-agent"}
	if err := writeJSONAtomic(filepath.Join(root, "update-pending.json"), manifest); err != nil {
		t.Fatal(err)
	}
	return zipPath, manifest.Sha256
}

func setupRoot(t *testing.T) string {
	t.Helper()
	root := t.TempDir()
	exeRoot = root
	renameRetryDelay = 0
	renameRetries = 2
	prepareForUpdate = nil
	launched := false
	launchUpdatedExe = func() error { launched = true; return nil }
	t.Cleanup(func() { _ = launched })
	writeTree(t, root, appVersion)
	for _, d := range []string{"data", "knowledge"} {
		if err := os.MkdirAll(filepath.Join(root, d), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(root, d, "keep.txt"),
			[]byte(d+"-keep"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

func TestApplyPendingUpdateEndToEnd(t *testing.T) {
	root := setupRoot(t)
	makeUpdateZip(t, root, "9.9.9", "")
	if !applyPendingUpdate() {
		t.Fatal("apply should relaunch")
	}
	if got := treeVersion(root); got != "9.9.9" {
		t.Fatalf("version=%s want 9.9.9", got)
	}
	if err := validateProgramTree(root, "9.9.9"); err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{"data", "knowledge"} {
		b, err := os.ReadFile(filepath.Join(root, d, "keep.txt"))
		if err != nil || string(b) != d+"-keep" {
			t.Fatalf("%s not preserved: %s %v", d, b, err)
		}
	}
	if _, err := os.Stat(filepath.Join(root, "update-pending.json")); !os.IsNotExist(err) {
		t.Fatal("pending should be removed after success")
	}
}

func TestIncompletePackageRejectedOldIntact(t *testing.T) {
	root := setupRoot(t)
	makeUpdateZip(t, root, "9.9.9",
		filepath.Join("_internal", "runtime", "pythonw.exe"))
	if applyPendingUpdate() {
		t.Fatal("incomplete package must not apply")
	}
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatalf("old tree damaged: %v", err)
	}
}

func TestBackendBusyDefersAndRetainsPending(t *testing.T) {
	root := setupRoot(t)
	makeUpdateZip(t, root, "9.9.9", "")
	prepareForUpdate = func() error { return fmt.Errorf("旧版服务仍在运行") }
	if applyPendingUpdate() {
		t.Fatal("busy backend must defer")
	}
	data, err := os.ReadFile(filepath.Join(root, "update-pending.json"))
	if err != nil {
		t.Fatalf("pending must be retained: %v", err)
	}
	var m updateManifest
	if json.Unmarshal(data, &m) != nil || m.Attempts != 1 {
		t.Fatalf("attempts not recorded: %+v", m)
	}
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatal(err)
	}
	// 旧后端退出后重试成功
	prepareForUpdate = nil
	if !applyPendingUpdate() || treeVersion(root) != "9.9.9" {
		t.Fatal("retry should succeed")
	}
}

func TestRecoverInterruptedUpdateRestoresPythonw(t *testing.T) {
	root := setupRoot(t)
	backup := filepath.Join(root, ".update-backup", "20260101-000000")
	writeTree(t, backup, appVersion)
	// 模拟替换中断：pythonw.exe 被删
	if err := os.Remove(filepath.Join(root, "_internal", "runtime", "pythonw.exe")); err != nil {
		t.Fatal(err)
	}
	journal := updateJournal{Version: "v9.9.9", Phase: "swapping", Backup: backup}
	if err := writeJSONAtomic(journalPath(), journal); err != nil {
		t.Fatal(err)
	}
	recoverInterruptedUpdate()
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatalf("recovery failed: %v", err)
	}
	b, _ := os.ReadFile(filepath.Join(root, "knowledge", "keep.txt"))
	if string(b) != "knowledge-keep" {
		t.Fatal("knowledge damaged by recovery")
	}
}

func TestCorruptPythonwDetectedAndRecovered(t *testing.T) {
	root := setupRoot(t)
	backup := filepath.Join(root, ".update-backup", "20260101-000000")
	writeTree(t, backup, appVersion)
	// 半替换截断：文件存在但 MZ 头损坏
	if err := os.WriteFile(filepath.Join(root, "_internal", "runtime", "pythonw.exe"),
		[]byte("truncated"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := validateProgramTree(root, ""); err == nil {
		t.Fatal("corrupt pythonw must fail validation")
	}
	journal := updateJournal{Version: "v9.9.9", Phase: "swapping", Backup: backup}
	if err := writeJSONAtomic(journalPath(), journal); err != nil {
		t.Fatal(err)
	}
	recoverInterruptedUpdate()
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatalf("recovery from corrupt tree failed: %v", err)
	}
}

func TestStaleUpdateLockOwnerDeadCleared(t *testing.T) {
	root := setupRoot(t)
	lock := filepath.Join(root, ".update", "apply.lock")
	if err := os.MkdirAll(filepath.Dir(lock), 0o755); err != nil {
		t.Fatal(err)
	}
	// 重启电脑后残留锁：持锁 pid 不存在/不是本软件，立即清理不堵 30 分钟
	if err := os.WriteFile(lock, []byte("999999 2026-01-01T00:00:00Z"), 0o644); err != nil {
		t.Fatal(err)
	}
	unlock, ok := acquireUpdateLock()
	if !ok {
		t.Fatal("stale lock with dead owner must be cleared")
	}
	unlock()
}

func TestPreservedNamesCaseInsensitive(t *testing.T) {
	for _, name := range []string{"data", "Data", "DATA", "knowledge",
		"Knowledge", "KNOWLEDGE", "update-hot-request.json",
		"UPDATE-STATS.JSON"} {
		if !isPreservedName(name) {
			t.Fatalf("%s must be preserved", name)
		}
	}
	if isPreservedName("_internal") || isPreservedName(exeName) {
		t.Fatal("program files must not be preserved")
	}
}

func TestTierAPathClassification(t *testing.T) {
	for _, p := range []string{"_internal/app/server.py",
		"_internal/static/app.js", "_internal/docs/API.md",
		"_internal/run.py", "使用说明.txt"} {
		if !isTierAPath(p) {
			t.Fatalf("%s should be TierA", p)
		}
	}
	for _, p := range []string{exeName, "_internal/runtime/pythonw.exe",
		"_internal/vendor/deer-flow/x.py"} {
		if isTierAPath(p) {
			t.Fatalf("%s should be TierB", p)
		}
	}
}

func TestRetryEscapeQuarantinesManifest(t *testing.T) {
	root := setupRoot(t)
	makeUpdateZip(t, root, "9.9.9", "")
	manifestPath := filepath.Join(root, "update-pending.json")
	data, _ := os.ReadFile(manifestPath)
	var m updateManifest
	if json.Unmarshal(data, &m) != nil {
		t.Fatal("manifest parse")
	}
	m.Attempts = maxUpdateAttempts
	m.LastError = "boom"
	if err := writeJSONAtomic(manifestPath, m); err != nil {
		t.Fatal(err)
	}
	if applyPendingUpdate() {
		t.Fatal("exhausted update must not relaunch")
	}
	if _, err := os.Stat(manifestPath); !os.IsNotExist(err) {
		t.Fatal("pending must be quarantined so old version opens")
	}
	if _, err := os.Stat(filepath.Join(root,
		"update-pending.disabled.json")); err != nil {
		t.Fatal("quarantined manifest missing")
	}
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatalf("old tree damaged: %v", err)
	}
}

func TestExtractRejectsCaseCollision(t *testing.T) {
	root := setupRoot(t)
	zipPath := filepath.Join(root, "collision.zip")
	f, err := os.Create(zipPath)
	if err != nil {
		t.Fatal(err)
	}
	zw := zip.NewWriter(f)
	for _, name := range []string{"pkg/Data/x.txt", "pkg/data/x.txt"} {
		w, _ := zw.Create(name)
		_, _ = w.Write([]byte("x"))
	}
	_ = zw.Close()
	_ = f.Close()
	if _, err := extractUpdate(zipPath,
		filepath.Join(root, "out")); err == nil {
		t.Fatal("case-colliding zip must be rejected")
	}
}

func TestHotUpdateTierAOnly(t *testing.T) {
	root := setupRoot(t)
	// 暂存包：只改 app/server.py 与 version.py，exe/runtime 不变
	stage := filepath.Join(root, "hot-src")
	writeTree(t, stage, appVersion)
	if err := os.WriteFile(filepath.Join(stage, "_internal", "app",
		"server.py"), []byte("server-v2"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(stage, "_internal", "app",
		"version.py"), []byte("VERSION = \"9.9.9\"\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	zipPath := filepath.Join(root, ".update", "update-v9.9.9.zip")
	if err := os.MkdirAll(filepath.Dir(zipPath), 0o755); err != nil {
		t.Fatal(err)
	}
	f, err := os.Create(zipPath)
	if err != nil {
		t.Fatal(err)
	}
	zw := zip.NewWriter(f)
	err = filepath.Walk(stage, func(p string, info os.FileInfo,
		err error) error {
		if err != nil || info.IsDir() {
			return err
		}
		rel, _ := filepath.Rel(stage, p)
		w, err := zw.Create(filepath.ToSlash(
			filepath.Join("智能办公室Agent-Windows便携版", rel)))
		if err != nil {
			return err
		}
		data, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		_, err = w.Write(data)
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	_ = zw.Close()
	_ = f.Close()
	_ = os.RemoveAll(stage)
	raw, _ := os.ReadFile(zipPath)
	sum := sha256.Sum256(raw)
	manifest := updateManifest{Version: "v9.9.9",
		Zip:    ".update/update-v9.9.9.zip",
		Sha256: hex.EncodeToString(sum[:]), Tier: "A",
		HotUpgrade: true}
	if err := writeJSONAtomic(filepath.Join(root,
		"update-pending.json"), manifest); err != nil {
		t.Fatal(err)
	}
	applied, err := applyHotUpdate()
	if err != nil || !applied {
		t.Fatalf("hot update failed: applied=%v err=%v", applied, err)
	}
	if got := treeVersion(root); got != "9.9.9" {
		t.Fatalf("version=%s want 9.9.9", got)
	}
	b, _ := os.ReadFile(filepath.Join(root, "_internal", "app",
		"server.py"))
	if string(b) != "server-v2" {
		t.Fatal("server.py not hot-swapped")
	}
	for _, d := range []string{"data", "knowledge"} {
		b, err := os.ReadFile(filepath.Join(root, d, "keep.txt"))
		if err != nil || string(b) != d+"-keep" {
			t.Fatalf("%s not preserved by hot update", d)
		}
	}
	statsRaw, err := os.ReadFile(filepath.Join(root,
		"update-stats.json"))
	if err != nil {
		t.Fatal("update stats not recorded")
	}
	var stats map[string]any
	_ = json.Unmarshal(statsRaw, &stats)
	if stats["hot_successes"] != float64(1) {
		t.Fatalf("hot_successes=%v want 1", stats["hot_successes"])
	}
}

func TestHotUpdateRejectsTierB(t *testing.T) {
	root := setupRoot(t)
	makeUpdateZip(t, root, "9.9.9", "")
	manifestPath := filepath.Join(root, "update-pending.json")
	data, _ := os.ReadFile(manifestPath)
	var m updateManifest
	_ = json.Unmarshal(data, &m)
	m.Tier = "B"
	_ = writeJSONAtomic(manifestPath, m)
	if applied, err := applyHotUpdate(); applied || err == nil {
		t.Fatal("TierB must not hot upgrade")
	}
	if err := validateProgramTree(root, appVersion); err != nil {
		t.Fatal(err)
	}
}
