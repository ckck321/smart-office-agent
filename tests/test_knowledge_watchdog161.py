"""v1.6.1 吸收看门狗：单文件超时跳过、阶段切换、心跳、暂停恢复。"""
import os
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from app import knowledge as kb

ROOT = pathlib.Path(__file__).resolve().parent.parent
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000a49444154789c6360000000020001e221bc3300000000"
    "49454e44ae426082")


class KnowledgeWatchdogTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name) / "data"
        self.root.mkdir()
        self.src = pathlib.Path(self.td.name) / "资料"
        self.src.mkdir()
        kb.set_absorb_mode(self.root, {"mode": "manual"})

    def tearDown(self):
        kb._scan_control["pause"].clear()
        kb._scan_control["cancel"].clear()
        kb.set_absorb_mode(self.root, {"mode": "manual"})
        self.td.cleanup()

    def _add(self):
        return kb.add_source(
            self.root, {"path": str(self.src), "confirm": True})["id"]

    def test_stuck_document_times_out_and_phase_switches_to_images(self):
        (self.src / "a正常.txt").write_text("正常文档", encoding="utf-8")
        (self.src / "z卡死.txt").write_text("卡死文档", encoding="utf-8")
        (self.src / "照片.png").write_bytes(PNG)
        original = kb._prepare_file_local

        def slow(path, category, tags, source_path):
            if pathlib.Path(path).name == "z卡死.txt":
                time.sleep(2)
            return original(path, category, tags, source_path)

        with mock.patch.dict(
                os.environ, {"MLA_KB_FILE_TIMEOUT_SECONDS": "0.2"}), \
                mock.patch.object(kb, "_prepare_file_local", slow):
            result = kb.scan_source(self.root, self._add())
        self.assertEqual(result["timed_out"], 1)
        self.assertEqual(result["added"], 2)  # 正常文档 + 图片
        self.assertEqual(result["pending_ocr"], 1)
        scan = result["scan"]
        self.assertEqual(scan["documents_done"], 2)
        self.assertEqual(scan["images_done"], 1)
        self.assertEqual(scan["timed_out"], 1)
        self.assertIn("z卡死.txt", scan["last_timeout_file"])
        self.assertTrue(scan["heartbeat_at"])
        self.assertTrue(scan["last_progress_at"])
        self.assertTrue(any(f.get("timeout")
                            for f in result["failures"]))

    def test_subprocess_worker_prepares_large_file(self):
        big = self.src / "大文档.txt"
        big.write_text("大文档内容\n" * 500_000, encoding="utf-8")
        self.assertGreater(big.stat().st_size, kb.SUBPROCESS_MIN_BYTES)
        result = kb.scan_source(self.root, self._add())
        self.assertEqual(result["added"], 1)
        self.assertTrue(kb.search(self.root, "大文档内容")["hits"])
        leftovers = list((kb.knowledge_dir(self.root) / "files").glob(
            ".absorb-tmp-*"))
        self.assertEqual(leftovers, [])

    def test_pause_then_resume_recovers(self):
        for i in range(4):
            (self.src / f"文档{i}.txt").write_text(
                f"暂停恢复内容{i}", encoding="utf-8")
        original = kb._prepare_file_local

        def slow(path, category, tags, source_path):
            time.sleep(0.35)
            return original(path, category, tags, source_path)

        with mock.patch.object(kb, "_prepare_file_local", slow):
            started = kb.scan_source_async(self.root, self._add())
            self.assertTrue(started["started"])
            time.sleep(0.15)
            paused = kb.control_scan("pause", self.root)
            self.assertTrue(paused["scan"]["paused"])
            time.sleep(0.5)
            self.assertTrue(kb._scan_state["paused"])
            resumed = kb.control_scan("resume", self.root)
            self.assertFalse(resumed["scan"]["paused"])
            for _ in range(100):
                if not kb._scan_state.get("running"):
                    break
                time.sleep(0.1)
        self.assertFalse(kb._scan_state.get("running"))
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 4)

    def test_resume_restarts_when_thread_gone(self):
        (self.src / "续吸.txt").write_text("线程消失后续吸", encoding="utf-8")
        source_id = self._add()
        kb._scan_state.update(running=False, paused=True,
                              source_id=source_id, status="paused")
        kb._persist_scan_job(self.root, status="paused")
        result = kb.control_scan("resume", self.root)
        self.assertTrue(result["resumed"])
        for _ in range(100):
            if not kb._scan_state.get("running"):
                break
            time.sleep(0.1)
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 1)

    def test_frontend_watchdog_markers(self):
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for marker in ("current_elapsed_seconds", "heartbeat_at",
                       "watchdog_status", "timed_out", "stalled",
                       "先点「暂停」再点「继续」"):
            self.assertIn(marker, js)


if __name__ == "__main__":
    unittest.main()
