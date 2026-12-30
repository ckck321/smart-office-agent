import pathlib
import sqlite3
import tempfile
import threading
import time
import unittest

from app import knowledge as kb

ROOT = pathlib.Path(__file__).resolve().parent.parent


class KnowledgeRepair159Test(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name) / "data"
        self.root.mkdir()
        kb.import_bytes(self.root, "报价.txt", "变压器报价资料".encode())

    def tearDown(self):
        self.td.cleanup()

    def test_read_during_write_transaction_wal(self):
        # 复现用户截图根因：吸收批量事务持写锁时旧版读接口 DDL 抢锁
        # 报 OperationalError。WAL+纯读不写后应直接读到。
        db = self.root / "knowledge" / "knowledge.db"
        writer = sqlite3.connect(str(db))
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE docs SET title=title")
        try:
            data = kb.list_docs(self.root)
            self.assertEqual(data["stats"]["docs"], 1)
            self.assertTrue(kb.search(self.root, "变压器")["hits"])
        finally:
            writer.rollback(); writer.close()

    def test_locked_retries_then_plain_error(self):
        db = self.root / "knowledge" / "knowledge.db"
        # 切回 DELETE 模拟不支持 WAL 的移动介质 + 独占锁
        c = sqlite3.connect(str(db)); c.execute("PRAGMA journal_mode=DELETE"); c.close()
        locker = sqlite3.connect(str(db), check_same_thread=False)
        locker.execute("BEGIN EXCLUSIVE")
        locker.execute("UPDATE docs SET title=title")
        release = threading.Timer(1.2, locker.rollback)
        release.start()
        try:
            # 锁在重试窗口内释放 -> 自动恢复，不报错
            self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 1)
        finally:
            release.cancel()
            try: locker.rollback()
            except sqlite3.Error: pass
            locker.close()

    def test_repair_rebuilds_fts_and_backs_up(self):
        db = self.root / "knowledge" / "knowledge.db"
        c = sqlite3.connect(str(db))
        c.execute("DELETE FROM chunks_fts"); c.commit(); c.close()
        r = kb.repair_knowledge(self.root)
        self.assertTrue(r["ok"])
        self.assertTrue(pathlib.Path(r["backup"]).is_file())
        self.assertTrue(kb.search(self.root, "变压器")["hits"])
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 1)

    def test_repair_corrupt_db_preserves_and_rebuilds_from_copies(self):
        db = self.root / "knowledge" / "knowledge.db"
        for suffix in ("-wal", "-shm"):
            f = pathlib.Path(str(db) + suffix)
            if f.exists(): f.unlink()
        db.write_bytes(b"not a sqlite database" * 100)
        r = kb.repair_knowledge(self.root)
        self.assertTrue(r["ok"])
        self.assertTrue(list((self.root / "knowledge").glob(
            "knowledge-broken-*.db")))
        self.assertEqual(kb.list_docs(self.root)["stats"]["docs"], 1)

    def test_ui_repair_button_and_plain_error(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("一键修复知识库", js)
        self.assertIn("/api/knowledge/repair", js)
        self.assertIn("资料没有丢失", js)
        server = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn("repair_available", server)


if __name__ == "__main__":
    unittest.main()
