import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from app import autoinstall as ai
from app import capabilities as cap
from app import integrations as integ
from app.store import Store
from app import tasks as tasks_mod


class AutoInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.line = self.store.create_line(
            name="投标线", goal="做招投标方案并整理文件资料",
            template="blank")
        ai._store_ref = self.store
        self._old = (ai.pack_installer, ai.mcp_installer, ai.mcp_prober)
        # 默认注入假安装器，避免真 pip/网络；后台线程可能抢跑，
        # 断言只看最终状态
        ai.pack_installer = lambda r, pid: {
            "ok": True, "status": "installed", "message": "样品测试通过"}
        ai.mcp_installer = lambda r, srv: {
            "ok": True, "status": "installed", "message": "已安装"}
        ai.mcp_prober = lambda r, sid: {"ok": True, "message": "连通成功"}

    def tearDown(self):
        ai.pack_installer, ai.mcp_installer, ai.mcp_prober = self._old
        self.tmp.cleanup()

    def _wait_jobs(self, timeout=5):
        import time
        end = time.time() + timeout
        while time.time() < end:
            jobs = ai.jobs_view(self.root)["jobs"]
            if jobs and all(j["status"] not in ("queued", "installing")
                            for j in jobs):
                return jobs
            time.sleep(0.05)
        return ai.jobs_view(self.root)["jobs"]

    def test_default_on_and_toggle(self):
        self.assertTrue(ai.auto_install_enabled(self.root))
        integ.save_settings(self.root, {"auto_install": False})
        self.assertFalse(ai.auto_install_enabled(self.root))
        out = ai.trigger_pack_installs(
            self.store, self.line["id"],
            [{"pack_id": "schemdraw", "role": "制作"}])
        self.assertFalse(out["auto_install"])
        self.assertEqual(out["jobs"], [])

    def test_tool_pack_auto_installs(self):
        cap.assign_packs(self.store, self.line["id"],
                         [{"pack_id": "schemdraw", "role": "制作"}])
        out = ai.trigger_pack_installs(
            self.store, self.line["id"],
            [{"pack_id": "schemdraw", "role": "制作"}])
        self.assertEqual(len(out["jobs"]), 1)
        jobs = self._wait_jobs()
        self.assertEqual(jobs[-1]["status"], "installed")
        self.assertIn("样品测试", jobs[-1]["message"])

    def test_heavy_and_knowledge_not_auto(self):
        out = ai.trigger_pack_installs(self.store, self.line["id"], [
            {"pack_id": "freecad", "role": "制作"},
            {"pack_id": "tender-kit", "role": "制作"}])
        statuses = {j["item_id"]: j["status"] for j in out["jobs"]}
        self.assertEqual(statuses.get("freecad"), "guide")
        self.assertNotIn("tender-kit", statuses)

    def test_mcp_recommend_low_auto_high_confirm(self):
        recs = ai.recommend_mcp(
            "整理公司文件资料，做方案分析排期",
            [{"name": "总控"}, {"name": "制作"}])
        by_id = {r["server_id"]: r for r in recs}
        self.assertIn("io.modelcontextprotocol/filesystem", by_id)
        self.assertFalse(by_id["io.modelcontextprotocol/filesystem"]["auto"])
        self.assertTrue(
            by_id["io.modelcontextprotocol/sequential-thinking"]["auto"])
        out = ai.trigger_mcp_for_line(
            self.store, self.line["id"], "整理公司文件资料，做方案分析排期",
            [{"name": "总控"}, {"name": "制作"}])
        jobs = self._wait_jobs()
        by_item = {j["item_id"]: j for j in jobs}
        self.assertEqual(
            by_item["io.modelcontextprotocol/filesystem"]["status"],
            "needs_confirm")
        self.assertEqual(
            by_item["io.modelcontextprotocol/sequential-thinking"]["status"],
            "installed")

    def test_confirm_high_permission_then_installs(self):
        ai.trigger_mcp_for_line(self.store, self.line["id"],
                                "整理文件资料", [{"name": "制作"}])
        job = next(j for j in ai.jobs_view(self.root)["jobs"]
                   if j["status"] == "needs_confirm")
        with patch.object(integ, "assign_mcp",
                          return_value={"assigned": []}):
            ai.confirm_job(self.root, job["id"])
            jobs = self._wait_jobs()
        done = next(j for j in jobs if j["id"] == job["id"])
        self.assertEqual(done["status"], "installed")

    def test_failure_shows_manual_command(self):
        ai.pack_installer = lambda r, pid: {
            "ok": False, "status": "failed", "message": "网络超时"}
        ai.trigger_pack_installs(self.store, self.line["id"],
                                 [{"pack_id": "schemdraw", "role": "制作"}])
        jobs = self._wait_jobs()
        self.assertEqual(jobs[-1]["status"], "failed")
        self.assertIn("pip install", jobs[-1]["message"])

    def test_role_status_and_task_gate(self):
        cap.assign_packs(self.store, self.line["id"],
                         [{"pack_id": "schemdraw", "role": "制作"}])
        gate = ai.ensure_ready_for_task(self.store, self.line["id"], "制作")
        # 未装时明确阻断（或已触发安装仍未就绪），不假装可用
        self.assertIsNotNone(gate)
        self.assertIn("未就绪", gate["error"])
        status = ai.role_install_status(self.store, self.line["id"])
        items = [i for r in status["roles"] for i in r["items"]]
        self.assertTrue(any(i["id"] == "schemdraw" for i in items))

    def test_uninstall(self):
        env = self.root / "capability_env" / "schemdraw"
        env.mkdir(parents=True)
        (env / "x.py").write_text("x=1")
        out = ai.uninstall(self.root, "pack", "schemdraw")
        self.assertTrue(out["ok"])
        self.assertFalse(env.exists())

    def test_frontend_wiring(self):
        html = Path("static/index.html").read_text(encoding="utf-8")
        js = Path("static/app.js").read_text(encoding="utf-8")
        self.assertIn("autoinstall-panel", html)
        self.assertIn("loadAutoinstall", js)
        self.assertIn("data-auto-confirm", js)
        self.assertIn("renderRoleInstallStatus", js)
        self.assertIn("自动安装", html)


if __name__ == "__main__":
    unittest.main()
