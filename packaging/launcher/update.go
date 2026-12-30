package main

// 软件内更新的重启替换（v1.5.4）：后端下载校验后写
// update-pending.json + .update/update-vX.zip；下次启动时本文件在
// 启动后端前完成替换：校验 SHA256、安全解压、备份旧程序、
// 保留 data/knowledge、换上新 exe/_internal/使用说明、重新启动
// 新 exe；任一步失败整批回滚并写 update-result.json。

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
	"strings"
	"time"
)

type updateManifest struct {
	Version string `json:"version"`
	Zip     string `json:"zip"`
	Sha256  string `json:"sha256"`
	Repo    string `json:"repo"`
}

func writeUpdateResult(ok bool, version, message string) {
	data, _ := json.Marshal(map[string]any{
		"ok": ok, "version": version, "message": message,
		"at": time.Now().Format("2006-01-02T15:04:05"),
	})
	_ = os.WriteFile(filepath.Join(exeRoot, "update-result.json"), data, 0o644)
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
		out.Close()
		if copyErr != nil {
			return "", copyErr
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

func movePath(src, dst string) error {
	if err := os.MkdirAll(filepath.Dir(dst), 0o755); err != nil {
		return err
	}
	if err := os.Rename(src, dst); err == nil {
		return nil
	}
	// 跨卷/占用时复制后删除
	info, err := os.Stat(src)
	if err != nil {
		return err
	}
	if !info.IsDir() {
		in, err := os.Open(src)
		if err != nil {
			return err
		}
		defer in.Close()
		out, err := os.OpenFile(dst, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o644)
		if err != nil {
			return err
		}
		if _, err := io.Copy(out, in); err != nil {
			out.Close()
			return err
		}
		out.Close()
		return os.Remove(src)
	}
	entries, err := os.ReadDir(src)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(dst, 0o755); err != nil {
		return err
	}
	for _, e := range entries {
		if err := movePath(filepath.Join(src, e.Name()),
			filepath.Join(dst, e.Name())); err != nil {
			return err
		}
	}
	return os.Remove(src)
}

// applyPendingUpdate 返回 true 表示已完成更新并重新启动新 exe，
// 当前（旧）进程应直接退出。
func applyPendingUpdate() bool {
	if os.Getenv("MLA_UPDATE_APPLIED") == "1" {
		return false
	}
	manifestPath := filepath.Join(exeRoot, "update-pending.json")
	data, err := os.ReadFile(manifestPath)
	if err != nil {
		return false
	}
	var m updateManifest
	if json.Unmarshal(data, &m) != nil || m.Zip == "" {
		writeUpdateResult(false, m.Version, "更新清单损坏，已跳过更新")
		_ = os.Remove(manifestPath)
		return false
	}
	zipPath, err := safeJoin(exeRoot, m.Zip)
	if err != nil {
		writeUpdateResult(false, m.Version, err.Error())
		_ = os.Remove(manifestPath)
		return false
	}
	raw, err := os.ReadFile(zipPath)
	if err != nil {
		writeUpdateResult(false, m.Version, "更新包不存在："+err.Error())
		_ = os.Remove(manifestPath)
		return false
	}
	sum := sha256.Sum256(raw)
	if !strings.EqualFold(hex.EncodeToString(sum[:]), m.Sha256) {
		writeUpdateResult(false, m.Version, "更新包 SHA256 校验失败，已拒绝更新")
		_ = os.Remove(manifestPath)
		return false
	}
	stamp := time.Now().Format("20060102-150405")
	work := filepath.Join(exeRoot, ".update", "extract-"+stamp)
	src, err := extractUpdate(zipPath, work)
	if err != nil {
		writeUpdateResult(false, m.Version, "解压更新包失败："+err.Error())
		_ = os.Remove(manifestPath)
		return false
	}
	defer os.RemoveAll(work)
	if _, err := os.Stat(filepath.Join(src, "_internal")); err != nil {
		writeUpdateResult(false, m.Version, "更新包结构不对（缺 _internal），已拒绝")
		_ = os.Remove(manifestPath)
		return false
	}
	backup := filepath.Join(exeRoot, ".update-backup", stamp)
	type movedItem struct{ original, saved string }
	var moved []movedItem
	rollback := func(reason string) bool {
		entries, _ := os.ReadDir(exeRoot)
		for _, e := range entries {
			name := e.Name()
			if name == "data" || name == "knowledge" ||
				strings.HasPrefix(name, ".update") ||
				name == "update-pending.json" ||
				name == "update-result.json" ||
				name == "update-restart-request.json" {
				continue
			}
			_ = os.RemoveAll(filepath.Join(exeRoot, name))
		}
		for _, it := range moved {
			_ = movePath(it.saved, it.original)
		}
		writeUpdateResult(false, m.Version, "更新失败已回滚："+reason)
		_ = os.Remove(manifestPath)
		return false
	}
	entries, err := os.ReadDir(exeRoot)
	if err != nil {
		return rollback(err.Error())
	}
	for _, e := range entries {
		name := e.Name()
		if name == "data" || name == "knowledge" ||
			strings.HasPrefix(name, ".update") ||
			name == "update-pending.json" || name == "update-result.json" ||
			name == "update-restart-request.json" ||
			name == "update-restart-request.json" {
			continue
		}
		saved := filepath.Join(backup, name)
		if err := movePath(filepath.Join(exeRoot, name), saved); err != nil {
			return rollback(err.Error())
		}
		moved = append(moved, movedItem{filepath.Join(exeRoot, name), saved})
	}
	newEntries, err := os.ReadDir(src)
	if err != nil {
		return rollback(err.Error())
	}
	for _, e := range newEntries {
		if e.Name() == "data" || e.Name() == "knowledge" {
			continue // 数据与知识库永不覆盖
		}
		if err := movePath(filepath.Join(src, e.Name()),
			filepath.Join(exeRoot, e.Name())); err != nil {
			return rollback(err.Error())
		}
	}
	_ = os.Remove(manifestPath)
	_ = os.Remove(filepath.Join(exeRoot, "update-restart-request.json"))
	_ = os.Remove(zipPath)
	writeUpdateResult(true, m.Version,
		"已更新到 "+m.Version+"，data 与 knowledge 原样保留；旧程序备份在 .update-backup/"+stamp)
	// 启动新 exe 后旧进程退出（新进程带标记防重复应用）
	newExe := filepath.Join(exeRoot, "智能办公室Agent.exe")
	cmd := exec.Command(newExe)
	cmd.Env = append(os.Environ(), "MLA_UPDATE_APPLIED=1")
	if err := cmd.Start(); err != nil {
		writeUpdateResult(true, m.Version,
			"已更新到 "+m.Version+"，请手动双击软件图标打开")
		return false
	}
	return true
}
