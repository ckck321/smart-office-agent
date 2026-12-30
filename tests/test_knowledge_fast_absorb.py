import pathlib
import tempfile
import time
import unittest

from app import knowledge as kb

ROOT = pathlib.Path(__file__).resolve().parent.parent
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000a49444154789c6360000000020001e221bc3300000000"
    "49454e44ae426082")


class KnowledgeFastAbsorbTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name) / "data"
        self.root.mkdir()
        self.src = pathlib.Path(self.td.name) / "资料"
        self.src.mkdir()

    def tearDown(self):
        kb.set_absorb_mode(self.root, {"mode": "manual"})
        self.td.cleanup()

    def _sdk_tree(self):
        res = (self.src / "Android" / "platforms" / "android-34" /
               "data" / "res" / "drawable-xhdpi")
        res.mkdir(parents=True)
        for i in range(30):
            (res / f"btn_{i}.png").write_bytes(PNG + bytes([i]))
        nm = self.src / "项目" / "node_modules" / "pkg"
        nm.mkdir(parents=True)
        (nm / "readme.md").write_text("依赖文档不应吸收", encoding="utf-8")
        build = self.src / "项目" / "build"
        build.mkdir(parents=True)
        (build / "out.txt").write_text("构建产物不应吸收", encoding="utf-8")

    def test_smart_exclude_default_and_toggle(self):
        self._sdk_tree()
        (self.src / "报价单.txt").write_text("真实报价资料", encoding="utf-8")
        self.assertTrue(kb.get_absorb_settings(self.root)["smart_exclude"])
        preview = kb.preview_source(
            self.root, {"path": str(self.src), "scope": "folder"})
        self.assertEqual(preview["total_files"], 1)
        self.assertGreaterEqual(preview["smart_excluded_dirs"], 2)
        added = kb.add_source(self.root, {"path": str(self.src),
                                          "confirm": True})
        r = kb.scan_source(self.root, added["id"])
        self.assertEqual(r["added"], 1)
        self.assertGreaterEqual(r["smart_excluded_dirs"], 2)
        self.assertEqual(kb.search(self.root, "依赖文档")["hits"], [])
        # 关掉智能排除后可吸收 SDK/依赖（增量补上）
        kb.set_absorb_mode(self.root, {"smart_exclude": False})
        self.assertFalse(kb.get_absorb_settings(self.root)["smart_exclude"])
        preview2 = kb.preview_source(
            self.root, {"path": str(self.src), "scope": "folder"})
        self.assertGreater(preview2["total_files"], 30)

    def test_documents_first_images_deferred_ocr(self):
        (self.src / "a照片.png").write_bytes(PNG)
        (self.src / "z文档.txt").write_text("文档优先内容", encoding="utf-8")
        added = kb.add_source(self.root, {"path": str(self.src),
                                          "confirm": True})
        r = kb.scan_source(self.root, added["id"])
        self.assertEqual(r["added"], 2)
        self.assertEqual(r["pending_ocr"], 1)
        scan = r["scan"]
        self.assertEqual(scan["documents_total"], 1)
        self.assertEqual(scan["images_total"], 1)
        self.assertIn("eta_seconds", scan)
        docs = kb.list_docs(self.root)["docs"]
        img = [d for d in docs if d["kind"] == "image"][0]
        self.assertEqual(img["status"], "pending_ocr")
        self.assertEqual(img["thumb_name"], "")
        # 待 OCR 图片按文件名可检索
        self.assertTrue(kb.search(self.root, "a照片")["hits"])
        stats = kb.list_docs(self.root)["stats"]
        self.assertEqual(stats["pending_ocr"], 1)
        # 再吸收不重复
        r2 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r2["added"], 0)

    def test_resume_incomplete_after_restart(self):
        (self.src / "续吸.txt").write_text("重启续吸内容", encoding="utf-8")
        added = kb.add_source(self.root, {"path": str(self.src),
                                          "confirm": True})
        # 模拟更新重启打断：持久化未完成任务
        kb._scan_state.update(source_id=added["id"], total=1, done=0,
                              status="running", mode="manual")
        kb._persist_scan_job(self.root, status="running")
        r = kb.resume_incomplete_scan(self.root)
        self.assertTrue(r["started"])
        for _ in range(50):
            if kb.list_docs(self.root)["stats"]["docs"] >= 1:
                break
            time.sleep(0.1)
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 1)
        # 完成后不再续吸
        for _ in range(50):
            if not kb._scan_state.get("running"):
                break
            time.sleep(0.1)
        self.assertFalse(kb.resume_incomplete_scan(self.root)["started"])

    def test_frontend_smart_toggle(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        self.assertIn("kb-smart-exclude", html)
        self.assertIn("智能排除 SDK/缓存/依赖", html)
        self.assertIn("smart_excluded_dirs", js)
        self.assertIn("phase_label", js)


if __name__ == "__main__":
    unittest.main()
