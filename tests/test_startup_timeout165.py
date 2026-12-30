"""v1.6.5 启动超时合并修复：120秒等待/进度/延期/端口残留。"""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
class Startup165(unittest.TestCase):
    def test_launcher_120s_progress_window_first(self):
        s=(ROOT/"packaging/launcher/main.go").read_text(encoding="utf-8")
        self.assertIn("backendReadyTimeout = 120 * time.Second",s)
        self.assertIn("服务 120 秒内未就绪",s)
        self.assertNotIn("服务 30 秒内未就绪",s)
        self.assertIn("onBackendProgress",s)
        self.assertIn('id="status"',s)
        self.assertIn("窗口先打开显示启动进度",s)
    def test_port_residual_cleanup(self):
        s=(ROOT/"packaging/launcher/main.go").read_text(encoding="utf-8")
        self.assertIn("8765 残留占用清理",s)
        self.assertIn("killResidualBackends()",s)
    def test_backend_deferred_background_retry(self):
        s=(ROOT/"app/store.py").read_text(encoding="utf-8")
        self.assertIn("_deferred_upgrade_retry",s)
        self.assertIn('"MLA_UPGRADE_LOCK_ATTEMPTS", "2"',s)
if __name__=="__main__": unittest.main()
