import io
import json
import os
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

from app import knowledge as kb
from app.errors import ValidationError

ROOT = pathlib.Path(__file__).resolve().parent.parent


def make_docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   f"<w:document><w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
                   "</w:document>")
    return buf.getvalue()


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name) / "data"
        self.root.mkdir()

    def tearDown(self):
        self.td.cleanup()

    def test_import_search_citation_and_dedupe(self):
        doc = "变压器容量选择：负荷率宜控制在百分之七十五以内，预留扩容。"
        r = kb.import_bytes(self.root, "电气规范.txt", doc.encode(),
                            category="电气规范", tags="变压器")
        self.assertFalse(r["duplicate"])
        self.assertGreaterEqual(r["chunks"], 1)
        dup = kb.import_bytes(self.root, "副本.txt", doc.encode())
        self.assertTrue(dup["duplicate"])
        hits = kb.search(self.root, "变压器容量")["hits"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "电气规范")
        text, note, cites = kb.context_text(self.root, "变压器负荷率")
        self.assertIn("[知识库1《电气规范》", text)
        self.assertEqual(cites[0]["title"], "电气规范")
        miss = kb.search(self.root, "火星基地建设")
        self.assertEqual(miss["hits"], [])
        self.assertIn("补充", miss["note"])

    def test_docx_extract_and_sensitive_excluded_for_free(self):
        kb.import_bytes(self.root, "报价规则.docx",
                        make_docx("内部报价底价不得低于成本价百分之五"),
                        category="销售", sensitive=True)
        self.assertTrue(kb.search(self.root, "报价底价")["hits"])
        self.assertEqual(kb.search(self.root, "报价底价",
                                   include_sensitive=False)["hits"], [])
        text, _, _ = kb.context_text(self.root, "报价底价",
                                     include_sensitive=False)
        self.assertEqual(text, "")

    def test_watch_source_requires_confirm_and_incremental(self):
        src = pathlib.Path(self.td.name) / "资料"
        src.mkdir()
        (src / "制度.md").write_text("报销需发票与审批单齐全", encoding="utf-8")
        with self.assertRaises(ValidationError):
            kb.add_source(self.root, {"path": str(src)})
        with self.assertRaises(ValidationError):
            kb.add_source(self.root, {"path": "/", "confirm": True})
        added = kb.add_source(self.root, {"path": str(src), "confirm": True,
                                          "category": "行政"})
        r1 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r1["added"], 1)
        r2 = kb.scan_source(self.root, added["id"])
        self.assertEqual((r2["added"], r2["skipped"]), (0, 1))
        (src / "制度.md").write_text("报销需发票审批单与行程单齐全",
                                     encoding="utf-8")
        os.utime(src / "制度.md", (2000000000, 2000000000))
        r3 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r3["updated"], 1)
        self.assertTrue(kb.search(self.root, "行程单")["hits"])
        (src / "制度.md").unlink()
        r4 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r4["missing"], 1)
        self.assertEqual(kb.search(self.root, "行程单")["hits"], [])

    def test_portable_migration_relative_and_strip_keys(self):
        portable = pathlib.Path(self.td.name) / "软件文件夹"
        portable.mkdir()
        (self.root / "model_pool.json").write_text(
            json.dumps({"entries": [{"api_key": "sk-secret-value"}]}),
            encoding="utf-8")
        kb.import_bytes(self.root, "手册.txt", "设备巡检每日两次".encode())
        with mock.patch.dict(os.environ,
                             {"MLA_PORTABLE_ROOT": str(portable)}):
            r = kb.migrate_storage(self.root, {"mode": "portable",
                                               "strip_keys": True})
            self.assertTrue(r["restart_required"])
            self.assertTrue((portable / "便携模式.txt").is_file())
            self.assertTrue((portable / "knowledge" / "knowledge.db")
                            .is_file())
            copied = json.loads((portable / "data" / "model_pool.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(copied["entries"][0]["api_key"], "")
            # 换盘符模拟：知识库目录指向新位置仍可检索
            with mock.patch.dict(
                    os.environ,
                    {"MLA_KNOWLEDGE_DIR": str(portable / "knowledge")}):
                self.assertTrue(kb.search(self.root, "设备巡检")["hits"])
            back = kb.migrate_storage(portable / "data",
                                      {"mode": "appdata"})
            self.assertTrue(back["restart_required"])
            self.assertFalse((portable / "便携模式.txt").exists())

    def test_frontend_and_packaging_wiring(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        build = (ROOT / "packaging/build_portable.py").read_text(
            encoding="utf-8")
        launcher = (ROOT / "packaging/launcher/main.go").read_text(
            encoding="utf-8")
        self.assertIn('data-view="knowledge"', html)
        self.assertIn("kb-drop", html)
        self.assertIn("loadKnowledge", js)
        self.assertIn("knowledge_readme", build)
        self.assertIn("MLA_KNOWLEDGE_DIR", launcher)
        self.assertIn("数据在本机.txt", launcher)


if __name__ == "__main__":
    unittest.main()
