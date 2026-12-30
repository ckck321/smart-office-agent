"""v1.5.1 升级无缝衔接：旧数据迁移/备份回滚/不重吸收/新文件夹接管。"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import knowledge as kb  # noqa: E402
from app import tasks as tasks_mod  # noqa: E402
from app.store import LINE_SCHEMA_VERSION, SCHEMA_VERSION, Store  # noqa: E402
from app.version import VERSION  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "sk-test-upgrade-key-123456"


def set_user_version(path, version):
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"PRAGMA user_version={version}")
        conn.commit()
    finally:
        conn.close()


def get_user_version(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


class UpgradeCase(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for key in ("MLA_PORTABLE_ROOT", "MLA_KNOWLEDGE_DIR",
                    "MLA_DATA_DIR"):
            os.environ.pop(key, None)

    def make_old_data(self, data_root, knowledge_root=None):
        """用当前代码造数据，再降回旧版本标记模拟 v1.5.0 旧库。"""
        if knowledge_root:
            os.environ["MLA_KNOWLEDGE_DIR"] = str(knowledge_root)
        store = Store(data_root)
        line = store.create_line("旧业务线", goal="升级后继续干活")
        task = tasks_mod.create_task(
            store, line["id"], "旧任务", goal="升级后不能丢")
        store.write_config(line["id"], {"model": {
            "api_key": FAKE_KEY, "base_url": "https://api.example.com",
            "model": "test-model"}})
        (Path(data_root) / "model_pool.json").write_text(json.dumps({
            "entries": [{"id": "main", "api_key": FAKE_KEY}]}),
            encoding="utf-8")
        source = self.base / "源资料.txt"
        source.write_text("变压器容量选择应预留扩容裕度", encoding="utf-8")
        kb.import_bytes(data_root, source.name, source.read_bytes(),
                        category="电气", source_path=str(source),
                        origin="watch")
        source.unlink()  # 源文件消失：升级绝不能靠重新吸收恢复
        self.downgrade(data_root, knowledge_root)
        return line, task

    def downgrade(self, data_root, knowledge_root=None):
        data_root = Path(data_root)
        conn = sqlite3.connect(data_root / "global.db")
        try:
            conn.execute("DROP TABLE IF EXISTS upgrade_history")
            conn.execute("DELETE FROM global_settings WHERE key='upgrade'")
            conn.execute("PRAGMA user_version=1")
            conn.commit()
        finally:
            conn.close()
        for path in data_root.glob("lines/*/line.db"):
            set_user_version(path, 0)
        kb_root = Path(knowledge_root) if knowledge_root \
            else data_root / "knowledge"
        if (kb_root / "knowledge.db").is_file():
            set_user_version(kb_root / "knowledge.db", 0)
        (data_root / "upgrade-state.json").write_text(json.dumps({
            "last_seen_version": "1.5.0"}), encoding="utf-8")


class TestSeamlessUpgrade(UpgradeCase):
    def test_old_data_migrates_without_reabsorb(self):
        data = self.base / "data"
        line, task = self.make_old_data(data)
        store = Store(data)
        status = store.upgrade_status
        self.assertEqual(VERSION, "1.5.8")
        self.assertTrue(status["migrated_this_start"])
        self.assertTrue(status["show_progress"])
        self.assertEqual(status["from_version"], "1.5.0")
        self.assertFalse(status["reabsorbed"])
        self.assertIn("无需重新吸收", status["message"])
        self.assertTrue(store.schema_backup)
        manifest = json.loads((Path(store.schema_backup)
                               / "manifest.json").read_text())
        kinds = {e["kind"] for e in manifest["entries"]}
        self.assertTrue({"global_db", "line_db", "knowledge_db",
                         "line_config", "model_pool"} <= kinds)
        self.assertEqual(get_user_version(data / "global.db"),
                         SCHEMA_VERSION)
        self.assertEqual(
            get_user_version(data / "lines" / line["id"] / "line.db"),
            LINE_SCHEMA_VERSION)
        self.assertEqual(
            get_user_version(data / "knowledge" / "knowledge.db"), 1)
        self.assertEqual(store.get_line(line["id"])["name"], "旧业务线")
        tasks = tasks_mod.list_tasks(store, line["id"])
        self.assertEqual([t["id"] for t in tasks], [task["id"]])
        self.assertEqual(store.read_config(line["id"])["model"]["api_key"], FAKE_KEY)
        self.assertIn(FAKE_KEY, (data / "model_pool.json").read_text())
        self.assertTrue(kb.search(data, "变压器容量")["hits"])
        self.assertEqual(status["counts_before"]["knowledge_docs"], 1)
        self.assertEqual(status["counts_after"]["knowledge_docs"], 1)
        # 再启动同版本：不重复备份、不再弹迁移进度
        store2 = Store(data)
        self.assertIsNone(store2.schema_backup)
        self.assertFalse(store2.upgrade_status["show_progress"])

    def test_failed_migration_rolls_back(self):
        data = self.base / "data"
        line, _task = self.make_old_data(data)

        def boom(self, path):
            raise RuntimeError("模拟线库迁移失败")

        with mock.patch.object(Store, "_apply_line_migration", boom):
            with self.assertRaisesRegex(RuntimeError, "已自动回滚"):
                Store(data)
        self.assertEqual(get_user_version(data / "global.db"), 1)
        state = json.loads((data / "upgrade-state.json").read_text())
        self.assertEqual(state["last_seen_version"], "1.5.0")
        # 回滚后旧数据仍完整，正常启动可再次迁移成功
        store = Store(data)
        self.assertEqual(store.get_line(line["id"])["name"], "旧业务线")
        self.assertTrue(kb.search(data, "变压器容量")["hits"])
        self.assertEqual(store.read_config(line["id"])["model"]["api_key"], FAKE_KEY)

    def test_fts_rebuilt_from_chunks_not_source(self):
        data = self.base / "data"
        self.make_old_data(data)
        conn = sqlite3.connect(data / "knowledge" / "knowledge.db")
        try:
            conn.execute("DELETE FROM chunks_fts")
            conn.commit()
        finally:
            conn.close()
        store = Store(data)
        self.assertIn("FTS", store.upgrade_status["knowledge"]
                      ["index_action"])
        self.assertFalse(store.upgrade_status["reabsorbed"])
        self.assertTrue(kb.search(data, "变压器容量")["hits"])

    def test_backup_retention_keeps_three(self):
        data = self.base / "data"
        self.make_old_data(data)
        backups = data / "backups"
        backups.mkdir(exist_ok=True)
        for i in range(5):
            old = backups / f"pre-migration-old-{i}"
            old.mkdir()
            (old / "manifest.json").write_text("{}")
            ts = time.time() - (10 - i) * 100
            os.utime(old, (ts, ts))
        store = Store(data)
        kept = [p for p in backups.glob("pre-migration-*") if p.is_dir()]
        self.assertLessEqual(len(kept), 3)
        self.assertTrue(Path(store.schema_backup).is_dir())
        self.assertLessEqual(
            len(store.upgrade_status["retained_backups"]), 3)


class TestNewFolderAdoption(UpgradeCase):
    def test_sibling_old_portable_auto_adopted(self):
        old = self.base / "旧版软件"
        new = self.base / "新版软件"
        appdata = self.base / "appdata"
        old.mkdir(); new.mkdir()
        line, _task = self.make_old_data(old / "data", old / "knowledge")
        (old / "便携模式.txt").write_text("便携", encoding="utf-8")
        os.environ.pop("MLA_KNOWLEDGE_DIR", None)
        os.environ["MLA_PORTABLE_ROOT"] = str(new)
        with mock.patch("app.store.default_data_dir", return_value=appdata):
            store = Store()
        self.assertEqual(store.root, new / "data")
        self.assertTrue((new / "便携模式.txt").is_file())
        self.assertTrue(store.upgrade_status["adoption"]["adopted"])
        self.assertEqual(store.get_line(line["id"])["name"], "旧业务线")
        self.assertTrue(kb.search(store.root, "变压器容量")["hits"])
        self.assertEqual(store.read_config(line["id"])["model"]["api_key"], FAKE_KEY)

    def test_copied_data_without_marker_auto_detected(self):
        old = self.base / "旧版软件"
        new = self.base / "新版软件"
        old.mkdir(); new.mkdir()
        line, _task = self.make_old_data(old / "data", old / "knowledge")
        shutil.copytree(old / "data", new / "data")
        shutil.copytree(old / "knowledge", new / "knowledge")
        os.environ["MLA_PORTABLE_ROOT"] = str(new)
        os.environ["MLA_KNOWLEDGE_DIR"] = str(new / "knowledge")
        store = Store(new / "data")
        self.assertTrue((new / "便携模式.txt").is_file())
        self.assertTrue(store.upgrade_status["adoption"]["adopted"])
        self.assertEqual(store.get_line(line["id"])["name"], "旧业务线")
        self.assertTrue(kb.search(store.root, "变压器容量")["hits"])

    def test_existing_current_data_not_overwritten_by_sibling(self):
        old = self.base / "旧版软件"
        new = self.base / "新版软件"
        appdata = self.base / "appdata"
        old.mkdir(); new.mkdir()
        self.make_old_data(old / "data", old / "knowledge")
        (old / "便携模式.txt").write_text("便携", encoding="utf-8")
        os.environ.pop("MLA_KNOWLEDGE_DIR", None)
        current = Store(appdata)
        current.create_line("当前线")
        os.environ["MLA_PORTABLE_ROOT"] = str(new)
        with mock.patch("app.store.default_data_dir", return_value=appdata):
            store = Store()
        # v1.5.3 默认随软件走：当前本机数据自动复制进新软件文件夹，
        # 同级旧版不合并进来（不覆盖、不重复）。
        self.assertEqual(store.root, new / "data")
        names = [l["name"] for l in store.list_lines()]
        self.assertIn("当前线", names)
        self.assertNotIn("旧业务线", names)


class TestUpgradeWiring(unittest.TestCase):
    def test_frontend_packaging_launcher_wiring(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        build = (ROOT / "packaging/build_portable.py").read_text(
            encoding="utf-8")
        launcher = (ROOT / "packaging/launcher/main.go").read_text(
            encoding="utf-8")
        self.assertIn('id="upgrade-strip"', html)
        self.assertIn("renderUpgradeStatus", js)
        self.assertIn("不用重新吸收", build)
        self.assertIn("同级旧便携文件夹", build)
        self.assertIn("保留最近 3 份", build)
        self.assertIn("数据在本机.txt", launcher)
        self.assertIn("数据随软件走", launcher)


if __name__ == "__main__":
    unittest.main()
