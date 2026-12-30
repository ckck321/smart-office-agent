"""沙箱模式（local 默认/docker 可选/cloud 预留）+ 界面主题测试。

覆盖：无 Docker 选 local+确认风险+模型连通（替身 verified）后就绪；
local 未确认不解锁；切 docker 恢复 Docker 检测；cloud 不就绪；
确认记录落库；config 生成 LocalSandboxProvider+线目录限定；
声明式越界请求走审批中心；主题读写落库/非法拒绝/system 解析。
运行：python3 -m unittest tests.test_sandbox -v
"""
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import approvals, deerflow_adapter, sandbox, server  # noqa: E402
from app import tasks as tasks_mod  # noqa: E402
from app.errors import ValidationError  # noqa: E402
from app.store import Store  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


def make_vendor(root: Path):
    vendor = root / "vendor" / "deer-flow"
    (vendor / "backend").mkdir(parents=True)
    (vendor / "frontend").mkdir(parents=True)
    (vendor / "config.example.yaml").write_text("sandbox: {}\n")
    (vendor / "LICENSE").write_text("MIT\n")
    (vendor / "Makefile").write_text("dev:\n\techo dev\n")
    return vendor


class SandboxCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        make_vendor(self.root)
        self.store = Store(self.root / "data")

    def verified_line(self):
        line = self.store.create_line(
            "线", model={"base_url": "https://example.invalid/v1",
                         "model": "m1", "api_key": "sk-test-123456"})
        self.store.set_model_verified(line["id"], True)
        return line

    def confirm_local(self):
        return self.store.update_sandbox_settings(
            {"mode": "local", "confirm_risk": True})


class TestSandboxSettingsStore(SandboxCase):
    def test_default_local_unconfirmed_and_persistence(self):
        settings = self.store.get_sandbox_settings()
        self.assertEqual(settings["mode"], "local")
        self.assertFalse(sandbox.local_risk_confirmed(settings))
        self.confirm_local()
        # 重开 Store（同数据目录）确认记录仍在：时间+模式落库
        reopened = Store(self.root / "data")
        settings = reopened.get_sandbox_settings()
        self.assertTrue(sandbox.local_risk_confirmed(settings))
        ack = settings["risk_ack"]["local"]
        self.assertEqual(ack["mode"], "local")
        self.assertTrue(ack["confirmed_at"])

    def test_switch_modes_cloud_fields_and_validation(self):
        self.store.update_sandbox_settings(
            {"mode": "cloud",
             "cloud": {"endpoint": "https://sandbox.example.com",
                       "region": "cn", "workspace_id": "ws-1"}})
        settings = Store(self.root / "data").get_sandbox_settings()
        self.assertEqual(settings["mode"], "cloud")
        self.assertEqual(settings["cloud"]["endpoint"],
                         "https://sandbox.example.com")
        with self.assertRaises(ValidationError):
            self.store.update_sandbox_settings({"mode": "bogus"})
        with self.assertRaises(ValidationError):
            self.store.update_sandbox_settings({"unknown": 1})
        with self.assertRaises(ValidationError):
            self.store.update_sandbox_settings(
                {"mode": "cloud",
                 "cloud": {"endpoint": "https://user:pw@example.com"}})
        with self.assertRaises(ValidationError):
            # 非 local 模式不接受风险确认（防假确认）
            self.store.update_sandbox_settings(
                {"mode": "docker", "confirm_risk": True})

    def test_ack_survives_switch_away_and_back(self):
        self.confirm_local()
        self.store.update_sandbox_settings({"mode": "docker"})
        settings = self.store.update_sandbox_settings({"mode": "local"})
        self.assertTrue(sandbox.local_risk_confirmed(settings))


class TestSetupGate(SandboxCase):
    def test_local_no_docker_ready_after_ack_and_model(self):
        self.verified_line()
        # 未确认：不就绪，缺项是 sandbox 风险确认，无 docker 项
        with mock.patch.object(server, "docker_status",
                               side_effect=AssertionError("不应检测 Docker")):
            status = server.setup_status(self.store, self.root)
        self.assertFalse(status["ready"])
        ids = [c["id"] for c in status["checks"]]
        self.assertNotIn("docker", ids)
        sandbox_check = next(c for c in status["checks"]
                             if c["id"] == "sandbox")
        self.assertFalse(sandbox_check["ok"])
        self.assertIn("无需 Docker", sandbox_check["detail"])
        # 确认后：无 Docker 环境就绪（docker_status 仍不被调用）
        self.confirm_local()
        with mock.patch.object(server, "docker_status",
                               side_effect=AssertionError("不应检测 Docker")):
            status = server.setup_status(self.store, self.root)
        self.assertTrue(status["ready"], status["checks"])
        sandbox_check = next(c for c in status["checks"]
                             if c["id"] == "sandbox")
        self.assertTrue(sandbox_check["ok"])
        self.assertIn("本地沙箱模式", sandbox_check["detail"])
        self.assertIn("无需 Docker", sandbox_check["detail"])

    def test_docker_mode_restores_docker_check(self):
        self.verified_line()
        self.confirm_local()
        self.store.update_sandbox_settings({"mode": "docker"})
        with mock.patch.object(server, "docker_status", return_value={
                "ok": False, "detail": "未检测到 docker 命令",
                "fix": "安装 Docker"}):
            status = server.setup_status(self.store, self.root)
        self.assertFalse(status["ready"])
        check = next(c for c in status["checks"] if c["id"] == "sandbox")
        self.assertFalse(check["ok"])
        self.assertIn("Docker", check["detail"])
        with mock.patch.object(server, "docker_status", return_value={
                "ok": True, "detail": "守护进程可达", "fix": ""}):
            status = server.setup_status(self.store, self.root)
        self.assertTrue(status["ready"], status["checks"])

    def test_cloud_never_ready_even_with_endpoint(self):
        self.verified_line()
        self.store.update_sandbox_settings(
            {"mode": "cloud",
             "cloud": {"endpoint": "https://sandbox.example.com"}})
        with mock.patch.object(server, "docker_status",
                               side_effect=AssertionError("不应检测 Docker")):
            status = server.setup_status(self.store, self.root)
        self.assertFalse(status["ready"])
        check = next(c for c in status["checks"] if c["id"] == "sandbox")
        self.assertFalse(check["ok"])
        self.assertIn("尚未接入", check["detail"])
        self.assertFalse(status["sandbox"]["cloud_connected"])


class TestAdapterConfig(SandboxCase):
    def line_config(self, mode, acked=True):
        settings = sandbox.default_settings()
        settings["mode"] = mode
        if acked:
            settings["risk_ack"]["local"] = {
                "mode": "local", "confirmed_at": "2026-12-29T00:00:00"}
        return {"id": "line-x", "name": "线", "sandbox": settings,
                "model": {"base_url": "https://example.invalid/v1",
                          "model": "m1", "api_key_set": True,
                          "verified": True}}

    def test_local_config_provider_mounts_and_no_bash(self):
        line = self.store.create_line("配置线")
        home = deerflow_adapter.prepare_line_home(
            line["id"], self.line_config("local"), self.store.root)
        text = (home / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("deerflow.sandbox.local:LocalSandboxProvider", text)
        self.assertNotIn("AioSandboxProvider", text)
        line_dir = self.store.line_dir(line["id"])
        self.assertIn(str(line_dir / "artifacts"), text)
        self.assertIn(str(line_dir / "materials"), text)
        self.assertIn("/mnt/line-artifacts", text)
        self.assertIn("read_only: true", text)
        # 不挂线目录根（含 config.json/line.db）
        self.assertNotIn(f'host_path: "{line_dir}"', text)
        self.assertNotIn("config.json", text)
        # bash 不注册 + deny；hitl 未知工具审查、非交互拒绝
        self.assertNotIn("bash_tool", text)
        self.assertIn("deny_tools: [bash]", text)
        self.assertIn("hitl_approval:", text)
        self.assertIn("review_unknown_tools: true", text)
        self.assertIn("non_interactive: deny", text)
        self.assertNotIn("sk-test", text)  # Key 不写明文

    def test_docker_config_provider_and_bash(self):
        line = self.store.create_line("Docker线")
        home = deerflow_adapter.prepare_line_home(
            line["id"], self.line_config("docker"), self.store.root)
        text = (home / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("deerflow.community.aio_sandbox:AioSandboxProvider",
                      text)
        self.assertIn("bash_tool", text)
        self.assertIn(str(self.store.line_dir(line["id"]) / "artifacts"),
                      text)

    def test_cloud_config_and_start_refused(self):
        line = self.store.create_line("云线")
        with self.assertRaises(deerflow_adapter.SetupIncomplete):
            deerflow_adapter.prepare_line_home(
                line["id"], self.line_config("cloud"), self.store.root)
        with self.assertRaises(deerflow_adapter.SetupIncomplete):
            deerflow_adapter.start_command("cloud")

    def test_missing_prerequisites_by_mode(self):
        with mock.patch.object(deerflow_adapter, "vendor_status",
                               return_value={"ok": True}), \
                mock.patch.object(deerflow_adapter, "docker_status",
                                  side_effect=AssertionError("不应检测")):
            self.assertEqual(deerflow_adapter.missing_prerequisites(
                self.line_config("local")), [])
            missing = deerflow_adapter.missing_prerequisites(
                self.line_config("local", acked=False))
            self.assertTrue(any("风险尚未确认" in m for m in missing))
            missing = deerflow_adapter.missing_prerequisites(
                self.line_config("cloud"))
            self.assertTrue(any("尚未接入" in m for m in missing))
        with mock.patch.object(deerflow_adapter, "vendor_status",
                               return_value={"ok": True}), \
                mock.patch.object(deerflow_adapter, "docker_status",
                                  return_value={"ok": False,
                                                "detail": "无 Docker",
                                                "fix": "安装"}):
            missing = deerflow_adapter.missing_prerequisites(
                self.line_config("docker"))
            self.assertTrue(any("Docker" in m for m in missing))

    def test_start_command_and_local_preflight(self):
        self.assertEqual(deerflow_adapter.start_command("local"),
                         ["make", "dev"])
        self.assertEqual(deerflow_adapter.start_command("docker"),
                         ["make", "docker-start"])
        with mock.patch.object(deerflow_adapter.shutil, "which",
                               return_value=None):
            with self.assertRaises(deerflow_adapter.SetupIncomplete) as ctx:
                deerflow_adapter._preflight_start("local")
            self.assertIn("缺少本机运行时工具", str(ctx.exception))
            self.assertIn("未假装启动成功", str(ctx.exception))


class TestDeclaredSandboxGate(SandboxCase):
    def test_command_request_blocks_until_approved_once(self):
        line = self.verified_line()
        self.confirm_local()
        self.store.start_line(line["id"])
        app = server.App(store=self.store, project_root=self.root)
        task = tasks_mod.create_task(
            self.store, line["id"], "需命令的任务", input={
                "sandbox_requests": [{"kind": "command",
                                      "target": "python script.py",
                                      "reason": "跑脚本"}]})
        code, body = app.run_task(line["id"], task["id"])
        self.assertEqual(code, 409)
        self.assertTrue(body["approval_id"])
        self.assertEqual(tasks_mod.get_task(
            self.store, line["id"], task["id"])["status"], "pending")
        # 批准后同一任务放行（适配层替身），授权一次性消费
        approvals.approve(self.store, body["approval_id"])
        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter", return_value=(
                    lambda cfg, t: {"summary": "完成", "artifacts": []})):
            code, _ = app.run_task(line["id"], task["id"])
        self.assertEqual(code, 200)
        # 第二个同请求任务：授权已消费，重新拦截建新单
        task2 = tasks_mod.create_task(
            self.store, line["id"], "再需命令", input={
                "sandbox_requests": [{"kind": "command",
                                      "target": "python script.py"}]})
        code, body2 = app.run_task(line["id"], task2["id"])
        self.assertEqual(code, 409)
        self.assertNotEqual(body2["approval_id"], body["approval_id"])

    def test_file_outside_and_inside(self):
        line = self.verified_line()
        self.confirm_local()
        self.store.start_line(line["id"])
        app = server.App(store=self.store, project_root=self.root)
        outside = tasks_mod.create_task(
            self.store, line["id"], "读外部", input={
                "sandbox_requests": [{"kind": "file_outside",
                                      "target": "/etc/passwd"}]})
        code, body = app.run_task(line["id"], outside["id"])
        self.assertEqual(code, 409)
        self.assertIn("sandbox_access", body["approval"]["type"])
        inside_path = str(self.store.line_dir(line["id"])
                          / "artifacts" / "a.txt")
        inside = tasks_mod.create_task(
            self.store, line["id"], "读内部", input={
                "sandbox_requests": [{"kind": "file_outside",
                                      "target": inside_path}]})
        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter", return_value=(
                    lambda cfg, t: {"summary": "完成", "artifacts": []})):
            code, _ = app.run_task(line["id"], inside["id"])
        self.assertEqual(code, 200)


class TestSandboxAndThemeApi(SandboxCase):
    def setUp(self):
        super().setUp()
        self.app = server.App(store=self.store, project_root=self.root)
        self.httpd = server.make_server(port=0, app=self.app)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)

    def req(self, method, path, body=None, token=True):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-MLA-Token"] = self.app.local_token
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_sandbox_api_auth_and_instant_gate(self):
        self.verified_line()
        code, _ = self.req("PUT", "/api/setup/sandbox",
                           {"mode": "local", "confirm_risk": True},
                           token=False)
        self.assertEqual(code, 403)  # 沿用 CSRF/令牌机制
        code, body = self.req("PUT", "/api/setup/sandbox",
                              {"mode": "local", "confirm_risk": True})
        self.assertEqual(code, 200)
        self.assertTrue(body["sandbox"]["risk_ack"]["local_confirmed"])
        self.assertTrue(body["setup"]["ready"])
        # 切 docker 即时按新模式判定（本机无 Docker 守护进程时不就绪；
        # 若运行环境真有 Docker 则只断言模式已切换）
        code, body = self.req("PUT", "/api/setup/sandbox",
                              {"mode": "docker"})
        self.assertEqual(code, 200)
        self.assertEqual(body["sandbox"]["mode"], "docker")
        check = next(c for c in body["setup"]["checks"]
                     if c["id"] == "sandbox")
        self.assertIn("Docker", check["name"] + check["detail"])
        code, body = self.req("GET", "/api/setup/sandbox")
        self.assertEqual(body["sandbox"]["mode"], "docker")

    def test_theme_api_persistence_and_invalid(self):
        code, body = self.req("GET", "/api/setup/theme")
        self.assertEqual((code, body["theme"]), (200, "ink"))
        code, _ = self.req("PUT", "/api/setup/theme",
                           {"theme": "forest"}, token=False)
        self.assertEqual(code, 403)
        code, body = self.req("PUT", "/api/setup/theme",
                              {"theme": "forest"})
        self.assertEqual((code, body["theme"]), (200, "forest"))
        self.assertEqual(Store(self.root / "data")
                         .get_theme_settings()["theme"], "forest")
        code, body = self.req("PUT", "/api/setup/theme",
                              {"theme": "neon"})
        self.assertEqual(code, 400)
        # 非法值未落库；setup/status 带 theme 供首屏应用
        code, status = self.req("GET", "/api/setup/status")
        self.assertEqual(status["theme"]["theme"], "forest")

    def test_theme_corrupt_value_falls_back_ink(self):
        self.store._set_global_setting("ui", {"theme": "bogus"})
        self.assertEqual(self.store.get_theme_settings()["theme"], "ink")


class TestThemeResolvePureFunction(unittest.TestCase):
    def test_resolve_theme_via_node(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("无 node，跳过纯函数实测")
        text = (PROJECT / "static" / "app.js").read_text(encoding="utf-8")
        start = text.index("/* resolveTheme:start */")
        end = text.index("/* resolveTheme:end */")
        fn = text[start:end]
        script = fn + """
const cases = [["ink",true],["ink",false],["cloud",true],
  ["forest",false],["sunset",true],["system",true],["system",false],
  ["bogus",true],[null,false]];
console.log(JSON.stringify(cases.map(([c,d]) => resolveTheme(c,d))));
"""
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, timeout=15)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout),
                         ["ink", "ink", "cloud", "forest", "sunset",
                          "ink", "cloud", "ink", "ink"])

    def test_frontend_sandbox_and_theme_wiring(self):
        text = (PROJECT / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ("/api/setup/sandbox", "/api/setup/theme",
                       "sandbox-risk-confirm", "theme-card",
                       "theme-swatch-", "dataset.theme",
                       "prefers-color-scheme: dark", "setTheme",
                       "本地沙箱风险"):
            self.assertIn(needle, text)
        self.assertNotIn("缺 Docker 沙箱运行时", text)


if __name__ == "__main__":
    unittest.main()
