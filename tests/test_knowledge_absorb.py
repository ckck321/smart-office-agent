import os
import pathlib
import tempfile
import time
import unittest

from app import knowledge as kb
from app.errors import ValidationError

ROOT = pathlib.Path(__file__).resolve().parent.parent
# 1x1 PNG
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000a49444154789c6360000000020001e221bc3300000000"
    "49454e44ae426082")


class KnowledgeAbsorbTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name) / "data"
        self.root.mkdir()
        self.src = pathlib.Path(self.td.name) / "资料"
        self.src.mkdir()

    def tearDown(self):
        kb.set_absorb_mode(self.root, {"mode": "manual"})
        self.td.cleanup()

    def test_default_manual_no_auto_scan(self):
        (self.src / "a.txt").write_text("手动默认不自动吸收", encoding="utf-8")
        added = kb.add_source(self.root, {"path": str(self.src),
                                          "confirm": True})
        settings = kb.get_absorb_settings(self.root)
        self.assertEqual(settings["mode"], "manual")
        self.assertFalse(settings["auto"])
        r = kb.scan_all_async(self.root)  # 启动自动入口
        self.assertFalse(r["started"])
        time.sleep(0.2)
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 0)
        # 手动立即吸收才扫
        r2 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r2["added"], 1)

    def test_auto_switch_on_scans_off_stops(self):
        (self.src / "b.txt").write_text("打开自动后搜集", encoding="utf-8")
        kb.add_source(self.root, {"path": str(self.src), "confirm": True})
        r = kb.set_absorb_mode(self.root, {"mode": "auto"})
        self.assertTrue(r["auto"])
        for _ in range(50):
            if kb.list_docs(self.root)["stats"]["docs"] >= 1:
                break
            time.sleep(0.1)
        self.assertGreaterEqual(kb.list_docs(self.root)["stats"]["docs"], 1)
        r2 = kb.set_absorb_mode(self.root, {"mode": "manual"})
        self.assertFalse(r2["auto"])
        self.assertEqual(kb.get_absorb_settings(self.root)["mode"], "manual")
        self.assertFalse(kb.scan_all_async(self.root)["started"])

    def test_full_disk_requires_second_confirm_and_preview(self):
        (self.src / "c.txt").write_text("全盘预览文档", encoding="utf-8")
        (self.src / "图.png").write_bytes(PNG)
        skip = self.src / "Windows"
        skip.mkdir()
        (skip / "sys.txt").write_text("系统目录应避开", encoding="utf-8")
        preview = kb.preview_source(self.root, {"path": str(self.src),
                                                "scope": "full_disk"})
        self.assertEqual(preview["scope"], "full_disk")
        self.assertEqual(preview["total_files"], 2)
        self.assertEqual(preview["images"], 1)
        self.assertEqual(preview["documents"], 1)
        with self.assertRaises(ValidationError):
            kb.add_source(self.root, {"path": "/", "confirm": True,
                                      "scope": "full_disk"})
        # 二次确认后可授权（用临时目录模拟盘根范围逻辑）
        added = kb.add_source(self.root, {
            "path": str(self.src), "confirm": True, "scope": "full_disk",
            "confirm_full_disk": True})
        self.assertEqual(added["scope"], "full_disk")
        r = kb.scan_source(self.root, added["id"])
        self.assertEqual(r["added"], 2)
        self.assertEqual(kb.search(self.root, "系统目录")["hits"], [])

    def test_progress_eta_and_dedupe_hash(self):
        for i in range(3):
            (self.src / f"f{i}.txt").write_text(f"进度文件{i} 内容",
                                                encoding="utf-8")
        (self.src / "副本.txt").write_text("进度文件0 内容", encoding="utf-8")
        added = kb.add_source(self.root, {"path": str(self.src),
                                          "confirm": True})
        r = kb.scan_source(self.root, added["id"])
        self.assertEqual(r["total"], 4)
        self.assertEqual(r["added"], 3)
        self.assertEqual(r["skipped_duplicate"], 1)
        scan = r["scan"]
        for key in ("total", "done", "added", "skipped_duplicate",
                    "failed", "percent", "elapsed_seconds", "eta_seconds"):
            self.assertIn(key, scan)
        # 再吸收：全部跳过不重复
        r2 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r2["added"], 0)
        self.assertEqual(r2["skipped"] + r2["skipped_duplicate"], 4)
        # 内容变化才更新
        (self.src / "f1.txt").write_text("进度文件1 已修改", encoding="utf-8")
        os.utime(self.src / "f1.txt", (2000000000, 2000000000))
        r3 = kb.scan_source(self.root, added["id"])
        self.assertEqual(r3["updated"], 1)

    def test_image_thumb_search_and_ocr_hint(self):
        r = kb.import_bytes(self.root, "配电柜照片.png", PNG,
                            category="工程照片", tags="配电柜")
        self.assertEqual(r["kind"], "image")
        self.assertTrue(r["thumb_name"])
        got = kb.thumb_bytes(self.root, r["id"])
        self.assertTrue(got and got[0])
        hits = kb.search(self.root, "配电柜")["hits"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "配电柜照片")
        stats = kb.list_docs(self.root)["stats"]
        self.assertEqual(stats["images"], 1)
        settings = kb.get_absorb_settings(self.root)
        if not settings["ocr_available"]:
            self.assertIn("RapidOCR", settings["ocr_hint"])

    def test_frontend_wiring(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for marker in ("kb-absorb-auto", "kb-source-scope",
                       "kb-source-confirm-full", "kb-scan-progress",
                       "默认<strong>手动</strong>"):
            self.assertIn(marker, html)
        for marker in ("kbRenderScan", "eta_seconds", "预计剩余",
                       "/api/knowledge/absorb-mode", "kb-thumb"):
            self.assertIn(marker, js)


if __name__ == "__main__":
    unittest.main()
