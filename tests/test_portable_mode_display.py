"""v1.5.2 便携模式判定修复：按实际路径，不按环境变量存在与否。"""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import knowledge as kb  # noqa: E402


class PortableModeDisplayTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.td.name)
        self.appdata = base / "AppData" / "Roaming" / "MultiLineAgent"
        self.appdata.mkdir(parents=True)
        self.software = base / "软件文件夹"
        self.software.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_unmigrated_is_appdata_even_with_portable_root(self):
        # 复现用户截图：启动器设了 MLA_PORTABLE_ROOT，
        # 但数据仍在 AppData，未迁移必须如实显示本机模式。
        with mock.patch.dict(os.environ,
                             {"MLA_PORTABLE_ROOT": str(self.software)},
                             clear=False):
            os.environ.pop("MLA_KNOWLEDGE_DIR", None)
            st = kb.storage_status(self.appdata)
        self.assertEqual(st["mode"], "appdata")
        self.assertTrue(st["follow_software"])
        self.assertIn("数据随软件走", st["summary"])
        self.assertIn("软件文件夹", st["data_dir_display"])
        self.assertTrue(st["can_migrate_to_portable"])
        self.assertFalse(st["can_switch_to_appdata"])

    def test_migrated_is_portable_with_relative_display(self):
        data = self.software / "data"; data.mkdir()
        kbdir = self.software / "knowledge"; kbdir.mkdir()
        env = {"MLA_PORTABLE_ROOT": str(self.software),
               "MLA_KNOWLEDGE_DIR": str(kbdir)}
        with mock.patch.dict(os.environ, env):
            st = kb.storage_status(data)
            self.assertEqual(kb.list_docs(data)["portable"], True)
        self.assertEqual(st["mode"], "portable")
        self.assertEqual(st["summary"], "数据随软件走：软件文件夹")
        self.assertIn("软件文件夹", st["data_dir_display"])
        self.assertIn("data", st["data_dir_display"])
        self.assertIn("knowledge", st["knowledge_dir_display"])
        self.assertFalse(st["can_migrate_to_portable"])
        self.assertTrue(st["can_switch_to_appdata"])

    def test_mixed_paths_reported_honestly(self):
        data = self.software / "data"; data.mkdir()
        with mock.patch.dict(os.environ,
                             {"MLA_PORTABLE_ROOT": str(self.software)},
                             clear=False):
            os.environ.pop("MLA_KNOWLEDGE_DIR", None)
            # data 在软件文件夹、knowledge 未指向软件文件夹 knowledge/
            # （默认落在 data/knowledge）=> 如实报 mixed
            self.assertEqual(kb.storage_status(data)["mode"], "mixed")
            # knowledge 指回 AppData => mixed
            with mock.patch.dict(
                    os.environ,
                    {"MLA_KNOWLEDGE_DIR": str(self.appdata / "knowledge")}):
                st = kb.storage_status(data)
        self.assertEqual(st["mode"], "mixed")
        self.assertTrue(st["can_migrate_to_portable"])
        self.assertTrue(st["can_switch_to_appdata"])

    def test_migrate_noop_when_already_in_mode(self):
        with mock.patch.dict(os.environ,
                             {"MLA_PORTABLE_ROOT": str(self.software)},
                             clear=False):
            os.environ.pop("MLA_KNOWLEDGE_DIR", None)
            r = kb.migrate_storage(self.appdata, {"mode": "appdata"})
            self.assertFalse(r["restart_required"])
            data = self.software / "data"; data.mkdir(exist_ok=True)
            (self.software / "knowledge").mkdir(exist_ok=True)
            with mock.patch.dict(
                    os.environ,
                    {"MLA_KNOWLEDGE_DIR": str(self.software / "knowledge")}):
                r2 = kb.migrate_storage(data, {"mode": "portable"})
            self.assertFalse(r2["restart_required"])

    def test_frontend_button_states_wired(self):
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        self.assertIn("数据随软件走（移动硬盘）", html)
        self.assertIn("kb-follow-software", js)
        self.assertIn("follow_software", js)
        self.assertNotIn("kb-to-portable", html + js)

if __name__ == "__main__":
    unittest.main()
