"""全局库 + 每线独立目录与 SQLite；线 CRUD/复制/启停；配置读写；导出/导入/全量备份。

隔离与安全原则：
- 全局库只存线注册表、审批单、共享授权记录；每线独立目录 + 独立 SQLite。
- api_key 只存在于线目录 config.json（原子写、权限 600）；接口只回 masked；
  导出/备份不含明文；克隆不复制 Key 与 verified。
- 数据目录默认在用户数据目录（Windows %APPDATA%/MultiLineAgent、
  macOS ~/Library/Application Support/MultiLineAgent、
  Linux $XDG_DATA_HOME/multi-line-agent 或 ~/.local/share/multi-line-agent），
  可用 --data-dir / MLA_DATA_DIR 覆盖。目录 700、DB/config 600（Windows 尽力）。
- 预算必须为有限正数（默认 20 元/天）；0 不是不限额，明确报错。
- 验收标准 acceptance 与权限开关 permissions 真实落库；删除审批不可关闭，
  关闭跨线/外发审批需经 permission_change 审批（见 approvals/server）。
"""
from __future__ import annotations

import json
import math
import os
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from . import charter as charter_mod
from . import knowledge as knowledge_mod
from . import security as security_mod
from . import upgrade as upgrade_mod
from . import sandbox as sandbox_mod
from . import tasks as tasks_mod
from .errors import ConflictError, ValidationError
from .version import VERSION, VERSION_LABEL

TEMPLATES = ("blank", "invoice_ocr", "ecommerce_content", "research_report")
LINE_STATUSES = ("running", "stopped")
DEFAULT_BUDGET_DAILY_CNY = 20.0
MAX_BUDGET_DAILY_CNY = 100000.0
VERIFIED_TTL = timedelta(hours=24)
# 数据库 schema 版本（PRAGMA user_version）：结构变更时递增；
# 启动检测到旧应用/旧 schema 时，先整批备份再增量迁移，失败回滚。
SCHEMA_VERSION = upgrade_mod.GLOBAL_SCHEMA_VERSION
LINE_SCHEMA_VERSION = upgrade_mod.LINE_SCHEMA_VERSION

# v1.7.0 启动迁移单例锁：同一数据目录同一时刻只允许一个迁移执行
# （进程内按 root 锁 + 跨进程 lockfile）。旧版 deadline worker、
# 延期重试、finish 线程与热升级重启后端可并发跑 _run_upgrade，
# 整批备份/回滚互相踩踏是 database is locked 与半迁移的来源。
_migration_locks = {}
_migration_locks_guard = threading.Lock()
_wal_ready_paths = set()
_line_schema_ready = set()


def _migration_lock_for(root):
    key = str(Path(root).resolve())
    with _migration_locks_guard:
        return _migration_locks.setdefault(key, threading.Lock())


PERMISSION_DEFAULTS = {
    "allow_web_search": True,
    "allow_file_write": True,
    "allow_code_exec": True,
    "allow_cross_line_request": True,
    "allow_external_request": True,
    "require_approval_cross_line": True,
    "require_approval_external": True,
    "require_approval_delete": True,  # 锁定：不可关闭
}
# 关闭这些审批开关本身需要审批确认
APPROVAL_SWITCHES = ("require_approval_cross_line", "require_approval_external")

_GLOBAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS lines(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, goal TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'stopped', template TEXT NOT NULL DEFAULT 'blank',
  budget_daily_cny REAL NOT NULL DEFAULT 20,
  model_base_url TEXT DEFAULT '', model_name TEXT DEFAULT '',
  model_verified INTEGER NOT NULL DEFAULT 0, model_verified_at TEXT DEFAULT '',
  stop_reason TEXT DEFAULT '', created_at TEXT NOT NULL,
  acceptance TEXT DEFAULT '', permissions TEXT DEFAULT '{}',
  is_example INTEGER NOT NULL DEFAULT 0, example_key TEXT DEFAULT '',
  charter TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS approvals(
  id TEXT PRIMARY KEY, type TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  payload TEXT NOT NULL DEFAULT '{}', result TEXT DEFAULT '',
  created_at TEXT NOT NULL, decided_at TEXT DEFAULT '', summary TEXT DEFAULT '',
  dedupe_key TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS shares(
  id TEXT PRIMARY KEY, from_line TEXT NOT NULL, to_line TEXT NOT NULL,
  source_path TEXT NOT NULL, shared_path TEXT DEFAULT '',
  approval_id TEXT DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cross_links(
  from_line TEXT NOT NULL, to_line TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(from_line,to_line));
CREATE TABLE IF NOT EXISTS global_settings(
  key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS upgrade_history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, from_version TEXT DEFAULT '',
  to_version TEXT NOT NULL, backup_path TEXT DEFAULT '',
  detail TEXT DEFAULT '', created_at TEXT NOT NULL);
"""

_LINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS roles(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, responsibility TEXT DEFAULT '',
  inputs TEXT DEFAULT '', outputs TEXT DEFAULT '', acceptance TEXT DEFAULT '',
  sort INTEGER DEFAULT 0, role TEXT DEFAULT '', prompt TEXT DEFAULT '',
  deliverable TEXT DEFAULT '', avatar TEXT DEFAULT '',
  scope_out TEXT DEFAULT '', tools TEXT DEFAULT '',
  reports_to TEXT DEFAULT '', boundary TEXT DEFAULT '',
  capability TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, title TEXT NOT NULL, goal TEXT DEFAULT '',
  assignee_role TEXT DEFAULT '', input TEXT DEFAULT '', acceptance TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending', summary TEXT DEFAULT '',
  review_comment TEXT DEFAULT '', error TEXT DEFAULT '',
  artifacts TEXT DEFAULT '[]', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  receipt_type TEXT DEFAULT '', receipt_manual INTEGER NOT NULL DEFAULT 0,
  review_history TEXT DEFAULT '[]', priority TEXT DEFAULT 'normal',
  deliverable TEXT DEFAULT '', quality TEXT DEFAULT '',
  heartbeat_at TEXT DEFAULT '', model_dispatch TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS costs(
  id TEXT PRIMARY KEY, amount_cny REAL, description TEXT DEFAULT '',
  task_id TEXT DEFAULT '', date TEXT NOT NULL, created_at TEXT NOT NULL,
  cost_known INTEGER NOT NULL DEFAULT 1, usage_json TEXT DEFAULT '',
  model TEXT DEFAULT '', entry_kind TEXT DEFAULT 'actual');
CREATE TABLE IF NOT EXISTS learning_samples(
  id TEXT PRIMARY KEY, event TEXT NOT NULL, category TEXT DEFAULT '',
  role TEXT DEFAULT '', task_id TEXT DEFAULT '', title TEXT DEFAULT '',
  detail TEXT DEFAULT '', correction TEXT DEFAULT '',
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learning_rules(
  id TEXT PRIMARY KEY, role TEXT DEFAULT '', rule TEXT NOT NULL,
  source_sample TEXT DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
  version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learning_adjustments(
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, size TEXT NOT NULL DEFAULT 'small',
  title TEXT NOT NULL, detail TEXT DEFAULT '', payload TEXT DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL,
  decided_at TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, action TEXT NOT NULL,
  input_summary TEXT DEFAULT '', artifacts TEXT DEFAULT '[]',
  cost_cny REAL DEFAULT 0, duration_ms INTEGER DEFAULT 0, detail TEXT DEFAULT '');
"""

# 旧库迁移：缺列则补
_GLOBAL_MIGRATIONS = {
    "lines": {"acceptance": "TEXT DEFAULT ''", "permissions": "TEXT DEFAULT '{}'",
              "is_example": "INTEGER NOT NULL DEFAULT 0",
              "example_key": "TEXT DEFAULT ''",
              "charter": "TEXT DEFAULT ''"},
    "approvals": {"summary": "TEXT DEFAULT ''",
                  "dedupe_key": "TEXT DEFAULT ''"},
}
_LINE_MIGRATIONS = {
    "roles": {"role": "TEXT DEFAULT ''", "prompt": "TEXT DEFAULT ''",
              "deliverable": "TEXT DEFAULT ''", "avatar": "TEXT DEFAULT ''",
              "scope_out": "TEXT DEFAULT ''", "tools": "TEXT DEFAULT ''",
              "reports_to": "TEXT DEFAULT ''", "boundary": "TEXT DEFAULT ''",
              "capability": "TEXT DEFAULT ''"},
    "tasks": {"receipt_type": "TEXT DEFAULT ''",
              "receipt_manual": "INTEGER NOT NULL DEFAULT 0",
              "review_history": "TEXT DEFAULT '[]'",
              "priority": "TEXT DEFAULT 'normal'",
              "deliverable": "TEXT DEFAULT ''",
              "quality": "TEXT DEFAULT ''",
              "heartbeat_at": "TEXT DEFAULT ''",
              "model_dispatch": "TEXT DEFAULT ''"},
    "costs": {"cost_known": "INTEGER NOT NULL DEFAULT 1",
              "usage_json": "TEXT DEFAULT ''", "model": "TEXT DEFAULT ''",
              "entry_kind": "TEXT DEFAULT 'actual'"},
}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _ensure_columns(conn, migrations):
    for table, cols in migrations.items():
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, decl in cols.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def _chmod(path, mode):
    try:
        os.chmod(str(path), mode)
    except OSError:
        pass  # Windows 等平台尽力而为


def _mkdir_private(path):
    Path(path).mkdir(parents=True, exist_ok=True)
    _chmod(path, 0o700)


def mask_key(key):
    """api_key 掩码：只露首尾各 2 位，绝不回显明文。"""
    if not key:
        return ""
    key = str(key)
    if len(key) <= 6:
        return "****"
    return f"{key[:2]}****{key[-2:]}"


def default_data_dir():
    env = os.environ.get("MLA_DATA_DIR")
    if env:
        return Path(env)
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "MultiLineAgent"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MultiLineAgent"
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "multi-line-agent"


# ---------- 输入校验 ----------

def require_str(value, field, max_len=2000, allow_empty=True):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    if len(value) > max_len:
        raise ValidationError(f"{field} 过长（最多 {max_len} 字）")
    if not allow_empty and not value.strip():
        raise ValidationError(f"{field} 不能为空")
    return value


def validate_budget(value):
    """预算：有限正数。0/负数/NaN/Inf/非数字明确报错，0 不是不限额。"""
    if isinstance(value, bool) or value is None:
        raise ValidationError("每日预算必须是数字（元/天）")
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            raise ValidationError("每日预算必须是数字（元/天）") from None
    if not isinstance(value, (int, float)):
        raise ValidationError("每日预算必须是数字（元/天）")
    budget = float(value)
    if not math.isfinite(budget):
        raise ValidationError("每日预算必须是有限数字，不能是无穷大或 NaN")
    if budget == 0:
        raise ValidationError(
            "每日预算不能为 0：0 不是不限额。如需禁止执行请停止该线；"
            "如需不限额请设置一个足够大的预算并知悉风险")
    if budget < 0:
        raise ValidationError("每日预算不能为负数")
    if budget > MAX_BUDGET_DAILY_CNY:
        raise ValidationError(
            f"每日预算过大（上限 {MAX_BUDGET_DAILY_CNY:.0f} 元/天），请确认后分线设置")
    return budget


def validate_permissions(value, base=None):
    """校验并合并权限开关。未知键/非布尔报错，杜绝假设置。"""
    perms = dict(PERMISSION_DEFAULTS)
    if base:
        perms.update({k: bool(v) for k, v in base.items()
                      if k in PERMISSION_DEFAULTS})
    if value is None:
        return perms
    if not isinstance(value, dict):
        raise ValidationError("permissions 必须是对象")
    for k, v in value.items():
        if k not in PERMISSION_DEFAULTS:
            raise ValidationError(f"未知权限开关：{k}")
        if not isinstance(v, bool):
            raise ValidationError(f"权限开关 {k} 必须是 true/false")
        perms[k] = v
    perms["require_approval_delete"] = True  # 删除审批锁定不可关闭
    return perms


def verified_is_fresh(row):
    """verified 结论 24 小时过期：过期视为未验证，需重新检测。"""
    if not row.get("model_verified"):
        return False
    raw = row.get("model_verified_at") or ""
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return False
    return datetime.now() - ts <= VERIFIED_TTL


class _Conn(sqlite3.Connection):
    """with 退出时提交/回滚并真正关闭连接（默认实现不关闭）。"""

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


class Store:
    def __init__(self, root=None, progress=None):
        self._progress = progress or (lambda stage, detail="": None)
        self._progress("locating_data", "正在定位数据与知识库目录")
        requested_root = Path(root) if root else default_data_dir()
        self.adoption_status = {
            "adopted": False, "detected_old_folder": "",
            "copied_files": 0, "skipped_files": 0, "message": ""}
        portable_env = os.environ.get("MLA_PORTABLE_ROOT")
        portable_root = Path(portable_env) if portable_env else None
        self.storage_status_info = {}
        # 默认便携（v1.5.3）：软件文件夹可写且开关开（默认开）时，
        # 数据自动存软件文件夹 data/knowledge，旧本机数据自动复制
        # 进来，无需点迁移。显式 --data-dir 指定别处时不擅自改位置。
        # 未显式指定数据目录时以 default_data_dir 为本机位置；
        # 启动器已指向软件文件夹时本机位置按系统目录推导。
        default_local = (upgrade_mod.local_data_dir()
                         if os.environ.get("MLA_DATA_DIR")
                         else default_data_dir())
        standard = bool(portable_root) and requested_root in (
            portable_root / "data", default_local, default_data_dir())
        if standard and upgrade_mod.follow_software(portable_root) \
                and upgrade_mod.folder_writable(portable_root):
            # 先接管软件文件夹/同级旧版已有数据，再考虑复制本机旧数据，
            # 避免本机空数据抢占导致旧知识库被误判丢失。
            # 本机已有真实数据时以本机为准复制进来，不让同级旧版抢占
            local_has = upgrade_mod.data_has_meaningful_content(
                default_local, default_local / "knowledge")
            portable_has = (portable_root / "data" / "global.db").is_file() \
                or (portable_root / "knowledge" / "knowledge.db").is_file()
            if local_has and not portable_has:
                adopted_root, adopted_kb = portable_root / "data", None
            else:
                adopted_root, adopted_kb, self.adoption_status = \
                    upgrade_mod.adopt_portable_data_if_needed(
                        portable_root / "data", portable_root)
            if self.adoption_status.get("adopted") or \
                    (portable_root / "data" / "global.db").is_file():
                self.root = adopted_root
                os.environ["MLA_KNOWLEDGE_DIR"] = str(
                    adopted_kb or portable_root / "knowledge")
                self.storage_status_info = {
                    "follow_software": True, "writable": True,
                    "message": "数据随软件走：软件文件夹"}
            else:
                data_root, kb_root, self.storage_status_info = \
                    upgrade_mod.ensure_default_portable(portable_root, default_local)
                self.root = data_root
                os.environ["MLA_KNOWLEDGE_DIR"] = str(kb_root)
        elif standard:
            data_root, kb_root, self.storage_status_info = \
                upgrade_mod.ensure_default_portable(portable_root, default_local)
            self.root = data_root
            os.environ["MLA_KNOWLEDGE_DIR"] = str(kb_root)
        else:
            self.root = requested_root
        self.portable_root = portable_root
        self.lines_dir = self.root / "lines"
        _mkdir_private(self.root)
        _mkdir_private(self.lines_dir)
        self.global_db = self.root / "global.db"
        self.schema_backup = None
        self._progress("upgrade", "正在检查数据库版本与锁状态（最多 5 秒，超时先打开界面）")
        self.upgrade_status = self._run_upgrade_deadline()
        self._progress("recovery", "正在恢复上次未完成状态")
        # 迁移延期时旧结构可能缺列，恢复也延期到锁释放后，避免
        # 后端因 no such column 永远不就绪。
        self.startup_recovery = ({"deferred": True}
                                 if self.upgrade_status.get("deferred")
                                 else self._recover_startup())
        self._progress("ready", "数据初始化完成")
        if self.upgrade_status.get("deferred") and not self.upgrade_status.get("probe_timeout"):
            # v1.6.5：后端先就绪，迁移后台延期重试，不堵启动窗口
            threading.Thread(target=self._deferred_upgrade_retry,
                             daemon=True, name="upgrade-retry").start()

    @property
    def knowledge_root(self):
        env = os.environ.get("MLA_KNOWLEDGE_DIR")
        return Path(env) if env else self.root / "knowledge"

    @property
    def storage_mode(self):
        # 与知识库 storage_status 同口径：按实际路径判定，
        # MLA_PORTABLE_ROOT 存在不等于已迁移。
        if not self.portable_root:
            return "appdata"
        def _same(a, b):
            try:
                return Path(a).resolve() == Path(b).resolve()
            except OSError:
                return Path(a) == Path(b)
        data_in = _same(self.root, self.portable_root / "data")
        kb_in = _same(self.knowledge_root,
                      self.portable_root / "knowledge")
        if data_in and kb_in:
            return "portable"
        if data_in or kb_in:
            return "mixed"
        return "appdata"

    def _previous_app_version(self, state):
        version = str(state.get("last_seen_version") or "")
        if version:
            return version
        info = upgrade_mod.inspect_db(self.global_db, "global_settings")
        if not info["has_marker"]:
            return ""
        try:
            conn = sqlite3.connect(
                f"file:{self.global_db}?mode=ro", uri=True, timeout=1)
            try:
                row = conn.execute(
                    "SELECT value FROM global_settings WHERE key='upgrade'"
                ).fetchone()
            finally:
                conn.close()
            data = json.loads(row[0]) if row else {}
            if isinstance(data, dict):
                return str(data.get("current_version")
                           or data.get("to_version") or "")
        except (sqlite3.Error, ValueError, TypeError):
            return ""
        return ""

    @staticmethod
    def _version_tuple(version):
        try:
            return tuple(int(p) for p in str(version).split("."))
        except ValueError:
            return ()

    def _line_db_paths(self):
        if not self.lines_dir.is_dir():
            return []
        return sorted(p for p in self.lines_dir.glob("*/line.db")
                      if p.is_file())

    def _data_counts(self, cached=None):
        counts = {"lines": 0, "tasks": 0, "knowledge_docs": 0,
                  "knowledge_chunks": int((cached or {}).get("knowledge_chunks") or 0), "saved_keys": 0}
        if upgrade_mod.inspect_db_fast(self.global_db, "lines")["has_marker"]:
            try:
                conn = sqlite3.connect(
                    f"file:{self.global_db}?mode=ro", uri=True, timeout=0.3)
                try:
                    counts["lines"] = conn.execute(
                        "SELECT COUNT(*) FROM lines").fetchone()[0]
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        for path in self._line_db_paths():
            if upgrade_mod.inspect_db_fast(path, "tasks")["has_marker"]:
                try:
                    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
                    try:
                        counts["tasks"] += conn.execute(
                            "SELECT COUNT(*) FROM tasks").fetchone()[0]
                    finally:
                        conn.close()
                except sqlite3.Error:
                    pass
        kb_db = self.knowledge_root / "knowledge.db"
        if upgrade_mod.inspect_db_fast(kb_db, "docs")["has_marker"]:
            try:
                conn = sqlite3.connect(f"file:{kb_db}?mode=ro", uri=True, timeout=1)
                try:
                    counts["knowledge_docs"] = conn.execute(
                        "SELECT COUNT(*) FROM docs").fetchone()[0]
                    # v1.6.7：绝不在启动时 COUNT chunks（数万分段+
                    # 移动硬盘会拖数十秒），沿用上次记录值
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        for cfg in list(self.lines_dir.glob("*/config.json")) + \
                [self.root / "model_pool.json"]:
            data = upgrade_mod.read_json(cfg, {}) or {}
            stack = [data]
            while stack:
                item = stack.pop()
                if isinstance(item, dict):
                    for key, value in item.items():
                        if key in ("api_key", "key") and value:
                            counts["saved_keys"] += 1
                        elif isinstance(value, (dict, list)):
                            stack.append(value)
                elif isinstance(item, list):
                    stack.extend(item)
        return counts

    def _backup_entries(self):
        entries = [{"kind": "global_db", "source": self.global_db,
                    "backup_rel": "global.db"}]
        for path in self._line_db_paths():
            line_id = path.parent.name
            entries.append({
                "kind": "line_db", "line_id": line_id, "source": path,
                "backup_rel": f"lines/{line_id}/line.db"})
            cfg = path.parent / "config.json"
            if cfg.is_file():
                entries.append({
                    "kind": "line_config", "line_id": line_id,
                    "source": cfg,
                    "backup_rel": f"lines/{line_id}/config.json"})
        kb_db = self.knowledge_root / "knowledge.db"
        if kb_db.is_file():
            entries.append({
                "kind": "knowledge_db", "source": kb_db,
                "backup_rel": "knowledge/knowledge.db"})
        for name, kind in (("model_pool.json", "model_pool"),
                           (upgrade_mod.STATE_FILE, "upgrade_state")):
            path = self.root / name
            if path.is_file():
                entries.append({"kind": kind, "source": path,
                                "backup_rel": name})
        return entries

    def _apply_global_migration(self, from_version, backup_path, detail):
        with self.connect_global() as conn:
            conn.executescript(_GLOBAL_SCHEMA)
            _ensure_columns(conn, _GLOBAL_MIGRATIONS)
            try:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_approvals_dedupe "
                    "ON approvals(dedupe_key) WHERE dedupe_key<>'' "
                    "AND status IN ('pending','processing','failed')")
            except sqlite3.Error:
                pass
            try:
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_lines_example_key "
                    "ON lines(example_key) WHERE example_key<>''")
            except sqlite3.Error:
                pass
            if detail:
                conn.execute(
                    "INSERT INTO upgrade_history"
                    "(from_version,to_version,backup_path,detail,created_at) "
                    "VALUES(?,?,?,?,?)",
                    (from_version or "legacy-unrecorded", VERSION,
                     backup_path or "", detail, _now()))
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.commit()

    def _apply_line_migration(self, path):
        conn = self._connect(path)
        try:
            conn.executescript(_LINE_SCHEMA)
            _ensure_columns(conn, _LINE_MIGRATIONS)
            conn.execute(f"PRAGMA user_version={LINE_SCHEMA_VERSION}")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _is_db_locked(error):
        return "locked" in str(error).lower() or "busy" in str(error).lower()

    def _wait_db_writable(self, paths, attempts=None, delay=None):
        if attempts is None:
            attempts = int(os.environ.get(
                "MLA_UPGRADE_LOCK_ATTEMPTS", "2"))
        if delay is None:
            delay = float(os.environ.get("MLA_UPGRADE_LOCK_DELAY", "1"))
        """迁移前探写锁：残留旧后端吸收写库时等待其释放（busy_timeout
        快速探锁（默认约数秒）后延期后台重试，避免堵住启动窗口
        中止启动。返回仍被锁的路径列表（空=可写）。"""
        locked = []
        for path in paths:
            if not Path(path).is_file() or Path(path).stat().st_size == 0:
                continue
            for attempt in range(attempts):
                try:
                    conn = sqlite3.connect(str(path), timeout=0.5 if attempts <= 2 else 5)
                    try:
                        conn.execute("PRAGMA busy_timeout=%d" % (500 if attempts <= 2 else 5000))
                        # v1.6.7：探锁绝不 journal_mode=WAL（会触发
                        # 大 WAL checkpoint/恢复，移动硬盘上卡数十秒）
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute("ROLLBACK")
                    finally:
                        conn.close()
                    break
                except sqlite3.OperationalError as e:
                    if not self._is_db_locked(e):
                        break
                    if attempt == attempts - 1:
                        locked.append(str(path))
                    else:
                        time.sleep(delay)
        return locked

    def _run_upgrade_deadline(self):
        """v1.6.7：upgrade 探查/迁移硬截止 5 秒，超时延期先打开界面。

        独占锁/大 WAL/移动硬盘慢盘任一环节卡住都不能堵启动页；
        后台线程继续，完成后更新状态并补恢复，界面横幅白话提示。
        """
        try:
            deadline = float(os.environ.get("MLA_UPGRADE_DEADLINE_SECONDS", "5"))
        except ValueError:
            deadline = 5
        result = {}
        def worker():
            try:
                result["status"] = self._run_upgrade()
            except Exception as e:  # noqa: BLE001 后台如实记录
                result["error"] = e
        thread = threading.Thread(target=worker, daemon=True, name="upgrade-probe")
        thread.start()
        thread.join(max(0.1, deadline))
        if not thread.is_alive():
            if "error" in result:
                raise result["error"]
            return result.get("status") or {}
        wal = []
        for path in [self.global_db, self.knowledge_root / "knowledge.db"]:
            info = upgrade_mod.inspect_db_fast(path)
            if info["wal_size"] or info["shm_size"]:
                wal.append({"path": str(path), "wal_size": info["wal_size"],
                            "shm_size": info["shm_size"]})
        def finish():
            thread.join()
            if "status" in result:
                self.upgrade_status = result["status"]
                if not result["status"].get("deferred"):
                    try:
                        self.startup_recovery = self._recover_startup()
                    except Exception:
                        pass
                    return
            else:
                self.upgrade_status = {**self.upgrade_status,
                    "message": f"后台升级检查失败：{result.get('error')}，数据未丢失，可点一键修复后重开。"}
            self._deferred_upgrade_retry()
        threading.Thread(target=finish, daemon=True, name="upgrade-finish").start()
        return {
            "current_version": VERSION, "version_label": VERSION_LABEL,
            "from_version": "", "to_version": VERSION,
            "fresh_install": False, "migrated_this_start": False,
            "show_progress": True, "deferred": True, "probe_timeout": True,
            "locked_paths": [], "wal_files": wal, "percent": 50,
            "steps": [], "backup_path": "", "retained_backups": [],
            "storage_mode": self.storage_mode, "data_dir": str(self.root),
            "knowledge_dir": str(self.knowledge_root),
            "adoption": self.adoption_status,
            "knowledge": {"docs": 0, "chunks": 0,
                          "index_action": "索引沿用，检查延期，未重新吸收",
                          "reabsorbed": False},
            "counts_before": {}, "counts_after": {}, "reabsorbed": False,
            "message": ("数据库检查超过 5 秒（可能被残留进程占用或移动硬盘大库/WAL 恢复慢），"
                        "已延期后台处理，先正常打开界面，数据没有丢失。"
                        "若长时间未完成，关闭软件后运行一键修复清理残留锁再打开。"),
            "completed_at": _now(),
        }

    def _deferred_upgrade_retry(self):
        """迁移延期后台重试：锁释放后自动完成，不用重开软件。"""
        try:
            interval = float(os.environ.get(
                "MLA_UPGRADE_RETRY_SECONDS", "30"))
        except ValueError:
            interval = 30
        for _ in range(40):
            time.sleep(max(1, interval))
            try:
                status = self._run_upgrade()
            except Exception:
                continue
            self.upgrade_status = status
            if not status.get("deferred"):
                try:
                    self.startup_recovery = self._recover_startup()
                except Exception:
                    pass
                return

    def _run_upgrade(self):
        """迁移单例入口：同目录并发调用排队串行，绝不并行迁移。"""
        lock = _migration_lock_for(self.root)
        if not lock.acquire(timeout=120):
            return {"deferred": True, "probe_timeout": True,
                    "current_version": VERSION,
                    "version_label": VERSION_LABEL,
                    "message": "已有迁移正在进行，本次延期，"
                               "完成后自动衔接，数据没有丢失。",
                    "locked_paths": [], "wal_files": [], "steps": [],
                    "knowledge": {"docs": 0, "chunks": 0,
                                  "reabsorbed": False},
                    "counts_before": {}, "counts_after": {},
                    "reabsorbed": False}
        try:
            return self._run_upgrade_locked()
        finally:
            lock.release()

    def _run_upgrade_locked(self):
        """启动升级保障：识别旧版→整批备份→增量迁移→校验/回滚。

        v1.6.4：数据库被残留旧进程锁住时先等待重试；结构已是最新
        时迁移可延期（不中止启动，界面白话提示，关掉残留进程后
        重开自动完成）；结构确需迁移时白话报错指引结束 pythonw
        或一键修复，绝不只抛 database is locked。"""
        state_before = upgrade_mod.read_upgrade_state(self.root)
        previous_version = self._previous_app_version(state_before)
        global_info = upgrade_mod.inspect_db_fast(self.global_db, "lines")
        line_infos = [(p, upgrade_mod.inspect_db_fast(p, "tasks"))
                      for p in self._line_db_paths()]
        kb_db = self.knowledge_root / "knowledge.db"
        kb_info = upgrade_mod.inspect_db_fast(kb_db, "docs")
        existing = bool(
            global_info["has_tables"]
            or any(info["has_tables"] for _p, info in line_infos)
            or kb_info["has_tables"]
            or (self.root / "model_pool.json").is_file()
            or list(self.lines_dir.glob("*/config.json")))
        schema_old = bool(
            (global_info["has_tables"]
             and global_info["user_version"] < SCHEMA_VERSION)
            or any(info["has_tables"]
                   and info["user_version"] < LINE_SCHEMA_VERSION
                   for _p, info in line_infos)
            or (kb_info["has_tables"]
                and kb_info["user_version"]
                < upgrade_mod.KNOWLEDGE_SCHEMA_VERSION))
        future_schema = bool(
            global_info["user_version"] > SCHEMA_VERSION
            or any(info["user_version"] > LINE_SCHEMA_VERSION
                   for _p, info in line_infos)
            or kb_info["user_version"]
            > upgrade_mod.KNOWLEDGE_SCHEMA_VERSION)
        if future_schema:
            raise RuntimeError(
                "检测到数据由更新版本软件创建，当前旧版拒绝打开以防"
                "损坏数据。请使用新版软件，或从升级前备份恢复。")
        if previous_version and self._version_tuple(previous_version) \
                > self._version_tuple(VERSION):
            raise RuntimeError(
                f"检测到数据来自更新版本 v{previous_version}，当前 "
                f"{VERSION_LABEL} 拒绝降级打开以防损坏数据。")
        version_changed = bool(existing and previous_version != VERSION)
        adopted = bool(self.adoption_status.get("adopted"))
        needs_backup = bool(existing and (version_changed or schema_old
                                          or adopted))
        counts_before = self._data_counts((state_before.get("last_upgrade") or {}).get("counts_after"))
        steps = [
            {"id": "detect", "label": "识别旧版本数据", "status": "done",
             "detail": (f"旧版本 {('v' + previous_version) if previous_version else '未记录版本'}"
                        if existing else "未检测到旧数据")},
            {"id": "backup", "label": "迁移前自动备份",
             "status": "pending", "detail": ""},
            {"id": "global", "label": "业务线与设置迁移",
             "status": "pending", "detail": ""},
            {"id": "lines", "label": "任务与岗位迁移",
             "status": "pending", "detail": ""},
            {"id": "knowledge", "label": "知识库索引衔接",
             "status": "pending", "detail": "不重新吸收"},
            {"id": "verify", "label": "完整性校验",
             "status": "pending", "detail": ""},
        ]

        def mark(step_id, detail=""):
            for step in steps:
                if step["id"] == step_id:
                    step["status"] = "done"
                    if detail:
                        step["detail"] = detail

        # 迁移前探锁：等残留旧后端（吸收/任务写库）释放
        locked_paths = self._wait_db_writable(
            [self.global_db] + [p for p, _i in line_infos] + [kb_db])
        if locked_paths:
            # 结构已最新，仅版本记录/索引衔接待补：延期不中止启动
            for step in steps:
                if step["status"] == "pending":
                    step["status"] = "deferred"
                    step["detail"] = "数据库被占用，已延期"
            return {
                "current_version": VERSION, "version_label": VERSION_LABEL,
                "from_version": previous_version,
                "from_version_label": (f"v{previous_version}"
                                       if previous_version else "旧版本（未记录）"),
                "to_version": VERSION, "fresh_install": not existing,
                "migrated_this_start": False, "show_progress": True,
                "deferred": True, "schema_old": schema_old,
                "locked_paths": locked_paths,
                "percent": 50, "steps": steps, "backup_path": "",
                "retained_backups": [], "storage_mode": self.storage_mode,
                "data_dir": str(self.root),
                "knowledge_dir": str(self.knowledge_root),
                "adoption": self.adoption_status,
                "knowledge": {"docs": counts_before["knowledge_docs"],
                              "chunks": counts_before["knowledge_chunks"],
                              "index_action": "索引沿用，迁移延期，未重新吸收",
                              "reabsorbed": False},
                "counts_before": counts_before,
                "counts_after": counts_before, "reabsorbed": False,
                "message": ("数据库正被上次未退出的进程占用，升级记录"
                            "已延期，本次先正常打开，数据没有丢失。"
                            "请关闭软件后在任务管理器结束残留的 "
                            "pythonw.exe，再重新打开即可自动完成；"
                            "或运行 _internal 里的一键修复。"),
                "completed_at": _now(),
            }
        backup_path = ""
        state_existed = (self.root / upgrade_mod.STATE_FILE).is_file()
        try:
            if needs_backup:
                backup_path = upgrade_mod.create_migration_backup(
                    self.root, self._backup_entries(),
                    from_version=(f"v{previous_version}"
                                  if previous_version else "legacy"),
                    reason="app-upgrade")
                self.schema_backup = backup_path
                mark("backup", f"已备份到 {backup_path}（保留最近 3 份）")
            else:
                mark("backup", "无需迁移备份" if existing else "首次安装")
            detail = ""
            if version_changed or schema_old or adopted:
                detail = (f"{previous_version or 'legacy'} -> {VERSION}；"
                          f"schema_old={schema_old}；adopted={adopted}")
            self._apply_global_migration(
                previous_version, backup_path, detail)
            mark("global", f"schema v{global_info['user_version']} "
                           f"→ v{SCHEMA_VERSION}")
            for path, _info in line_infos:
                self._apply_line_migration(path)
            mark("lines", f"{len(line_infos)} 条线数据库已增量迁移")
            if kb_db.is_file():
                kb_status = knowledge_mod.migrate_knowledge(
                    self.root, backup_already=bool(backup_path),
                    from_version=previous_version)
            else:
                kb_status = {
                    "dir": str(self.knowledge_root), "schema_from": 0,
                    "schema_to": upgrade_mod.KNOWLEDGE_SCHEMA_VERSION,
                    "migrated": False, "backup": "", "docs": 0,
                    "chunks": 0, "fts_rows": 0, "sources": 0,
                    "index_action": "尚无知识库，首次导入时创建",
                    "reabsorbed": False}
            mark("knowledge", kb_status["index_action"])
            counts_after = self._data_counts(counts_before)
            for key in ("lines", "tasks", "knowledge_docs",
                        "knowledge_chunks", "saved_keys"):
                if counts_after[key] < counts_before[key]:
                    raise RuntimeError(
                        f"升级校验发现 {key} 数量减少："
                        f"{counts_before[key]} -> {counts_after[key]}")
            mark("verify", "业务线/任务/知识库/Key 设置数量未减少")
        except Exception as e:
            if backup_path:
                try:
                    upgrade_mod.restore_migration_backup(
                        backup_path, self.root, self.knowledge_root)
                except Exception as restore_error:  # noqa: BLE001
                    raise RuntimeError(
                        f"升级迁移失败且自动回滚失败：{restore_error}。"
                        f"迁移前备份保留在 {backup_path}，请勿删除；"
                        f"原始错误：{e}") from e
                if not state_existed:
                    state_path = self.root / upgrade_mod.STATE_FILE
                    if state_path.exists():
                        state_path.unlink()
                raise RuntimeError(
                    f"升级迁移失败，已自动回滚到迁移前数据，未丢失"
                    f"业务线/任务/知识库/Key 设置。备份：{backup_path}。"
                    f"原因：{e}") from e
            if self._is_db_locked(e):
                raise RuntimeError(
                    "数据库正被上次未退出的进程占用，迁移已中止以保护"
                    "数据。请在任务管理器结束残留的 pythonw.exe，或运行 "
                    "_internal 里的一键修复，再重新打开；数据与知识库"
                    "没有丢失。") from e
            raise RuntimeError(f"数据迁移失败，已中止启动：{e}") from e

        migrated = bool(version_changed or schema_old or adopted)
        retained = []
        backups_root = self.root / "backups"
        if backups_root.is_dir():
            retained = [str(p) for p in sorted(
                backups_root.glob("pre-migration-*")) if p.is_dir()]
        status = {
            "current_version": VERSION, "version_label": VERSION_LABEL,
            "from_version": previous_version,
            "from_version_label": (f"v{previous_version}"
                                   if previous_version
                                   else "旧版本（未记录）"),
            "to_version": VERSION,
            "fresh_install": not existing,
            "migrated_this_start": migrated,
            "show_progress": migrated,
            "percent": 100, "steps": steps,
            "backup_path": backup_path,
            "retained_backups": retained[-3:],
            "storage_mode": self.storage_mode,
            "data_dir": str(self.root),
            "knowledge_dir": str(self.knowledge_root),
            "adoption": self.adoption_status,
            "knowledge": kb_status,
            "counts_before": counts_before,
            "counts_after": counts_after,
            "reabsorbed": False,
            "message": (
                f"已从 {('v' + previous_version) if previous_version else '旧版本'} "
                f"无缝升级到 {VERSION_LABEL}：业务线、任务、Key 设置与"
                "知识库索引已保留，无需重新吸收。"
                if migrated else
                ("首次安装，数据目录已初始化。" if not existing
                 else f"数据已是 {VERSION_LABEL}，无需迁移，"
                      "知识库索引直接沿用。")),
            "completed_at": _now(),
        }
        # 状态文件与全局设置双写：状态文件便于启动前识别，
        # global_settings 便于数据整体复制时仍能识别版本。
        upgrade_mod.write_upgrade_state(self.root, {
            "last_seen_version": VERSION,
            "last_upgrade": status,
            "updated_at": _now(),
        })
        try:
            self._set_global_setting("upgrade", status)
        except sqlite3.Error:
            pass
        return status

    # ---------- 连接 ----------
    def _connect(self, path):
        path = Path(path)
        _mkdir_private(path.parent)
        if not path.exists():
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        conn = sqlite3.connect(str(path), timeout=5, factory=_Conn)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        if str(path) not in _wal_ready_paths:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                _wal_ready_paths.add(str(path))
            except sqlite3.Error:
                pass
        _chmod(path, 0o600)
        for suffix in ("-wal", "-shm"):
            side = Path(str(path) + suffix)
            if side.exists():
                _chmod(side, 0o600)
        return conn

    def connect_global(self):
        return self._connect(self.global_db)

    # ---------- 启动恢复（B9） ----------
    def _recover_startup(self):
        """进程启动时回收上次崩溃/断电留下的中间状态，如实标注：

        - processing 审批 → failed（可重试批准或拒绝，不卡死）；
        - running 智能体任务心跳超时 → pending + 错误说明可重跑
          （人工执行任务不回收，用户可能正手动做）；
        - .trash 暂存：线仍注册且目录缺失则移回恢复，否则清理。
        单实例运行假设：同一数据目录同时只跑一个后端进程。
        """
        report = {"approvals_failed": 0, "tasks_recovered": 0,
                  "trash_restored": 0, "trash_cleaned": 0}
        if getattr(self, "upgrade_status", {}).get("deferred"):
            # 数据库被残留进程占用：恢复写操作一并延期，避免等锁
            # 30 秒拖慢/卡住启动；锁释放后重开自动恢复。
            report["deferred"] = True
            return report
        try:
            with self.connect_global() as conn:
                cur = conn.execute(
                    "UPDATE approvals SET status='failed', result=? "
                    "WHERE status='processing'",
                    (json.dumps({
                        "executed": False, "retryable": True,
                        "error": "软件重启时审批单处于 processing"
                                 "（上次执行中断），已转 failed，"
                                 "可重试批准或拒绝关闭"},
                        ensure_ascii=False),))
                report["approvals_failed"] = cur.rowcount
                conn.commit()
        except sqlite3.Error:
            pass
        # .trash 清理/恢复
        trash = self.root / ".trash"
        if trash.is_dir() and not trash.is_symlink():
            for entry in list(trash.iterdir()):
                name = entry.name
                line_id = name.rsplit("-", 1)[0] if "-" in name else ""
                restored = False
                if line_id and self.line_exists(line_id):
                    target = self.line_dir(line_id)
                    if not target.exists() and entry.is_dir() \
                            and not entry.is_symlink():
                        try:
                            shutil.move(str(entry), str(target))
                            restored = True
                            report["trash_restored"] += 1
                        except OSError:
                            pass
                if not restored and entry.exists():
                    try:
                        if entry.is_dir() and not entry.is_symlink():
                            shutil.rmtree(entry)
                        else:
                            entry.unlink()
                        report["trash_cleaned"] += 1
                    except OSError:
                        pass
        # running 任务心跳回收
        try:
            timeout = int(os.environ.get(
                "MLA_TASK_HEARTBEAT_TIMEOUT_SECONDS", "1800"))
        except ValueError:
            timeout = 1800
        deadline = datetime.now() - timedelta(seconds=max(60, timeout))
        for line in self.list_lines():
            if not (self.line_dir(line["id"]) / "line.db").is_file():
                continue
            try:
                with self.connect_line(line["id"]) as conn:
                    rows = conn.execute(
                        "SELECT id,updated_at,heartbeat_at,receipt_type,"
                        "receipt_manual FROM tasks WHERE status='running'"
                    ).fetchall()
                    for r in rows:
                        if r["receipt_manual"] or \
                                r["receipt_type"] == "manual":
                            continue  # 人工执行不回收
                        stamp = r["heartbeat_at"] or r["updated_at"] or ""
                        try:
                            ts = datetime.fromisoformat(stamp)
                        except ValueError:
                            ts = None
                        if ts is not None and ts > deadline:
                            continue  # 心跳新鲜，可能正在执行
                        conn.execute(
                            "UPDATE tasks SET status='pending', error=?, "
                            "updated_at=? WHERE id=? AND status='running'",
                            ("软件重启回收：任务执行中断"
                             "（心跳超时），已重置为待处理，可重新运行；"
                             "未假装执行完成", _now(), r["id"]))
                        report["tasks_recovered"] += 1
                    conn.commit()
            except sqlite3.Error:
                continue
        return report

    # ---------- 全局设置（沙箱模式等，落 global_settings 表） ----------
    def _get_global_setting(self, key, default):
        with self.connect_global() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS global_settings("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}',"
                "updated_at TEXT NOT NULL DEFAULT '')")
            row = conn.execute(
                "SELECT value FROM global_settings WHERE key=?",
                (key,)).fetchone()
            conn.commit()
        if row is None:
            return default
        try:
            data = json.loads(row["value"])
        except ValueError:
            return default
        return data if isinstance(data, dict) else default

    def _set_global_setting(self, key, value):
        with self.connect_global() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS global_settings("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}',"
                "updated_at TEXT NOT NULL DEFAULT '')")
            conn.execute(
                "INSERT INTO global_settings(key,value,updated_at) "
                "VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), _now()))
            conn.commit()

    def get_global_setting(self, key, default=None):
        return self._get_global_setting(key, default)

    def set_global_setting(self, key, value):
        self._set_global_setting(key, value)

    def get_sandbox_settings(self):
        """沙箱设置：默认 local 未确认；旧库无记录时返回默认（不落库伪造确认）。"""
        stored = self._get_global_setting("sandbox", None)
        settings = sandbox_mod.default_settings()
        if isinstance(stored, dict):
            # 只接受已知结构，损坏/伪造字段不带入判定
            if stored.get("mode") in sandbox_mod.SANDBOX_MODES:
                settings["mode"] = stored["mode"]
            if isinstance(stored.get("cloud"), dict):
                for k in sandbox_mod.CLOUD_FIELDS:
                    v = stored["cloud"].get(k)
                    settings["cloud"][k] = v if isinstance(v, str) else ""
            if isinstance(stored.get("risk_ack"), dict):
                ack = stored["risk_ack"].get("local")
                if isinstance(ack, dict) and ack.get("mode") == "local" \
                        and isinstance(ack.get("confirmed_at"), str) \
                        and ack["confirmed_at"]:
                    settings["risk_ack"]["local"] = {
                        "mode": "local",
                        "confirmed_at": ack["confirmed_at"]}
            if isinstance(stored.get("updated_at"), str):
                settings["updated_at"] = stored["updated_at"]
        return settings

    # ---------- 界面主题（与沙箱共用 global_settings 存储） ----------
    THEMES = ("ink", "cloud", "forest", "sunset", "system")
    DEFAULT_THEME = "ink"

    def get_theme_settings(self):
        stored = self._get_global_setting("ui", None)
        theme = stored.get("theme") if isinstance(stored, dict) else None
        if theme not in self.THEMES:
            theme = self.DEFAULT_THEME  # 缺失/损坏/非法一律回退默认墨夜
        return {"theme": theme,
                "themes": [{"id": t, "label": label} for t, label in (
                    ("ink", "墨夜"), ("cloud", "云白"), ("forest", "森系"),
                    ("sunset", "落日"), ("system", "跟随系统"))]}

    def update_theme_settings(self, patch):
        if not isinstance(patch, dict):
            raise ValidationError("主题设置必须是对象")
        unknown = set(patch) - {"theme"}
        if unknown:
            raise ValidationError(
                f"未知主题设置字段：{', '.join(sorted(unknown))}")
        theme = patch.get("theme")
        if theme not in self.THEMES:
            raise ValidationError(
                f"未知主题：{theme}（可选 {', '.join(self.THEMES)}）")
        self._set_global_setting("ui", {"theme": theme})
        return self.get_theme_settings()

    def update_sandbox_settings(self, patch):
        """保存沙箱模式/云预留字段；confirm_risk=true 且模式为 local 时
        记录风险确认（时间+模式）。切到 local 未确认允许保存，但门禁
        不解锁，直到勾选确认。确认记录不因切走再切回而丢失。"""
        current = self.get_sandbox_settings()
        merged = sandbox_mod.validate_settings_patch(current, patch)
        if patch.get("confirm_risk") is True:
            if merged["mode"] != "local":
                raise ValidationError(
                    "风险确认只适用于本地沙箱模式；当前选择的是 "
                    f"{merged['mode']}，请切到 local 后再确认")
            merged["risk_ack"]["local"] = {
                "mode": "local", "confirmed_at": _now()}
        merged["updated_at"] = _now()
        self._set_global_setting("sandbox", merged)
        return self.get_sandbox_settings()

    def line_dir(self, line_id):
        if not line_id or "/" in str(line_id) or "\\" in str(line_id) \
                or str(line_id) in (".", ".."):
            raise ValidationError(f"非法线 id：{line_id}")
        return self.lines_dir / str(line_id)

    def connect_line(self, line_id):
        db_path = self.line_dir(line_id) / "line.db"
        conn = self._connect(db_path)
        # v1.7.0：读路径免 DDL。旧版每次 connect_line 都执行补列+
        # 建表 DDL 并 commit，纯读接口也抢写锁；现在同一线库本进程
        # 只在首次连接时补结构，之后纯连接。迁移/新建线走
        # _init_line_db 与启动迁移，不依赖这里反复 DDL。
        if str(db_path) in _line_schema_ready:
            return conn
        try:
            _ensure_columns(conn, _LINE_MIGRATIONS)
            # 自学习表（旧线库幂等补建）
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS learning_samples("
                "id TEXT PRIMARY KEY,event TEXT NOT NULL,"
                "category TEXT DEFAULT '',role TEXT DEFAULT '',"
                "task_id TEXT DEFAULT '',title TEXT DEFAULT '',"
                "detail TEXT DEFAULT '',correction TEXT DEFAULT '',"
                "created_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS learning_rules("
                "id TEXT PRIMARY KEY,role TEXT DEFAULT '',"
                "rule TEXT NOT NULL,source_sample TEXT DEFAULT '',"
                "enabled INTEGER NOT NULL DEFAULT 1,"
                "version INTEGER NOT NULL DEFAULT 1,"
                "created_at TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS learning_adjustments("
                "id TEXT PRIMARY KEY,kind TEXT NOT NULL,"
                "size TEXT NOT NULL DEFAULT 'small',title TEXT NOT NULL,"
                "detail TEXT DEFAULT '',payload TEXT DEFAULT '{}',"
                "status TEXT NOT NULL DEFAULT 'pending',"
                "created_at TEXT NOT NULL,decided_at TEXT DEFAULT '');")
            conn.commit()
            _line_schema_ready.add(str(db_path))
        except sqlite3.Error:
            conn.rollback()
        return conn

    def _init_line_db(self, line_id):
        with self.connect_line(line_id) as conn:
            conn.executescript(_LINE_SCHEMA)
            _ensure_columns(conn, _LINE_MIGRATIONS)
            conn.execute(f"PRAGMA user_version={LINE_SCHEMA_VERSION}")
            conn.commit()

    # ---------- 配置文件（含 Key，权限 600，原子写） ----------
    def _config_path(self, line_id):
        return self.line_dir(line_id) / "config.json"

    def read_config(self, line_id):
        path = self._config_path(line_id)
        if path.is_symlink() or not path.is_file():
            return {}
        data = security_mod.load_json_file(path, {})
        # 损坏 JSON 已被 load_json_file 隔离备份（.corrupt-*），
        # 不会被后续 write_config 直接覆盖丢失
        return data if isinstance(data, dict) else {}

    def write_config(self, line_id, config):
        path = self._config_path(line_id)
        _mkdir_private(path.parent)
        tmp = path.parent / f".config-{uuid.uuid4().hex[:8]}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, json.dumps(config, ensure_ascii=False, indent=2)
                     .encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(str(tmp), str(path))  # 原子替换；目标为软链时替换软链本身
        _chmod(path, 0o600)

    # ---------- 线注册表 ----------
    def _line_row(self, line_id):
        with self.connect_global() as conn:
            row = conn.execute("SELECT * FROM lines WHERE id=?",
                               (line_id,)).fetchone()
        return dict(row) if row else None

    def require_line(self, line_id):
        row = self._line_row(line_id)
        if row is None:
            raise KeyError(f"线不存在：{line_id}")
        return row

    def line_exists(self, line_id):
        return self._line_row(line_id) is not None

    def permissions_of(self, row_or_id):
        row = self.require_line(row_or_id) if isinstance(row_or_id, str) \
            else row_or_id
        try:
            stored = json.loads(row.get("permissions") or "{}")
        except ValueError:
            stored = {}
        return validate_permissions(stored if isinstance(stored, dict) else {})

    def spent_today(self, line_id):
        """今日实际已知花费（不含预算预留 reservation）。"""
        if not (self.line_dir(line_id) / "line.db").is_file():
            return 0.0
        with self.connect_line(line_id) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(amount_cny),0) AS s FROM costs "
                "WHERE date=? AND cost_known=1 "
                "AND COALESCE(entry_kind,'actual')<>'reservation'",
                (date.today().isoformat(),)).fetchone()
        return round(float(row["s"]), 4)

    def reserved_today(self, line_id):
        """今日预算预留合计（执行中任务预占，防并发超支）。"""
        if not (self.line_dir(line_id) / "line.db").is_file():
            return 0.0
        with self.connect_line(line_id) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(amount_cny),0) AS s FROM costs "
                "WHERE date=? AND entry_kind='reservation'",
                (date.today().isoformat(),)).fetchone()
        return round(float(row["s"]), 4)

    def unknown_costs_today(self, line_id):
        if not (self.line_dir(line_id) / "line.db").is_file():
            return 0
        with self.connect_line(line_id) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM costs WHERE date=? AND cost_known=0",
                (date.today().isoformat(),)).fetchone()
        return int(row["c"])

    def _public_line(self, row, full=False):
        perms = self.permissions_of(row)
        fresh = verified_is_fresh(row)
        line = {
            "id": row["id"], "name": row["name"], "goal": row["goal"],
            "status": row["status"], "template": row["template"],
            "budget_daily_cny": row["budget_daily_cny"],
            "spent_today_cny": self.spent_today(row["id"]),
            "unknown_costs_today": self.unknown_costs_today(row["id"]),
            "created_at": row["created_at"],
            "stop_reason": row.get("stop_reason", ""),
            "acceptance": row.get("acceptance", "") or "",
            "acceptance_criteria": row.get("acceptance", "") or "",
            "permissions": perms,
            "charter": self.charter_of(row),
            "is_example": bool(row.get("is_example")),
            "example_key": row.get("example_key", "") or "",
            "model_verified": fresh,
        }
        if full:
            config = self.read_config(row["id"])
            model = config.get("model", {}) if isinstance(config, dict) else {}
            masked = mask_key(model.get("api_key", ""))
            line.update({
                "model": {
                    "base_url": row["model_base_url"],
                    "model": row["model_name"],
                    "api_key": masked,
                    "api_key_masked": masked,
                    "has_api_key": bool(model.get("api_key")),
                    "allow_local": bool(model.get("allow_local")),
                    "verified": fresh,
                    "verified_at": row["model_verified_at"],
                    "verified_expired": bool(row["model_verified"]) and not fresh,
                    "pricing": model.get("pricing") or {},
                },
            })
        return line

    @staticmethod
    def charter_of(row):
        raw = row.get("charter") if isinstance(row, dict) else None
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def list_lines(self):
        with self.connect_global() as conn:
            rows = conn.execute(
                "SELECT * FROM lines ORDER BY created_at,id").fetchall()
        return [self._public_line(dict(r)) for r in rows]

    def get_line(self, line_id):
        """完整配置，api_key 只回 masked。"""
        return self._public_line(self.require_line(line_id), full=True)

    def get_line_config_internal(self, line_id):
        """内部使用（含 api_key 明文），只供适配层调用，绝不经接口回显/写日志。"""
        row = self.require_line(line_id)
        config = self.read_config(line_id)
        model = config.get("model", {}) if isinstance(config, dict) else {}
        return {
            "id": row["id"], "name": row["name"], "goal": row["goal"],
            "status": row["status"], "template": row["template"],
            "budget_daily_cny": row["budget_daily_cny"],
            "line_dir": str(self.line_dir(line_id)),
            "acceptance": row.get("acceptance", "") or "",
            "charter": self.charter_of(row),
            "permissions": self.permissions_of(row),
            "model": {
                "base_url": row["model_base_url"],
                "model": row["model_name"],
                "api_key": model.get("api_key", ""),
                "api_key_set": bool(model.get("api_key")),
                "allow_local": bool(model.get("allow_local")),
                "verified": verified_is_fresh(row),
                "verified_at": row["model_verified_at"],
                "pricing": model.get("pricing") or {},
            },
        }

    @staticmethod
    def _clean_model(model):
        if model is None:
            model = {}
        if not isinstance(model, dict):
            raise ValidationError("model 必须是对象")
        pricing = model.get("pricing") or {}
        if not isinstance(pricing, dict):
            raise ValidationError("model.pricing 必须是对象")
        clean_pricing = {}
        for k, v in pricing.items():
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or not math.isfinite(float(v)) or float(v) < 0:
                raise ValidationError(f"model.pricing.{k} 必须是有限非负数字")
            clean_pricing[str(k)] = float(v)
        base_url = require_str(model.get("base_url", ""), "base_url", 500)
        allow_local = model.get("allow_local", False)
        if not isinstance(allow_local, bool):
            raise ValidationError("model.allow_local 必须是 true/false")
        if base_url.strip():
            # 保存时做语法+IP字面量校验（不查 DNS，防暂时解析失败
            # 误拒）；真正发请求前再全量 SSRF 校验
            check = security_mod.validate_model_url(
                base_url, allow_local=allow_local, resolve=False)
            if not check["ok"]:
                raise ValidationError(check["detail"])
        return {
            "base_url": base_url,
            "model": require_str(model.get("model", ""), "model", 200),
            "api_key": require_str(model.get("api_key", ""), "api_key", 500),
            "allow_local": allow_local,
            "pricing": clean_pricing,
        }

    def create_line(self, name, goal="", template="blank",
                    budget_daily_cny=None, model=None, roles=None,
                    acceptance="", permissions=None, charter=None):
        name = require_str(name, "线名称", 100, allow_empty=False).strip()
        goal = require_str(goal, "线目标", 2000)
        acceptance = require_str(acceptance, "验收标准", 5000)
        if template not in TEMPLATES:
            raise ValidationError(
                f"未知模板：{template}（可选 {', '.join(TEMPLATES)}）")
        budget = (DEFAULT_BUDGET_DAILY_CNY if budget_daily_cny is None
                  else validate_budget(budget_daily_cny))
        model = self._clean_model(model)
        perms = validate_permissions(permissions)
        # 新线不允许直接关闭审批：关闭动作本身需审批，建线时强制开启
        for k in APPROVAL_SWITCHES:
            perms[k] = True
        charter_json = ""
        if charter is not None:
            if not isinstance(charter, dict):
                raise ValidationError("charter 必须是对象")
            charter = dict(charter)
            # 注入文本永远由服务端按字段重建，忽略外部传入（防隐藏指令）
            charter["injection_text"] = charter_mod.charter_text(charter)
            charter_json = json.dumps(charter, ensure_ascii=False)
            if len(charter_json) > 60000:
                raise ValidationError("线宪章过长")
        # 事务性建线：岗位先全量预校验，任一步失败回滚注册表+目录，
        # 不留半成品线
        role_plan = roles if roles is not None \
            else tasks_mod.default_roles(template)
        tasks_mod.validate_roles(role_plan)
        line_id = "line-" + uuid.uuid4().hex[:10]
        line_dir = self.line_dir(line_id)
        try:
            _mkdir_private(line_dir)
            _mkdir_private(line_dir / "artifacts")
            _mkdir_private(line_dir / "materials")
            with self.connect_global() as conn:
                conn.execute(
                    "INSERT INTO lines(id,name,goal,status,template,"
                    "budget_daily_cny,model_base_url,model_name,"
                    "model_verified,created_at,acceptance,permissions,"
                    "charter) VALUES(?,?,?,'stopped',?,?,?,?,0,?,?,?,?)",
                    (line_id, name, goal, template, budget,
                     model["base_url"], model["model"], _now(),
                     acceptance, json.dumps(perms, ensure_ascii=False),
                     charter_json))
                conn.commit()
            self._init_line_db(line_id)
            self.write_config(line_id, {"model": model})
            tasks_mod.save_roles(self, line_id, role_plan)
        except Exception:
            try:
                with self.connect_global() as conn:
                    conn.execute("DELETE FROM lines WHERE id=?", (line_id,))
                    conn.commit()
            except sqlite3.Error:
                pass
            if line_dir.exists() and not line_dir.is_symlink():
                shutil.rmtree(line_dir, ignore_errors=True)
            raise
        return self.get_line(line_id)

    def update_line(self, line_id, fields, _allow_permission_disable=False):
        row = self.require_line(line_id)
        if not isinstance(fields, dict):
            raise ValidationError("更新内容必须是对象")
        updates, params = [], []
        if "name" in fields:
            name = require_str(fields["name"], "线名称", 100,
                               allow_empty=False).strip()
            updates.append("name=?"); params.append(name)
        if "goal" in fields:
            updates.append("goal=?")
            params.append(require_str(fields["goal"], "线目标", 2000))
        acceptance = fields.get("acceptance", fields.get("acceptance_criteria"))
        if acceptance is not None:
            updates.append("acceptance=?")
            params.append(require_str(acceptance, "验收标准", 5000))
        if "charter" in fields and fields["charter"] is not None:
            if not isinstance(fields["charter"], dict):
                raise ValidationError("charter 必须是对象")
            charter_in = dict(fields["charter"])
            charter_in["injection_text"] = charter_mod.charter_text(
                charter_in)
            cj = json.dumps(charter_in, ensure_ascii=False)
            if len(cj) > 60000:
                raise ValidationError("线宪章过长")
            updates.append("charter=?"); params.append(cj)
        if "budget_daily_cny" in fields:
            if fields["budget_daily_cny"] is None:
                raise ValidationError(
                    "每日预算不能为空：请填写有限正数（元/天），0 不是不限额")
            updates.append("budget_daily_cny=?")
            params.append(validate_budget(fields["budget_daily_cny"]))
        if "template" in fields and fields["template"] != row["template"]:
            # 模板创建后不可改：防切换模板绕过门禁/冒充样品线
            raise ValidationError(
                "模板创建后不可修改（如需其他模板请新建线）；"
                f"当前模板为 {row['template']}")
        if "permissions" in fields and fields["permissions"] is not None:
            current = self.permissions_of(row)
            new_perms = validate_permissions(fields["permissions"], base=current)
            if isinstance(fields["permissions"], dict) and \
                    fields["permissions"].get("require_approval_delete") is False:
                raise ValidationError("删除审批不可关闭（安全锁定）")
            disabling = [k for k in APPROVAL_SWITCHES
                         if current.get(k) and not new_perms.get(k)]
            if disabling and not _allow_permission_disable:
                raise ValidationError(
                    "关闭审批开关（" + "、".join(disabling) +
                    "）本身需要审批确认，请经审批流程关闭")
            updates.append("permissions=?")
            params.append(json.dumps(new_perms, ensure_ascii=False))

        # 模型字段：model / model_config / 顶层别名都接受
        model_fields = {}
        for src_key in ("model", "model_config"):
            if isinstance(fields.get(src_key), dict):
                model_fields.update(fields[src_key])
            elif src_key in fields and fields[src_key] is not None:
                raise ValidationError(f"{src_key} 必须是对象")
        for src, dst in (("base_url", "base_url"), ("model_base_url", "base_url"),
                         ("model_name", "model"), ("api_key", "api_key")):
            if src in fields and dst not in model_fields:
                model_fields[dst] = fields[src]

        config = self.read_config(line_id)
        model_cfg = dict(config.get("model", {})) \
            if isinstance(config.get("model"), dict) else {}
        old_base, old_model = row["model_base_url"], row["model_name"]
        old_key = model_cfg.get("api_key", "")
        old_allow_local = bool(model_cfg.get("allow_local"))
        new_base, new_model, new_key = old_base, old_model, old_key
        new_allow_local = old_allow_local
        if "allow_local" in model_fields:
            if not isinstance(model_fields["allow_local"], bool):
                raise ValidationError("model.allow_local 必须是 true/false")
            new_allow_local = model_fields["allow_local"]
        if "base_url" in model_fields:
            new_base = require_str(model_fields["base_url"], "base_url", 500)
        if "model" in model_fields:
            new_model = require_str(model_fields["model"], "model", 200)
        key_reentered = False
        if fields.get("clear_api_key") is True:
            new_key = ""
            key_reentered = True
        elif "api_key" in model_fields:
            candidate = require_str(model_fields["api_key"], "api_key", 500)
            # 空字符串/掩码回填视为未修改，避免误清空已保存的 Key；
            # 真要清除请传 clear_api_key=true
            if candidate and "****" not in candidate:
                new_key = candidate
                key_reentered = True
        if security_mod.origin_changed(old_base, new_base) \
                and old_key and not key_reentered:
            # Key 绑定 origin：改 host/协议/端口必须重新输入 Key，
            # 防把已保存的 Key 静默发往另一个服务商
            raise ValidationError(
                "base_url 的主机已变更：为防止已保存的 API Key 被发往"
                "新地址，必须重新输入 API Key 后再保存")
        if new_base.strip():
            check = security_mod.validate_model_url(
                new_base, allow_local=new_allow_local, resolve=False)
            if not check["ok"]:
                raise ValidationError(check["detail"])
        model_changed = (new_base != old_base or new_model != old_model
                         or new_key != old_key
                         or new_allow_local != old_allow_local)
        if "base_url" in model_fields or "model" in model_fields:
            updates.append("model_base_url=?"); params.append(new_base)
            updates.append("model_name=?"); params.append(new_model)
        if model_changed:
            # 配置变了旧验证作废；未变则绝不清零 verified（向导死循环修复）
            updates.append("model_verified=0")
            updates.append("model_verified_at=''")
        # 配置文件先写、注册表后写；注册表失败则恢复旧配置，
        # 不出现 Key 与 base_url 错配的中间态
        old_config = json.loads(json.dumps(config))
        config_written = False
        if model_fields or fields.get("clear_api_key") is True:
            model_cfg.update({"base_url": new_base, "model": new_model,
                              "api_key": new_key,
                              "allow_local": new_allow_local})
            if "pricing" in model_fields:
                model_cfg["pricing"] = self._clean_model(
                    {"pricing": model_fields.get("pricing")})["pricing"]
            config["model"] = model_cfg
            self.write_config(line_id, config)
            config_written = True
        if updates:
            params.append(line_id)
            try:
                with self.connect_global() as conn:
                    conn.execute(
                        f"UPDATE lines SET {','.join(updates)} WHERE id=?",
                        params)
                    conn.commit()
            except Exception:
                if config_written:
                    self.write_config(line_id, old_config)
                raise
        return self.get_line(line_id)

    def apply_permissions(self, line_id, changes):
        """审批批准后内部应用权限变更（可关闭跨线/外发审批）。"""
        return self.update_line(line_id, {"permissions": changes},
                                _allow_permission_disable=True)

    def set_model_verified(self, line_id, verified):
        self.require_line(line_id)
        with self.connect_global() as conn:
            conn.execute(
                "UPDATE lines SET model_verified=?, model_verified_at=? WHERE id=?",
                (1 if verified else 0, _now() if verified else "", line_id))
            conn.commit()

    def clone_line(self, line_id, name=None):
        """复制线：配置与岗位卡，不复制任务/记忆/成本/日志，
        不复制 api_key 与 verified（副本需重新填 Key 并检测）。"""
        src = self.require_line(line_id)
        internal = self.get_line_config_internal(line_id)
        roles = tasks_mod.list_roles(self, line_id)
        model = dict(internal["model"])
        model["api_key"] = ""
        new_line = self.create_line(
            name=name or (src["name"] + "（副本）"),
            goal=src["goal"], template=src["template"],
            budget_daily_cny=src["budget_daily_cny"],
            model=model, roles=roles,
            acceptance=src.get("acceptance", "") or "",
            permissions=self.permissions_of(src),
            charter=self.charter_of(src))
        return self.get_line(new_line["id"])

    def set_status(self, line_id, status, stop_reason=""):
        if status not in LINE_STATUSES:
            raise ValidationError(f"非法线状态：{status}")
        self.require_line(line_id)
        with self.connect_global() as conn:
            conn.execute(
                "UPDATE lines SET status=?, stop_reason=? WHERE id=?",
                (status, stop_reason if status == "stopped" else "", line_id))
            conn.commit()
        return self.get_line(line_id)

    def start_line(self, line_id):
        return self.set_status(line_id, "running")

    def stop_line(self, line_id, reason="manual"):
        line = self.set_status(line_id, "stopped", stop_reason=reason)
        # 停线接线：该线 DeerFlow 实例在跑则一并停止，
        # 不留带着本线 Key 的孤儿实例
        try:
            from . import deerflow_adapter
            if deerflow_adapter.active_line_id() == line_id:
                deerflow_adapter.stop_service()
                line = dict(line)
                line["deerflow_stopped"] = True
        except Exception:  # noqa: BLE001 停线本身不因适配层失败而失败
            pass
        return line

    def delete_line(self, line_id):
        """内部删除：只允许审批批准后调用。可重入：注册表已删/目录已删时
        仍可重试完成剩余清理，不卡死。先移入回收站暂存再删注册表。"""
        line_dir = self.line_dir(line_id)
        if line_dir.is_symlink():
            raise ValidationError("线目录是符号链接，拒绝删除（防误删他处）")
        if self.lines_dir.resolve() not in line_dir.resolve().parents \
                and line_dir.resolve() != self.lines_dir.resolve():
            raise ValidationError("线目录路径异常，拒绝删除")
        try:
            from . import deerflow_adapter
            if deerflow_adapter.active_line_id() == line_id:
                deerflow_adapter.stop_service()
        except Exception:  # noqa: BLE001
            pass
        existed = self.line_exists(line_id)
        staging = None
        if line_dir.exists():
            trash = self.root / ".trash"
            if trash.is_symlink():
                raise ValidationError(".trash 是符号链接，拒绝删除操作")
            _mkdir_private(trash)
            staging = trash / f"{line_id}-{uuid.uuid4().hex[:8]}"
            shutil.move(str(line_dir), str(staging))
        with self.connect_global() as conn:
            conn.execute("DELETE FROM lines WHERE id=?", (line_id,))
            conn.execute("DELETE FROM shares WHERE from_line=? OR to_line=?",
                         (line_id, line_id))
            conn.execute(
                "DELETE FROM cross_links WHERE from_line=? OR to_line=?",
                (line_id, line_id))
            conn.commit()
        if staging is not None and staging.exists():
            shutil.rmtree(staging)  # 失败抛错，审批单转 failed 可重试
        return {"deleted": line_id, "already_deleted": not existed
                and staging is None, "executed": True}

    # ---------- 导出 / 导入（不含 Key 明文） ----------
    def export_line(self, line_id):
        row = self.require_line(line_id)
        config = self.read_config(line_id)
        model = config.get("model", {}) if isinstance(config, dict) else {}
        return {
            "export_version": 1,
            "name": row["name"], "goal": row["goal"],
            "template": row["template"],
            "budget_daily_cny": row["budget_daily_cny"],
            "acceptance": row.get("acceptance", "") or "",
            "charter": self.charter_of(row),
            "permissions": self.permissions_of(row),
            "model": {
                "base_url": row["model_base_url"],
                "model": row["model_name"],
                "has_api_key": bool(model.get("api_key")),
                "allow_local": bool(model.get("allow_local")),
                "pricing": model.get("pricing") or {},
                # api_key 明文绝不导出；导入后需重新填写并做连通性检测
            },
            "roles": tasks_mod.list_roles(self, line_id),
        }

    @staticmethod
    def _validate_import_config(config):
        """导入配置全量深校验（建线前完成，任一字段坏整体拒绝）。"""
        if not isinstance(config, dict) or not config:
            raise ValidationError("导入配置为空或不是对象，已拒绝建线")
        if config.get("export_version") != 1:
            raise ValidationError(
                "导入配置缺少 export_version=1（不是本软件导出的线配置），已拒绝")
        name = require_str(config.get("name"), "线名称", 100, allow_empty=False)
        template = config.get("template")
        if template not in TEMPLATES:
            raise ValidationError(f"导入配置模板无效：{template}，已拒绝")
        if "budget_daily_cny" not in config:
            raise ValidationError("导入配置缺少 budget_daily_cny，已拒绝")
        validate_budget(config["budget_daily_cny"])
        require_str(config.get("goal", ""), "线目标", 2000)
        require_str(config.get("acceptance", "") or "", "验收标准", 5000)
        validate_permissions(config.get("permissions"))
        charter = config.get("charter")
        if charter is not None:
            if not isinstance(charter, dict):
                raise ValidationError("导入配置 charter 必须是对象，已拒绝")
            if len(json.dumps(charter, ensure_ascii=False)) > 60000:
                raise ValidationError("导入配置线宪章过长，已拒绝")
        roles = config.get("roles")
        if not isinstance(roles, list) or not roles:
            raise ValidationError("导入配置岗位卡为空或缺失，已拒绝建线")
        tasks_mod.validate_roles(roles)  # 每张岗位卡字段级校验
        model = config.get("model", {})
        if not isinstance(model, dict):
            raise ValidationError("导入配置 model 必须是对象")
        # 模型字段深校验（含 URL 语法/内网字面量）；Key 不导入
        Store._clean_model({
            "base_url": model.get("base_url", ""),
            "model": model.get("model", ""), "api_key": "",
            "allow_local": model.get("allow_local", False),
            "pricing": model.get("pricing") or {}})
        return name.strip(), template

    @staticmethod
    def _validate_backup_entry(entry):
        """备份单线深校验：线配置 + 任务/成本/日志逐条字段校验。"""
        Store._validate_import_config(entry)
        role_keys = set()
        for r in entry.get("roles") or []:
            role_keys.update({r.get("name"), r.get("role"), r.get("id")})
        role_keys.discard(None)
        role_keys.discard("")
        tasks = entry.get("tasks", [])
        costs = entry.get("costs", [])
        logs = entry.get("logs", [])
        for key, value, cap in (("tasks", tasks, 5000),
                                ("costs", costs, 20000),
                                ("logs", logs, 20000)):
            if not isinstance(value, list):
                raise ValidationError(f"备份中 {key} 必须是列表，已拒绝导入")
            if len(value) > cap:
                raise ValidationError(
                    f"备份中 {key} 条数过多（{len(value)} > {cap}），已拒绝导入")
        for t in tasks:
            if not isinstance(t, dict):
                raise ValidationError("备份中任务条目必须是对象，已拒绝导入")
            require_str(t.get("title"), "任务标题", 200, allow_empty=False)
            for field, cap in (("goal", 5000), ("acceptance", 5000),
                               ("summary", 10000), ("review_comment", 5000),
                               ("error", 5000), ("deliverable", 5000),
                               ("receipt_type", 50)):
                if t.get(field) is not None:
                    require_str(t[field], f"任务{field}", cap)
            if t.get("status", "pending") not in tasks_mod.TASK_STATUSES:
                raise ValidationError(
                    f"备份中任务状态无效：{t.get('status')}，已拒绝导入")
            assignee = str(t.get("assignee_role", "") or "")
            if assignee and assignee not in role_keys:
                raise ValidationError(
                    f"备份中任务负责岗位「{assignee}」不在岗位卡中，已拒绝导入")
            if t.get("priority", "normal") not in tasks_mod.TASK_PRIORITIES:
                raise ValidationError("备份中任务优先级无效，已拒绝导入")
            inp = t.get("input")
            if inp is not None and not isinstance(inp, (dict, str)):
                raise ValidationError("备份中任务 input 无效，已拒绝导入")
            if inp is not None and len(json.dumps(
                    inp, ensure_ascii=False, default=str)) > 200000:
                raise ValidationError("备份中任务 input 过大，已拒绝导入")
        for c in costs:
            if not isinstance(c, dict):
                raise ValidationError("备份中成本条目必须是对象，已拒绝导入")
            if c.get("entry_kind", "actual") not in ("actual", "reservation"):
                raise ValidationError("备份中成本 entry_kind 无效，已拒绝导入")
            if c.get("cost_known", 1):
                amount = c.get("amount_cny")
                if isinstance(amount, bool) or \
                        not isinstance(amount, (int, float)) or \
                        not math.isfinite(float(amount)) or amount < 0:
                    raise ValidationError(
                        "备份中已知成本金额无效，已拒绝导入")
            for field in ("description", "task_id", "date", "created_at",
                          "usage_json", "model"):
                if c.get(field) is not None and \
                        not isinstance(c[field], str):
                    raise ValidationError(
                        f"备份中成本 {field} 必须是文本，已拒绝导入")
        for log in logs:
            if not isinstance(log, dict):
                raise ValidationError("备份中日志条目必须是对象，已拒绝导入")
            for field in ("ts", "action", "input_summary", "detail"):
                if log.get(field) is not None and \
                        not isinstance(log[field], str):
                    raise ValidationError(
                        f"备份中日志 {field} 必须是文本，已拒绝导入")
            for field in ("cost_cny", "duration_ms"):
                v = log.get(field)
                if v is not None and (isinstance(v, bool) or
                                      not isinstance(v, (int, float)) or
                                      not math.isfinite(float(v))):
                    raise ValidationError(
                        f"备份中日志 {field} 必须是有限数字，已拒绝导入")

    def import_line(self, config):
        name, template = self._validate_import_config(config)
        model = config.get("model", {})
        # 即使导入文件里带了 api_key 明文也忽略：Key 只能经设置向导填写
        perms = validate_permissions(config.get("permissions"))
        for k in APPROVAL_SWITCHES:  # 导入不带入关闭审批的状态
            perms[k] = True
        return self.create_line(
            name=name, goal=config.get("goal", ""), template=template,
            budget_daily_cny=config.get("budget_daily_cny"),
            model={"base_url": model.get("base_url", ""),
                   "model": model.get("model", ""), "api_key": "",
                   "allow_local": bool(model.get("allow_local")),
                   "pricing": model.get("pricing") or {}},
            roles=config.get("roles"),
            acceptance=config.get("acceptance", "") or "",
            permissions=perms,
            charter=config.get("charter")
            if isinstance(config.get("charter"), dict) else None)

    # ---------- 全量备份（不含 Key） ----------
    def export_backup(self):
        lines = []
        for line in self.list_lines():
            entry = self.export_line(line["id"])
            entry["tasks"] = tasks_mod.list_tasks(self, line["id"])
            with self.connect_line(line["id"]) as conn:
                entry["costs"] = [dict(r) for r in conn.execute(
                    "SELECT * FROM costs ORDER BY created_at,id")]
                entry["logs"] = [dict(r) for r in conn.execute(
                    "SELECT * FROM logs ORDER BY id")]
            lines.append(entry)
        with self.connect_global() as conn:
            approvals = [dict(r) for r in conn.execute(
                "SELECT * FROM approvals ORDER BY created_at,id")]
            shares = [dict(r) for r in conn.execute(
                "SELECT * FROM shares ORDER BY created_at,id")]
        return {
            "backup_version": 1,
            "exported_at": _now(),
            "contains_api_keys": False,
            "note": "全量备份不含模型 API Key；恢复后每条线需重新填 Key 并检测。"
                    "审批单/共享记录仅作审计导出，导入时不恢复执行状态。",
            "lines": lines,
            "approvals_audit": approvals,
            "shares_audit": shares,
        }

    def import_backup(self, backup):
        if not isinstance(backup, dict) or backup.get("backup_version") != 1:
            raise ValidationError("备份文件无效：缺少 backup_version=1，已拒绝导入")
        lines = backup.get("lines")
        if not isinstance(lines, list) or not lines:
            raise ValidationError("备份中没有线数据，已拒绝导入")
        if len(lines) > 100:
            raise ValidationError("备份中线数量过多（>100），已拒绝导入")
        # 先全量深校验，任一坏线则整体拒绝，避免半导入
        for entry in lines:
            self._validate_backup_entry(entry)
        created = []
        created_ids = []
        try:
            for entry in lines:
                new_line = self.import_line(entry)
                lid = new_line["id"]
                created_ids.append(lid)
                restored = {"line_id": lid, "name": new_line["name"],
                            "tasks": 0, "costs": 0, "logs": 0}
                with self.connect_line(lid) as conn:
                    for t in entry.get("tasks", []):
                        status = t.get("status", "pending")
                        error = str(t.get("error", "") or "")
                        if status == "running":
                            status = "pending"
                            error = (error + " 备份恢复：原 running 状态已重置为 "
                                     "pending，未假装继续执行").strip()
                        conn.execute(
                            "INSERT INTO tasks(id,title,goal,assignee_role,input,"
                            "acceptance,status,summary,review_comment,error,"
                            "artifacts,created_at,updated_at,receipt_type,"
                            "receipt_manual,review_history,priority,deliverable) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,?,?,?,?,?)",
                            ("task-" + uuid.uuid4().hex[:10],
                             str(t["title"])[:200], str(t.get("goal", "") or ""),
                             str(t.get("assignee_role", "") or ""),
                             json.dumps(t.get("input"), ensure_ascii=False)
                             if t.get("input") is not None else "",
                             str(t.get("acceptance", "") or ""), status,
                             str(t.get("summary", "") or ""),
                             str(t.get("review_comment", "") or ""), error,
                             str(t.get("created_at") or _now()),
                             str(t.get("updated_at") or _now()),
                             str(t.get("receipt_type", "") or ""),
                             1 if t.get("receipt_manual") else 0,
                             json.dumps(t.get("review_history") or [],
                                        ensure_ascii=False),
                             str(t.get("priority") or "normal"),
                             str(t.get("deliverable", "") or "")))
                        restored["tasks"] += 1
                    for c in entry.get("costs", []):
                        if c.get("entry_kind") == "reservation":
                            continue  # 预留是运行时状态，不恢复
                        known = 1 if c.get("cost_known", 1) else 0
                        amount = c.get("amount_cny")
                        conn.execute(
                            "INSERT INTO costs(id,amount_cny,description,task_id,"
                            "date,created_at,cost_known,usage_json,model,"
                            "entry_kind) VALUES(?,?,?,?,?,?,?,?,?,'actual')",
                            ("cost-" + uuid.uuid4().hex[:10],
                             float(amount) if known else None,
                             str(c.get("description", "") or ""),
                             str(c.get("task_id", "") or ""),
                             str(c.get("date") or date.today().isoformat()),
                             str(c.get("created_at") or _now()), known,
                             str(c.get("usage_json", "") or ""),
                             str(c.get("model", "") or "")))
                        restored["costs"] += 1
                    for log in entry.get("logs", []):
                        conn.execute(
                            "INSERT INTO logs(ts,action,input_summary,artifacts,"
                            "cost_cny,duration_ms,detail) VALUES(?,?,?,?,?,?,?)",
                            (str(log.get("ts") or _now()),
                             str(log.get("action", "restored")),
                             str(log.get("input_summary", "") or "")[:500],
                             log.get("artifacts") if isinstance(
                                 log.get("artifacts"), str) else json.dumps(
                                 log.get("artifacts") or [], ensure_ascii=False),
                             float(log.get("cost_cny") or 0),
                             int(log.get("duration_ms") or 0),
                             str(log.get("detail", "") or "")[:1000]))
                        restored["logs"] += 1
                    conn.commit()
                created.append(restored)
        except Exception:
            # 事务性导入：任一步失败回滚本次已建的全部线
            for lid in created_ids:
                try:
                    self.delete_line(lid)
                except Exception:  # noqa: BLE001 回滚尽力而为
                    pass
            raise
        return {"imported_lines": created, "count": len(created),
                "note": "已恢复线/岗位/任务/成本/日志（新线 id）；不含 Key，"
                        "需重新填 Key 并检测；审批单未恢复执行状态。"}
