"""v1.6.2 立即重启更新没反应回归测试。"""
import json, tempfile, unittest
from pathlib import Path
from app import updater
from app.errors import ValidationError

ROOT = Path(__file__).resolve().parent.parent

class RestartUpdate162(unittest.TestCase):
    def test_request_restart_atomic_and_content(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "update-pending.json").write_text(
                json.dumps({"version": "v1.6.2"}), encoding="utf-8")
            r = updater.request_restart(root, root=root)
            self.assertTrue(r["ok"]); self.assertEqual(r["version"], "v1.6.2")
            req = json.loads((root / "update-restart-request.json")
                             .read_text(encoding="utf-8"))
            self.assertEqual(req["version"], "v1.6.2")
            self.assertIn("requested_epoch", req)
            self.assertFalse((root / "update-restart-request.json.tmp").exists())
            self.assertIn("关闭窗口再重新打开", r["message"])

    def test_request_restart_no_pending_plain_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValidationError):
                updater.request_restart(Path(d), root=Path(d))

    def test_launcher_terminate_on_main_thread(self):
        go = (ROOT / "packaging/launcher/main.go").read_text(encoding="utf-8")
        # 根因回归：必须 Dispatch 到主线程 Terminate，禁止监视线程直调
        self.assertIn("w.Dispatch(func() { w.Terminate() })", go)
        self.assertNotIn("\t\t\t\tw.Terminate()", go)
        self.assertIn("restartForUpdate atomic.Bool", go)
        self.assertIn("consumeRestartRequest()", go)  # Edge 回退也响应
        self.assertIn("relaunchForUpdate(b)", go)

    def test_frontend_immediate_feedback_and_fallback(self):
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for needle in ("正在重启更新…", "再试一次重启更新",
                       "窗口还没重开", "updateCenterBound",
                       "timeoutMs: 10000"):
            self.assertIn(needle, js)

if __name__ == "__main__":
    unittest.main()
