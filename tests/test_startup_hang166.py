import json, os, socket, sqlite3, subprocess, sys, tempfile, threading, time, unittest, urllib.request, urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
class StartupHang166(unittest.TestCase):
 def test_health_probe_before_store_ready_and_locked_db(self):
  with tempfile.TemporaryDirectory() as td:
   root=Path(td); (root/'lines').mkdir()
   # create + lock global db exclusively from another connection
   db=root/'global.db'; c=sqlite3.connect(db); c.execute('create table lines(id text)'); c.commit(); c.execute('BEGIN EXCLUSIVE'); c.execute("insert into lines values('x')")
   env=dict(os.environ, MLA_DISABLE_SCHEDULER='1')
   proc=subprocess.Popen([sys.executable,'run.py','--port','18765','--data-dir',str(root)],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
   try:
    deadline=time.time()+10; health=None
    while time.time()<deadline:
     try:
      with urllib.request.urlopen('http://127.0.0.1:18765/api/health',timeout=1) as r: health=json.load(r)
     except urllib.error.HTTPError as e: health=json.load(e)
     except Exception: time.sleep(.2); continue
     break
    self.assertIsNotNone(health); self.assertEqual(health['version'],'1.6.7'); self.assertIn('stage',health)
    # release lock, eventually ready (deferred migration)
    time.sleep(8); c.rollback(); c.close()
    deadline=time.time()+20
    while time.time()<deadline:
     try:
      with urllib.request.urlopen('http://127.0.0.1:18765/api/health',timeout=1) as r:
       if json.load(r)['ready']: break
     except Exception: pass
     time.sleep(.3)
    else: self.fail('locked db release did not become ready')
   finally:
    proc.terminate();
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
 def test_launcher_repair_and_timeout(self):
  s=(ROOT/'packaging/launcher/main.go').read_text(); st=(ROOT/'packaging/launcher/startup.go').read_text()
  self.assertIn('backendReadyTimeout = 60 * time.Second',s); self.assertIn('/api/health',s)
  self.assertIn('mlaRepair',s); self.assertIn('killResidualBackends()',s); self.assertIn('os.Exit(0)',st)
 def test_inspect_db_no_quick_check(self):
  self.assertNotIn('PRAGMA quick_check',(ROOT/'app/upgrade.py').read_text())
if __name__=='__main__': unittest.main()
