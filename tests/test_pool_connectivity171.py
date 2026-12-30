import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import model_pool as mp
from app import server
from app.server import App, setup_status
from app.store import Store

ROOT = Path(__file__).resolve().parent.parent
ENTRY = {"name": "AMD Radeon Cloud", "kind": "free",
         "provider_key": "amd_radeon",
         "base_url": "https://developer.amd.com.cn/radeon/api/v1",
         "model": "DeepSeek-V4-Flash", "api_key": "rc-test-key",
         "priority": 10}


class PoolConnectivity171Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "data")
        self.app = App(store=self.store, project_root=ROOT)

    def tearDown(self):
        self.tmp.cleanup()

    def _check(self, status):
        return next(c for c in status["checks"] if c["id"] == "model_api")

    def test_saved_untested_shows_saved_not_no_line(self):
        mp.save_entry(self.store.root, dict(ENTRY))
        row = self._check(setup_status(self.store, ROOT))
        self.assertFalse(row["ok"])
        self.assertEqual(row["connectivity_status"], "saved_untested")
        self.assertIn("已保存", row["detail"])
        self.assertNotIn("尚无一条线", row["detail"])
        self.assertEqual(row["action"]["type"], "test_pool_entry")

    def test_save_auto_tests_and_syncs_to_unverified_line(self):
        line = self.store.create_line(name="业务线", template="blank")
        with mock.patch.object(server, "check_model",
                               return_value={"ok": True,
                                             "detail": "连通成功"}):
            pool = self.app.save_model_pool_entry(dict(ENTRY))
        self.assertTrue(pool["connectivity_result"]["ok"])
        self.assertEqual(pool["connectivity_result"]["synced_lines"],
                         ["业务线"])
        full = self.store.get_line(line["id"])
        self.assertTrue(full["model"]["verified"])
        self.assertEqual(full["model"]["model"], "DeepSeek-V4-Flash")
        row = self._check(setup_status(self.store, ROOT))
        self.assertTrue(row["ok"])

    def test_save_failed_keeps_saved_with_reason(self):
        with mock.patch.object(
                server, "check_model",
                return_value={"ok": False,
                              "detail": "模型服务返回 HTTP 401（鉴权失败）"}):
            pool = self.app.save_model_pool_entry(dict(ENTRY))
        self.assertFalse(pool["connectivity_result"]["ok"])
        entry = pool["entries"][0]
        self.assertTrue(entry["has_api_key"])
        self.assertEqual(entry["connectivity_status"], "failed")
        self.assertIn("401", entry["connectivity_detail"])
        row = self._check(setup_status(self.store, ROOT))
        self.assertEqual(row["connectivity_status"], "failed")
        self.assertIn("已保存", row["detail"])
        self.assertIn("401", row["detail"])

    def test_pool_ok_without_line_passes_and_new_line_autofills(self):
        with mock.patch.object(server, "check_model",
                               return_value={"ok": True,
                                             "detail": "连通成功"}):
            self.app.save_model_pool_entry(dict(ENTRY))
        row = self._check(setup_status(self.store, ROOT))
        self.assertTrue(row["ok"])
        self.assertIn("检测通过", row["detail"])
        line = self.app.create_line({"name": "新线", "template": "blank"})
        self.assertTrue(line["model"]["verified"])
        self.assertEqual(line["model"]["model"], "DeepSeek-V4-Flash")

    def test_one_click_retest_after_failure(self):
        with mock.patch.object(server, "check_model",
                               return_value={"ok": False,
                                             "detail": "HTTP 429 限速"}):
            pool = self.app.save_model_pool_entry(dict(ENTRY))
        entry_id = pool["entries"][0]["id"]
        with mock.patch.object(server, "check_model",
                               return_value={"ok": True,
                                             "detail": "连通成功"}):
            pool = self.app.test_model_pool_entry(entry_id)
        self.assertTrue(pool["connectivity_result"]["ok"])
        self.assertEqual(pool["entries"][0]["connectivity_status"], "ok")


if __name__ == "__main__":
    unittest.main()
