"""v1.5.6 全自动更新：默认开/后台下载暂存/节流/授权引导/一键重启。"""
import hashlib, io, json, tempfile, unittest, urllib.error, zipfile
from pathlib import Path
from app import updater
from app.errors import ValidationError
from tests.test_github_update import make_portable_zip, FakeResp

class AutoUpdateTest(unittest.TestCase):
    def setUp(self):
        self.td=tempfile.TemporaryDirectory(); self.root=Path(self.td.name)
        self.data=self.root/"data"; self.data.mkdir()
        self.zip_path=self.root/"pkg.zip"; self.sha=make_portable_zip(self.zip_path)
        updater._set_job(status="idle",stage="",percent=0,message="",error="")
    def tearDown(self): self.td.cleanup()
    def opener(self, req, timeout=30):
        if req.full_url.endswith("/releases/latest"):
            body={"tag_name":"v9.9.9","body":f"智能办公室Agent-Windows便携版.zip SHA256: {self.sha}",
              "assets":[{"name":"智能办公室Agent-Windows便携版.zip","size":self.zip_path.stat().st_size,
              "browser_download_url":"https://github.com/ckck321/smart-office-agent/releases/download/v9.9.9/pkg.zip",
              "url":"https://api.github.com/repos/ckck321/smart-office-agent/releases/assets/1"}]}
            return FakeResp(json.dumps(body).encode())
        return FakeResp(self.zip_path.read_bytes())
    def test_default_auto_on_and_stages_without_click(self):
        cfg=updater.public_config(self.data)
        self.assertTrue(cfg["auto_update"]); self.assertIn("personal-access-tokens",cfg["token_create_url"])
        soft=self.root/"soft"; soft.mkdir()
        r=updater.auto_check_once(self.data,opener=self.opener,root=soft,force=True)
        self.assertTrue(r["installed"])
        self.assertTrue((soft/"update-pending.json").is_file())
        self.assertEqual(updater.job_status()["status"],"restart_required")
        self.assertIn("新版",updater.job_status()["message"])
        # 已暂存不重复下载
        self.assertEqual(updater.auto_check_once(self.data,opener=self.opener,root=soft,force=True)["skipped"],"pending_restart")
    def test_auto_off_and_throttle(self):
        updater.save_config(self.data,{"auto_update":False})
        self.assertEqual(updater.auto_check_once(self.data,opener=self.opener,force=True)["skipped"],"auto_off")
        updater.save_config(self.data,{"auto_update":True})
        soft=self.root/"soft2"; soft.mkdir()
        updater.auto_check_once(self.data,opener=self.opener,root=soft,now=1000)
        # pending 优先于节流判断外，换空目录验证节流
        soft2=self.root/"soft3"; soft2.mkdir()
        self.assertEqual(updater.auto_check_once(self.data,opener=self.opener,root=soft2,now=1100)["skipped"],"throttled")
    def test_private_repo_auth_required_state(self):
        updater.save_config(self.data,{"repo":"someone/private-repo"})
        def deny(req,timeout=30): raise urllib.error.HTTPError(req.full_url,404,"nf",{},None)
        r=updater.auto_check_once(self.data,opener=deny,root=self.root,force=True)
        self.assertTrue(r["auth_required"])
        self.assertTrue(updater.status(self.data)["auto"]["auth_required"])
    def test_default_public_repo_never_auth_required(self):
        def deny(req,timeout=30): raise urllib.error.HTTPError(req.full_url,404,"nf",{},None)
        r=updater.auto_check_once(self.data,opener=deny,root=self.root,force=True)
        self.assertFalse(r["auth_required"])
        self.assertFalse(updater.status(self.data)["auto"]["auth_required"])
    def test_restart_request_and_apply_preserves(self):
        soft=self.root/"soft4"; (soft/"data").mkdir(parents=True); (soft/"knowledge").mkdir(); (soft/"_internal").mkdir()
        (soft/"data"/"keep.txt").write_text("数据"); (soft/"knowledge"/"keep.txt").write_text("知识")
        (soft/"智能办公室Agent.exe").write_bytes(b"old")
        with self.assertRaises(ValidationError): updater.request_restart(self.data,root=soft)
        updater.auto_check_once(self.data,opener=self.opener,root=soft,force=True)
        r=updater.request_restart(self.data,root=soft)
        self.assertTrue(r["ok"]); self.assertTrue((soft/"update-restart-request.json").is_file())
        # 模拟重启应用
        updater.apply_package(soft/".update"/"update-v9.9.9.zip",soft)
        self.assertEqual((soft/"data"/"keep.txt").read_text(),"数据")
        self.assertEqual((soft/"knowledge"/"keep.txt").read_text(),"知识")
        self.assertEqual((soft/"智能办公室Agent.exe").read_bytes(),b"new-exe")
    def test_frontend_auto_wiring(self):
        root=Path(__file__).resolve().parent.parent
        html=(root/"static"/"index.html").read_text(encoding="utf-8")
        js=(root/"static"/"app.js").read_text(encoding="utf-8")
        server=(root/"app"/"server.py").read_text(encoding="utf-8")
        for needle in ("update-auto","新版已准备好，重启自动更新","立即重启更新","只读 Token","免 Token","btn-check-update"):
            self.assertIn(needle,html)
        self.assertIn("/api/update/restart",js); self.assertIn("auto_update",js)
        # v1.5.8：横幅内按钮+顶部同步按钮，设置区不重复提示
        for needle in ("btn-top-update-restart","auto-update-actions","btn-auto-update-later"):
            self.assertIn(needle,html)
        self.assertIn("btn-top-update-restart",js)
        self.assertNotIn("点顶部「立即重启更新」",js)
        self.assertIn("start_auto_updater",server)
        launcher=(root/"packaging"/"launcher"/"main.go").read_text(encoding="utf-8")
        self.assertIn("update-restart-request.json",launcher)
if __name__=="__main__": unittest.main()
