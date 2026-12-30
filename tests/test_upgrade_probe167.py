import json, os, sqlite3, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

class UpgradeProbe167(unittest.TestCase):
    def test_exclusive_lock_interface_opens_within_deadline(self):
        """独占锁不释放，界面也必须在硬截止后打开（health ready）。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); (root / 'lines').mkdir()
            db = root / 'global.db'
            c = sqlite3.connect(db)
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('create table lines(id text)'); c.commit()
            c.execute('BEGIN EXCLUSIVE'); c.execute("insert into lines values('x')")
            env = dict(os.environ, MLA_DISABLE_SCHEDULER='1')
            proc = subprocess.Popen([sys.executable, 'run.py', '--port', '18767',
                                     '--data-dir', str(root)], cwd=ROOT, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                start = time.time(); health = None
                while time.time() - start < 15:
                    try:
                        with urllib.request.urlopen('http://127.0.0.1:18767/api/health', timeout=1) as r:
                            health = json.load(r)
                    except urllib.error.HTTPError as e:
                        health = json.load(e)
                    except Exception:
                        time.sleep(.2); continue
                    if health.get('ready'):
                        break
                    time.sleep(.3)
                self.assertIsNotNone(health)
                self.assertTrue(health['ready'], f"锁未释放界面未打开: {health}")
                self.assertEqual(health['version'], '1.7.2')
                self.assertLess(time.time() - start, 12)
                # 首页可打开
                with urllib.request.urlopen('http://127.0.0.1:18767/', timeout=3) as r:
                    self.assertEqual(r.status, 200)
            finally:
                proc.terminate()
                try: proc.wait(timeout=5)
                except Exception: proc.kill()
                c.rollback(); c.close()

    def test_fast_inspect_header_only_and_launcher_repair(self):
        from app import upgrade as u
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / 'x.db'
            conn = sqlite3.connect(db); conn.execute('create table docs(id text)')
            conn.execute('PRAGMA user_version=1'); conn.commit(); conn.close()
            info = u.inspect_db_fast(db, 'docs')
            self.assertEqual(info['user_version'], 1)
            self.assertTrue(info['has_marker'])
        store = (ROOT / 'app/store.py').read_text()
        self.assertIn('_run_upgrade_deadline', store)
        self.assertIn('MLA_UPGRADE_DEADLINE_SECONDS', store)
        self.assertNotIn('PRAGMA journal_mode=WAL")\n                        except', store)
        main = (ROOT / 'packaging/launcher/main.go').read_text()
        startup = (ROOT / 'packaging/launcher/startup.go').read_text()
        self.assertIn('repairing.CompareAndSwap', main)
        self.assertIn('cleanupStaleWalShm', startup)
        self.assertIn('锁持有者', startup)

if __name__ == '__main__':
    unittest.main()
