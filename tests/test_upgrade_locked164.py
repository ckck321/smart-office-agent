"""v1.6.4 启动迁移 database is locked 紧急修复回归。"""
import json, os, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.store import Store
ROOT = Path(__file__).resolve().parent.parent

class UpgradeLocked164(unittest.TestCase):
    def setUp(self):
        os.environ["MLA_UPGRADE_LOCK_ATTEMPTS"]="2"
        os.environ["MLA_UPGRADE_LOCK_DELAY"]="0.1"
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)/"data"
        Store(self.root)
        state=self.root/"upgrade-state.json"
        # 模拟旧版记录，触发 version_changed 迁移路径
        data=json.loads(state.read_text()) if state.exists() else {}
        data["last_seen_version"]="1.6.3"; state.write_text(json.dumps(data))
    def tearDown(self):
        os.environ.pop("MLA_UPGRADE_LOCK_ATTEMPTS",None)
        os.environ.pop("MLA_UPGRADE_LOCK_DELAY",None)
        self.tmp.cleanup()
    def lock_global(self):
        conn=sqlite3.connect(self.root/"global.db")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE global_settings SET value=value WHERE 1=0")
        return conn
    def test_locked_current_schema_defers_not_abort(self):
        conn=self.lock_global()
        try:
            store=Store(self.root)
            self.assertTrue(store.upgrade_status.get("deferred"))
            self.assertIn("pythonw.exe", store.upgrade_status["message"])
            self.assertIn("一键修复", store.upgrade_status["message"])
        finally:
            conn.execute("ROLLBACK"); conn.close()
        # 锁释放后重开自动完成迁移
        store=Store(self.root)
        self.assertFalse(store.upgrade_status.get("deferred"))
    def test_locked_old_schema_white_language(self):
        conn=sqlite3.connect(self.root/"global.db")
        conn.execute("PRAGMA user_version=1"); conn.commit(); conn.close()
        conn=self.lock_global()
        try:
            # v1.6.5：旧结构被锁也先就绪、迁移后台延期，不中止启动
            store=Store(self.root)
            self.assertTrue(store.upgrade_status.get("deferred"))
            self.assertTrue(store.upgrade_status.get("schema_old"))
            self.assertIn("pythonw.exe", store.upgrade_status["message"])
        finally:
            conn.execute("ROLLBACK"); conn.close()
    def test_launcher_kills_residual_pythonw(self):
        s=(ROOT/"packaging/launcher/startup.go").read_text(encoding="utf-8")
        self.assertIn("findResidualBackends", s)
        self.assertIn("killResidualBackends", s)
        self.assertIn('"_internal", "runtime", "pythonw.exe"', s)
        store=(ROOT/"app/store.py").read_text(encoding="utf-8")
        self.assertIn("busy_timeout=30000", store)
        self.assertIn("_wait_db_writable", store)
if __name__=="__main__": unittest.main()
