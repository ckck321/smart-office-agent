"""v1.5.3 极简便携：默认随软件走、自动复制旧数据、一个开关。"""
import os, pathlib, sqlite3, sys, tempfile, unittest
from unittest import mock
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import knowledge as kb, upgrade as up
from app.store import Store

class DefaultPortableTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); base = pathlib.Path(self.td.name)
        self.appdata = base/"AppData"; self.local = self.appdata/"MultiLineAgent"
        (self.local/"knowledge").mkdir(parents=True)
        sqlite3.connect(self.local/"global.db").close()
        sqlite3.connect(self.local/"knowledge"/"knowledge.db").close()
        (self.local/"model_pool.json").write_text('{"x":1}',encoding="utf-8")
        self.software = base/"移动硬盘"/"智能办公室Agent"; self.software.mkdir(parents=True)
        self.env = {"MLA_PORTABLE_ROOT": str(self.software), "APPDATA": str(self.appdata)}
    def tearDown(self): self.td.cleanup()

    def test_default_portable_auto_copies_old_data(self):
        with mock.patch.dict(os.environ, self.env):
            os.environ.pop("MLA_DATA_DIR",None); os.environ.pop("MLA_KNOWLEDGE_DIR",None)
            store = Store()
            self.assertEqual(store.root, self.software/"data")
            self.assertEqual(store.knowledge_root, self.software/"knowledge")
            self.assertTrue((self.software/"data"/"model_pool.json").is_file())
            # 原数据保留（复制不是迁移）
            self.assertTrue((self.local/"global.db").is_file())
            st = kb.storage_status(store.root)
            self.assertTrue(st["follow_software"])
            self.assertEqual(st["summary"], "数据随软件走：软件文件夹")

    def test_existing_software_data_not_overwritten_or_merged(self):
        (self.software/"data").mkdir(); (self.software/"knowledge").mkdir()
        (self.software/"data"/"keep.txt").write_text("keep",encoding="utf-8")
        (self.software/"data"/"global.db").write_bytes(b"new-db")
        (self.software/"knowledge"/"knowledge.db").write_bytes(b"new-kb")
        with mock.patch.dict(os.environ, self.env):
            data, kbdir, info = up.ensure_default_portable(self.software)
            self.assertEqual(info["copied_files"], 0)
            self.assertEqual((self.software/"data"/"keep.txt").read_text(encoding="utf-8"),"keep")

    def test_switch_off_uses_local_and_on_restores(self):
        with mock.patch.dict(os.environ, self.env):
            os.environ.pop("MLA_KNOWLEDGE_DIR",None)
            r = kb.migrate_storage(self.software/"data", {"mode":"appdata"})
            self.assertFalse(r["follow_software"])
            self.assertTrue((self.software/up.LOCAL_MARKER).is_file())
            self.assertFalse(up.follow_software(self.software))
            data, _, _ = up.ensure_default_portable(self.software)
            self.assertEqual(data, self.local)
            r2 = kb.migrate_storage(self.local, {"follow_software": True})
            self.assertTrue(r2["follow_software"])
            self.assertTrue(up.follow_software(self.software))

    def test_frontend_single_switch(self):
        html=(ROOT/"static/index.html").read_text(encoding="utf-8")
        js=(ROOT/"static/app.js").read_text(encoding="utf-8")
        self.assertIn("数据随软件走（移动硬盘）", html)
        self.assertIn("kb-follow-software", html)
        self.assertNotIn("kb-to-portable", html+js)
        self.assertNotIn("迁移到便携模式", html+js)
        self.assertIn("follow_software", js)

if __name__=="__main__": unittest.main()
