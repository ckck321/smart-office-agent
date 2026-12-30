"""v1.6.3 重启后打不开/双击无反应自愈回归。"""
import pathlib, unittest
ROOT = pathlib.Path(__file__).resolve().parent.parent
class StartupRepair163(unittest.TestCase):
    def read(self, rel): return (ROOT/rel).read_text(encoding="utf-8")
    def test_mutex_handle_closed_on_exists(self):
        s=self.read("packaging/launcher/startup.go")
        self.assertIn("closeHandle.Call(h)", s)
        self.assertIn("wakeAppWindow", s)
        self.assertIn("findShellProcesses", s)
        self.assertIn("cleanupStaleState", s)
        self.assertIn("一键修复", s)
        self.assertIn("logFilePath", s)
    def test_main_integration(self):
        s=self.read("packaging/launcher/main.go")
        self.assertIn("--repair", s)
        self.assertIn("cleanupStaleState()", s)
        self.assertIn("attempts >= 3", s)
        self.assertNotIn("deadline := time.Now().Add(15 * time.Second)", s)
    def test_integrity_and_stale_lock(self):
        s=self.read("packaging/launcher/update.go")
        self.assertIn('"MZ"', s); self.assertIn('"PK"', s)
        self.assertIn("processIsApp(lockOwnerPid(lock))", s)
        self.assertIn("recover-extract", s)
    def test_repair_entry_packaged(self):
        s=self.read("packaging/build_portable.py")
        self.assertIn("一键修复.vbs", s)
        self.assertIn("--repair", s)
if __name__=="__main__": unittest.main()
