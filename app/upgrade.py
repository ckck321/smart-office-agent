"""升级无缝衔接：旧数据识别、迁移前备份、失败回滚、旧文件夹接管。

核心口径：
- 程序文件与用户数据分离。AppData 模式数据在系统用户目录；
  便携模式数据在软件文件夹 data/、知识库在 knowledge/。升级包
  本身不携带 data/knowledge.db，覆盖程序不会覆盖已吸收资料。
- 启动时先识别旧应用版本与各数据库 schema，再备份 global.db、
  每条线 line.db、knowledge.db 及含 Key 的配置文件；迁移失败
  按备份整批恢复并中止启动，不带着半迁移状态继续运行。
- 知识库只校验/修复已有 chunks 的 FTS 索引；索引损坏时也只用
  knowledge/files 中已保存的副本重建，绝不重新扫描吸收源目录。
- 新文件夹升级时，若当前数据为空而同级旧文件夹是便携版，
  自动复制合并旧 data/knowledge 并写便携标记；当前已有真实
  数据时不擅自合并，只在升级状态中提示检测到的旧文件夹。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import struct
import uuid
from datetime import datetime
from pathlib import Path

from .version import VERSION, VERSION_LABEL

GLOBAL_SCHEMA_VERSION = 2
LINE_SCHEMA_VERSION = 2
KNOWLEDGE_SCHEMA_VERSION = 1
KEEP_MIGRATION_BACKUPS = 3
STATE_FILE = "upgrade-state.json"
PORTABLE_MARKER = "便携模式.txt"
LOCAL_MARKER = "数据在本机.txt"  # 存在=用户关掉「数据随软件走」；不存在默认随软件走

# 新文件夹接管旧便携数据时不复制的缓存/运行时目录。业务线目录内
# 的 deerflow-home 可能很大且可由运行时重建；artifacts/materials/
# config/line.db 等用户内容保留。
_SKIP_DATA_DIRS = {
    "logs", "capability_env", "deerflow-venv", "deerflow-tools",
    ".trash", "__pycache__", "webview2", "WebView2",
}
_SKIP_LINE_DIRS = {"deerflow-home", "__pycache__", ".cache"}


def now():
    return datetime.now().isoformat(timespec="seconds")


def _chmod(path, mode):
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass


def _mkdir_private(path):
    Path(path).mkdir(parents=True, exist_ok=True)
    _chmod(path, 0o700)


def atomic_write_json(path, data):
    path = Path(path)
    _mkdir_private(path.parent)
    tmp = path.parent / f".{path.name}-{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, json.dumps(data, ensure_ascii=False, indent=2)
                 .encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp), str(path))
    _chmod(path, 0o600)


def read_json(path, default=None):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, dict) else default


def inspect_db(path, marker_table=None):
    """只读检查数据库版本/表/完整性，不创建、不修改文件。"""
    path = Path(path)
    info = {"path": str(path), "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else 0,
            "user_version": 0, "has_tables": False,
            "marker_table": marker_table or "", "has_marker": False,
            "integrity": "missing", "error": ""}
    if not info["exists"] or info["size"] == 0:
        info["integrity"] = "empty"
        return info
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
        try:
            conn.execute("PRAGMA busy_timeout=1000")
            info["user_version"] = int(
                conn.execute("PRAGMA user_version").fetchone()[0] or 0)
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN "
                "('table','view')")}
            info["has_tables"] = bool(tables)
            info["has_marker"] = bool(marker_table and marker_table in tables)
            # v1.6.6：启动探查绝不做全库 quick_check。知识库数万
            # 文档/分段且在移动硬盘上时，每次 inspect 都全库扫描会
            # 让后端数分钟不就绪；完整性检查只在一键修复时做。
            info["integrity"] = "not_checked"
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as e:
        info["integrity"] = "error"
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def inspect_db_fast(path, marker_table=None):
    """v1.6.7 启动探查只读文件头，绝不打开 SQLite。

    移动硬盘大库 + WAL 未 checkpoint 时，仅 mode=ro 打开也可能
    做 WAL 恢复/等 -shm 锁数十秒。user_version 在文件头偏移 60，
    直接读 100 字节即可；表存在性按已知库路径+文件大小推定，
    真正迁移时再打开校验。附带 WAL/SHM 大小供锁诊断。
    """
    path = Path(path)
    info = {"path": str(path), "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else 0,
            "user_version": 0, "has_tables": False,
            "marker_table": marker_table or "", "has_marker": False,
            "integrity": "header_only", "error": "",
            "wal_size": 0, "shm_size": 0}
    for suffix, key in (("-wal", "wal_size"), ("-shm", "shm_size")):
        side = Path(str(path) + suffix)
        if side.is_file():
            info[key] = side.stat().st_size
    if not info["exists"] or info["size"] == 0:
        info["integrity"] = "empty"
        return info
    try:
        with open(path, "rb") as f:
            header = f.read(100)
        if len(header) >= 64 and header[:16] == b"SQLite format 3\x00":
            info["user_version"] = struct.unpack(">I", header[60:64])[0]
            info["has_tables"] = info["size"] > 4096
            info["has_marker"] = bool(marker_table and info["has_tables"])
        else:
            info["integrity"] = "error"
            info["error"] = "不是 SQLite 数据库文件头"
    except OSError as e:
        info["integrity"] = "error"
        info["error"] = f"{type(e).__name__}: {e}"
    return info


def _sqlite_backup(src_path, dest_path):
    dest_path = Path(dest_path)
    _mkdir_private(dest_path.parent)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=30)
    try:
        dst = sqlite3.connect(str(dest_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    _chmod(dest_path, 0o600)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def prune_migration_backups(data_root, keep=KEEP_MIGRATION_BACKUPS):
    backups_root = Path(data_root) / "backups"
    if not backups_root.is_dir():
        return []
    backups = sorted(
        (p for p in backups_root.glob("pre-migration-*") if p.is_dir()),
        key=lambda p: (p.stat().st_mtime, p.name))
    removed = []
    for old in backups[:-keep] if keep > 0 else backups:
        shutil.rmtree(old, ignore_errors=True)
        removed.append(str(old))
    return removed


def create_migration_backup(data_root, entries, from_version="",
                            reason="upgrade"):
    """备份迁移涉及的数据库与配置文件，写 manifest 供回滚/恢复。

    entries: [{kind, source, backup_rel, line_id?}]。数据库用
    SQLite backup API，配置文件原子复制；任一项失败都抛错，
    调用方必须中止迁移。保留最近 3 份 pre-migration 备份。
    """
    data_root = Path(data_root)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    label = f"pre-migration-{from_version or 'legacy'}-to-v{VERSION}-{stamp}"
    dest_root = data_root / "backups" / label
    suffix = 1
    while dest_root.exists():
        suffix += 1
        dest_root = data_root / "backups" / f"{label}-{suffix}"
    _mkdir_private(dest_root)
    manifest_entries = []
    try:
        for entry in entries:
            src = Path(entry["source"])
            if not src.is_file() or src.stat().st_size == 0:
                continue
            rel = Path(entry["backup_rel"])
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"非法备份相对路径：{rel}")
            dest = dest_root / rel
            if src.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
                _sqlite_backup(src, dest)
            else:
                _mkdir_private(dest.parent)
                shutil.copy2(src, dest)
                _chmod(dest, 0o600)
            manifest_entries.append({
                "kind": entry.get("kind", "file"),
                "line_id": entry.get("line_id", ""),
                "backup_rel": rel.as_posix(),
                "size": dest.stat().st_size,
                "sha256": _sha256(dest),
            })
        manifest = {
            "backup_version": 1,
            "reason": reason,
            "created_at": now(),
            "from_app_version": from_version or "legacy-unrecorded",
            "to_app_version": VERSION,
            "entries": manifest_entries,
            "restore_note": "迁移失败时软件自动按此清单恢复；"
                            "也可保留此目录作升级前备份。",
        }
        atomic_write_json(dest_root / "manifest.json", manifest)
    except Exception:
        # 备份不完整时不把它伪装成可用备份；保留现场供排查，
        # 但调用方会中止迁移。目录名加 incomplete 避免误恢复。
        try:
            dest_root.rename(dest_root.with_name(dest_root.name + "-incomplete"))
        except OSError:
            pass
        raise
    prune_migration_backups(data_root)
    return str(dest_root)


def _restore_db(backup_path, target_path):
    target_path = Path(target_path)
    _mkdir_private(target_path.parent)
    tmp = target_path.parent / f".{target_path.name}.restore-{uuid.uuid4().hex[:8]}"
    try:
        _sqlite_backup(backup_path, tmp)
        for suffix in ("-wal", "-shm"):
            side = Path(str(target_path) + suffix)
            if side.exists():
                side.unlink()
        os.replace(str(tmp), str(target_path))
        _chmod(target_path, 0o600)
    finally:
        if tmp.exists():
            tmp.unlink()


def restore_migration_backup(backup_root, data_root, knowledge_root):
    """按 manifest 把数据库/配置恢复到当前数据与知识库目录。"""
    backup_root = Path(backup_root)
    manifest = read_json(backup_root / "manifest.json", {})
    entries = manifest.get("entries") if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        raise RuntimeError(f"迁移备份清单无效：{backup_root}")
    restored = []
    for entry in entries:
        rel = Path(str(entry.get("backup_rel") or ""))
        if rel.is_absolute() or ".." in rel.parts:
            raise RuntimeError(f"迁移备份含非法路径：{rel}")
        src = backup_root / rel
        if not src.is_file():
            raise RuntimeError(f"迁移备份文件缺失：{src}")
        kind = entry.get("kind")
        line_id = str(entry.get("line_id") or "")
        if kind == "global_db":
            target = Path(data_root) / "global.db"
        elif kind == "line_db" and line_id:
            target = Path(data_root) / "lines" / line_id / "line.db"
        elif kind == "knowledge_db":
            target = Path(knowledge_root) / "knowledge.db"
        elif kind == "line_config" and line_id:
            target = Path(data_root) / "lines" / line_id / "config.json"
        elif kind == "model_pool":
            target = Path(data_root) / "model_pool.json"
        elif kind == "upgrade_state":
            target = Path(data_root) / STATE_FILE
        else:
            continue
        if target.suffix.lower() == ".db":
            _restore_db(src, target)
        else:
            _mkdir_private(target.parent)
            tmp = target.parent / f".{target.name}.restore-{uuid.uuid4().hex[:8]}"
            shutil.copy2(src, tmp)
            _chmod(tmp, 0o600)
            os.replace(str(tmp), str(target))
            _chmod(target, 0o600)
        restored.append(str(target))
    return restored


def read_upgrade_state(data_root):
    return read_json(Path(data_root) / STATE_FILE, {}) or {}


def write_upgrade_state(data_root, state):
    atomic_write_json(Path(data_root) / STATE_FILE, state)


def _db_row_count(path, table):
    info = inspect_db(path, table)
    if not info["has_marker"]:
        return 0
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return int(conn.execute(
                f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] or 0)
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


def data_has_meaningful_content(data_root, knowledge_root=None):
    """判断是否已有真实用户数据；空库/仅说明文件不算。"""
    data_root = Path(data_root)
    if _db_row_count(data_root / "global.db", "lines") > 0:
        return True
    pool = read_json(data_root / "model_pool.json", {}) or {}
    if pool.get("entries"):
        return True
    kb_root = Path(knowledge_root) if knowledge_root else data_root / "knowledge"
    if _db_row_count(kb_root / "knowledge.db", "docs") > 0:
        return True
    lines_dir = data_root / "lines"
    if lines_dir.is_dir():
        for cfg in lines_dir.glob("*/config.json"):
            data = read_json(cfg, {}) or {}
            if data.get("api_key") or data.get("key"):
                return True
    return False


def _copy_merge_selective(src, dst, skip_dirs):
    copied = skipped = 0
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        return copied, skipped
    for dirpath, dirnames, filenames in os.walk(src):
        current = Path(dirpath)
        rel_dir = current.relative_to(src)
        kept = []
        for name in dirnames:
            if name in skip_dirs:
                continue
            # 线目录内的运行时缓存不接管，用户产物/资料保留。
            if (len(rel_dir.parts) == 1 and rel_dir.parts[0] == "lines"
                    and name in _SKIP_LINE_DIRS):
                continue
            if (current / name).is_symlink():
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if name.endswith(("-wal", "-shm")) or name == "launcher.pid":
                skipped += 1
                continue
            source = current / name
            if source.is_symlink():
                skipped += 1
                continue
            rel = source.relative_to(src)
            target = dst / rel
            if target.exists():
                # 空占位数据库可被旧库替换；有内容的绝不覆盖。
                if not (source.suffix.lower() == ".db"
                        and target.stat().st_size == 0):
                    skipped += 1
                    continue
            _mkdir_private(target.parent)
            if source.suffix.lower() == ".db":
                try:
                    _sqlite_backup(source, target)
                except Exception:
                    # 损坏/非标准库也原样复制保留，不丢数据、不中断启动
                    shutil.copy2(source, target)
            else:
                shutil.copy2(source, target)
            copied += 1
    return copied, skipped


def _portable_candidate(path):
    path = Path(path)
    return ((path / PORTABLE_MARKER).is_file()
            and (path / "data" / "global.db").is_file())


def follow_software(portable_root):
    """「数据随软件走」开关：默认开；只有本机标记存在才关。"""
    return bool(portable_root) and not (Path(portable_root) / LOCAL_MARKER).is_file()


def folder_writable(root):
    """软件文件夹可写才默认便携；只读介质如实回退本机。"""
    try:
        root = Path(root); root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write-probe"
        probe.write_text("ok", encoding="utf-8"); probe.unlink()
        return True
    except OSError:
        return False


def local_data_dir():
    """本机数据目录（Windows 为 AppData 下 MultiLineAgent）。"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "MultiLineAgent"
    import sys
    if sys.platform.startswith("win"):
        return Path.home() / "AppData" / "Roaming" / "MultiLineAgent"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MultiLineAgent"
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "multi-line-agent"


def ensure_default_portable(portable_root, local_root=None):
    """默认便携：数据自动进软件文件夹，旧本机数据自动复制进来。

    返回 (data_root, kb_root, status)。开关关/文件夹不可写时回退本机。
    复制合并、不覆盖已有、原数据保留；已有软件文件夹数据时直接用，
    不与本机数据合并，避免重复吸收/冲突。
    """
    root = Path(portable_root)
    local = Path(local_root) if local_root else local_data_dir()
    status = {"follow_software": follow_software(root), "writable": False,
              "copied_files": 0, "skipped_files": 0, "message": ""}
    if not status["follow_software"]:
        status["message"] = "数据存在这台电脑"
        return local, local / "knowledge", status
    if not folder_writable(root):
        status["message"] = "软件文件夹不可写，数据暂时存在这台电脑"
        return local, local / "knowledge", status
    status["writable"] = True
    data, kb = root / "data", root / "knowledge"
    data.mkdir(parents=True, exist_ok=True); kb.mkdir(parents=True, exist_ok=True)
    has_data = (data / "global.db").is_file()
    has_kb = (kb / "knowledge.db").is_file()
    copied = skipped = 0
    if not has_data and (local / "global.db").is_file():
        c, s = _copy_merge_selective(local, data, _SKIP_DATA_DIRS | {"knowledge"})
        copied += c; skipped += s
    if not has_kb and (local / "knowledge" / "knowledge.db").is_file():
        c, s = _copy_merge_selective(local / "knowledge", kb, set())
        copied += c; skipped += s
    if not (root / PORTABLE_MARKER).exists():
        (root / PORTABLE_MARKER).write_text(
            "数据随软件走：数据在 data/、知识库在 knowledge/，"
            "整文件夹拷到移动硬盘即可换电脑使用，无需重新吸收。\n",
            encoding="utf-8")
    status.update(copied_files=copied, skipped_files=skipped,
                  message=("已自动把本机旧数据复制进软件文件夹，原数据保留"
                           if copied else "数据随软件走：软件文件夹"))
    return data, kb, status


def detect_sibling_portable(portable_root):
    """找同级旧便携文件夹（新版解压到新文件夹的常见升级方式）。"""
    root = Path(portable_root)
    parent = root.parent
    if not parent.is_dir():
        return []
    candidates = []
    try:
        children = list(parent.iterdir())
    except OSError:
        return []
    for child in children:
        if child == root or not child.is_dir() or child.is_symlink():
            continue
        if _portable_candidate(child):
            try:
                mtime = (child / "data" / "global.db").stat().st_mtime
            except OSError:
                mtime = 0
            candidates.append({"path": str(child), "mtime": mtime})
    return sorted(candidates, key=lambda x: x["mtime"], reverse=True)


def adopt_portable_data_if_needed(current_data_root, portable_root):
    """新文件夹/覆盖升级时接管已有 data/knowledge。

    返回 (实际 data_root, knowledge_root_or_None, adoption_status)。
    - 当前软件文件夹已有 data/global.db 或 knowledge/knowledge.db
      但缺便携标记：自动补标记并使用它们（用户把旧 data/knowledge
      拷进新版文件夹的情况）。
    - 当前为空且同级有旧便携版：复制合并旧 data/knowledge 到
      当前文件夹并补标记。当前已有真实数据时不合并。
    """
    current = Path(current_data_root)
    status = {"adopted": False, "detected_old_folder": "",
              "copied_files": 0, "skipped_files": 0, "message": ""}
    if not portable_root:
        return current, None, status
    root = Path(portable_root)
    portable_data = root / "data"
    portable_kb = root / "knowledge"
    marker = root / PORTABLE_MARKER
    has_local_portable = (
        (portable_data / "global.db").is_file()
        or (portable_kb / "knowledge.db").is_file())
    if has_local_portable:
        if not marker.exists():
            root.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                "本文件存在时，软件数据存放在同目录 data/、知识库存放在 "
                "knowledge/。升级时保留这两个文件夹即可无缝衔接，"
                "无需重新吸收。\n", encoding="utf-8")
            status.update(
                adopted=True,
                message="检测到软件文件夹内已有 data/knowledge，"
                        "已自动按便携模式接管，无需重新吸收")
        return portable_data, portable_kb, status

    candidates = detect_sibling_portable(root)
    if not candidates:
        return current, None, status
    status["detected_old_folder"] = candidates[0]["path"]
    current_kb = Path(os.environ.get("MLA_KNOWLEDGE_DIR") or current / "knowledge")
    if data_has_meaningful_content(current, current_kb):
        status["message"] = (
            "检测到同级旧便携文件夹，但当前数据目录已有业务线/知识库，"
            "为避免覆盖未自动合并；如需迁移请先备份再手动处理")
        return current, None, status
    old = Path(candidates[0]["path"])
    c1, s1 = _copy_merge_selective(old / "data", portable_data,
                                   _SKIP_DATA_DIRS)
    c2, s2 = _copy_merge_selective(old / "knowledge", portable_kb, set())
    root.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        "本文件存在时，软件数据存放在同目录 data/、知识库存放在 "
        "knowledge/。升级时保留这两个文件夹即可无缝衔接，"
        "无需重新吸收。\n", encoding="utf-8")
    status.update(
        adopted=True, copied_files=c1 + c2, skipped_files=s1 + s2,
        message=f"检测到同级旧便携文件夹，已自动接管旧数据与知识库"
                f"（复制 {c1 + c2} 个文件），无需重新吸收")
    return portable_data, portable_kb, status


def public_upgrade_status(status):
    """给界面/API 的升级状态（不含 Key，路径仅本机界面显示）。"""
    if not status:
        return {"current_version": VERSION, "version_label": VERSION_LABEL,
                "migrated_this_start": False, "show_progress": False,
                "percent": 100, "steps": [], "message": "数据已是当前版本"}
    return dict(status)
