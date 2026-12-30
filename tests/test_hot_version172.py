import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
class TestHotVersion172(unittest.TestCase):
    def test_launcher_accepts_newer_backend(self):
        s=(ROOT/'packaging/launcher/main.go').read_text()
        self.assertIn('func backendAcceptable',s)
        self.assertIn('!semverGreater(appVersion, version)',s)
        self.assertNotIn('h.Version != appVersion',s)
        self.assertIn('接受热升级新版后端',s)
        self.assertIn('w.SetTitle(appName + " v" + b.version)',s)
        self.assertIn('monitorBackend',s)
        self.assertIn('日志尾部',s)
    def test_update_uses_effective_version(self):
        s=(ROOT/'packaging/launcher/update.go').read_text()
        self.assertEqual(s.count('semverGreater(m.Version, effectiveVersion())'),2)
if __name__=='__main__':unittest.main()
