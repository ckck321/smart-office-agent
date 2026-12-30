"""审核修复回归测试：对应后端修复清单 1-14（阻断+重要）。

运行：python3 -m unittest discover -s tests -v
替身只在本文件：本地 stub 模型端点、假适配层。
"""
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import approvals, guardrails, invoice, server  # noqa: E402
from app import tasks as tasks_mod  # noqa: E402
from app.store import Store, default_data_dir  # noqa: E402

FAKE_KEY = "sk-test-1234567890abcdef"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "data")
        self.app = server.App(store=self.store, project_root=self.root,
                              static_dir=self.root / "static")

    def stub_model(self, redirect_to=None, body=None):
        seen = {}

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen["path"] = self.path
                seen["auth"] = self.headers.get("Authorization")
                if redirect_to:
                    self.send_response(302)
                    self.send_header("Location", redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                payload = body if body is not None else json.dumps(
                    {"data": [{"id": "stub-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        return httpd.server_address[1], seen

    def verified_line(self, name="线", template="blank", **kw):
        line = self.store.create_line(name, template=template, model={
            "base_url": "https://example.invalid/v1", "model": "m",
            "api_key": FAKE_KEY}, **kw)
        self.store.set_model_verified(line["id"], True)
        return self.store.get_line(line["id"])


class TestWizardToken(Base):
    """修复1：向导死循环。"""

    def test_token_binds_check_to_later_save(self):
        port, _ = self.stub_model()
        # 前端顺序：先检测（不传 line_id）→ 建线 → 保存模型配置带 token
        result = self.app.check_model_and_maybe_save({
            "base_url": f"http://127.0.0.1:{port}/v1", "api_key": FAKE_KEY,
            "model": "stub-model", "allow_local": True})
        self.assertTrue(result["ok"], result)
        token = result["verification_token"]
        line = self.store.create_line("向导线")
        self.assertFalse(line["model"]["verified"])
        saved = self.app.update_line(line["id"], {
            "model": {"base_url": f"http://127.0.0.1:{port}/v1",
                      "model": "stub-model", "api_key": FAKE_KEY},
            "verification_token": token})
        self.assertTrue(saved["model"]["verified"])
        # 未变更再保存不得清零 verified
        again = self.app.update_line(line["id"], {
            "model": {"base_url": f"http://127.0.0.1:{port}/v1",
                      "model": "stub-model", "api_key": ""},
            "name": "向导线改名"})
        self.assertTrue(again["model"]["verified"])
        self.assertTrue(again["model"]["has_api_key"])  # 空 Key 不误清空
        # token 一次性：复用失败
        with self.assertRaises(ValueError):
            self.app.update_line(line["id"], {"verification_token": token})

    def test_token_mismatch_rejected_and_line_id_persists(self):
        port, _ = self.stub_model()
        result = self.app.check_model_and_maybe_save({
            "base_url": f"http://127.0.0.1:{port}/v1", "api_key": FAKE_KEY,
            "model": "stub-model", "allow_local": True})
        line = self.store.create_line("线")
        with self.assertRaises(ValueError):  # 保存的模型与检测不一致
            self.app.update_line(line["id"], {
                "model": {"base_url": f"http://127.0.0.1:{port}/v1",
                          "model": "other", "api_key": FAKE_KEY},
                "verification_token": result["verification_token"]})
        # 带 line_id 检测成功直接持久化 verified
        result2 = self.app.check_model_and_maybe_save({
            "base_url": f"http://127.0.0.1:{port}/v1", "api_key": FAKE_KEY,
            "model": "stub-model", "line_id": line["id"],
            "allow_local": True})
        self.assertTrue(result2["saved"])
        self.assertTrue(self.store.get_line(line["id"])["model"]["verified"])
        # 检测失败不覆盖已存好配置、不清 verified
        result3 = self.app.check_model_and_maybe_save({
            "base_url": "http://127.0.0.1:1/v1", "api_key": "wrong",
            "model": "stub-model", "line_id": line["id"],
            "allow_local": True})
        self.assertFalse(result3["ok"])
        self.assertFalse(result3["saved"])
        after = self.store.get_line(line["id"])
        self.assertTrue(after["model"]["verified"])
        self.assertEqual(after["model"]["model"], "stub-model")


class TestInvoiceGate(Base):
    """修复2：样品冒充。"""

    def test_no_records_never_uses_sample_and_stopped_blocked(self):
        line = self.store.create_line("发票线", template="invoice_ocr")
        self.store.start_line(line["id"])
        task = tasks_mod.create_task(self.store, line["id"],
                                     "处理客户真实发票台账")
        code, body = self.app.run_task(line["id"], task["id"])
        self.assertEqual(code, 409)  # 无 records：走门禁而非样品引擎
        self.assertEqual(tasks_mod.get_task(
            self.store, line["id"], task["id"])["status"], "pending")
        # 显式 invoice kind 但无 records → 400
        task2 = tasks_mod.create_task(
            self.store, line["id"], "台账",
            input={"kind": "invoice_ledger"})
        code, _ = self.app.run_task(line["id"], task2["id"])
        self.assertEqual(code, 400)
        # stopped 线即使有真实 records 也禁止 run
        task3 = tasks_mod.create_task(
            self.store, line["id"], "台账2",
            input={"records": invoice.SAMPLE_RECORDS})
        self.store.stop_line(line["id"])
        code, body = self.app.run_task(line["id"], task3["id"])
        self.assertEqual(code, 409)
        self.assertIn("停止", body["error"])

    def test_template_immutable(self):
        line = self.store.create_line("普通线", template="blank")
        with self.assertRaises(ValueError):
            self.store.update_line(line["id"], {"template": "invoice_ocr"})


class HttpBase(Base):
    def setUp(self):
        super().setUp()
        (self.root / "static").mkdir(exist_ok=True)
        (self.root / "static" / "index.html").write_text(
            "<html><head><title>t</title></head><body>hi</body></html>",
            encoding="utf-8")
        self.httpd = server.make_server(port=0, app=self.app)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(),
                                 self.httpd.server_close()))

    def req(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (
            json.dumps(body).encode() if body is not None else b"{}")
        hdrs = {"Content-Type": "application/json",
                "X-MLA-Token": self.app.local_token}
        if headers is not None:
            hdrs = headers
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data if method != "GET" else None,
            method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def req_json(self, method, path, body=None, **kw):
        code, _, raw = self.req(method, path, body, **kw)
        return code, json.loads(raw.decode())


class TestCsrf(HttpBase):
    """修复3：CSRF/Origin/Host/令牌。"""

    def test_write_requires_token_json_same_origin(self):
        code, _ = self.req_json("POST", "/api/lines", {"name": "x"},
                                headers={"Content-Type": "application/json"})
        self.assertEqual(code, 403)  # 无令牌
        code, _ = self.req_json(
            "POST", "/api/lines", {"name": "x"},
            headers={"Content-Type": "text/plain",
                     "X-MLA-Token": self.app.local_token,
                     "Origin": "https://evil.example"})
        self.assertIn(code, (403, 415))  # 跨源简单请求被拒
        code, _ = self.req_json(
            "POST", "/api/lines", {"name": "x"},
            headers={"Content-Type": "application/json",
                     "X-MLA-Token": self.app.local_token,
                     "Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        code, _ = self.req_json(
            "POST", "/api/lines", {"name": "x"},
            headers={"Content-Type": "application/json",
                     "X-MLA-Token": self.app.local_token,
                     "Host": "evil.example"})
        self.assertEqual(code, 403)  # DNS rebinding Host
        code, line = self.req_json("POST", "/api/lines", {"name": "正常线"})
        self.assertEqual(code, 201)

    def test_index_injects_token_and_security_headers(self):
        code, headers, raw = self.req("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(f'name="mla-token" content="{self.app.local_token}"',
                      raw.decode())
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'",
                      headers.get("Content-Security-Policy"))


class TestReceiptForgery(Base):
    """修复4+14：回执伪造与打回重交。"""

    def test_receipt_only_running_manual_and_artifacts_inside(self):
        line = self.store.create_line("线")
        self.store.start_line(line["id"])
        task = tasks_mod.create_task(self.store, line["id"], "任务")
        with self.assertRaises(ValueError):  # pending 直接回执
            self.app.submit_manual_receipt(
                line["id"], task["id"],
                {"summary": "假装完成", "manual": True,
                 "artifacts": ["/etc/passwd"]})
        self.app.manual_start(line["id"], task["id"])
        with self.assertRaises(ValueError):  # 未显式 manual
            self.app.submit_manual_receipt(
                line["id"], task["id"], {"summary": "x"})
        with self.assertRaises(ValueError):  # 越界产物
            self.app.submit_manual_receipt(
                line["id"], task["id"],
                {"summary": "x", "manual": True,
                 "artifacts": ["/etc/passwd"]})
        with self.assertRaises(ValueError):  # 敏感文件登记
            cfg = str(self.store.line_dir(line["id"]) / "config.json")
            self.app.submit_manual_receipt(
                line["id"], task["id"],
                {"summary": "x", "manual": True, "artifacts": [cfg]})
        done = self.app.submit_manual_receipt(
            line["id"], task["id"], {"summary": "人工完成", "manual": True})
        self.assertEqual(done["receipt_type"], "manual")
        actions = [l["action"] for l in
                   guardrails.list_logs(self.store, line["id"])]
        self.assertIn("task_manual_receipt", actions)
        # 打回 → 重交，理由可查
        rejected = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         False, "证据不足")
        self.assertEqual(rejected["review_comment"], "证据不足")
        again = self.app.submit_manual_receipt(
            line["id"], task["id"], {"summary": "补证据", "manual": True},
            resubmit=True)
        self.assertEqual(again["status"], "review")
        self.assertEqual(again["review_history"][-1]["comment"], "证据不足")


class TestShareWhitelist(Base):
    """修复5：共享泄 Key。"""

    def test_sensitive_and_escape_rejected(self):
        a = self.store.create_line("A", model={
            "base_url": "https://x.invalid/v1", "model": "m",
            "api_key": FAKE_KEY})
        b = self.store.create_line("B")
        for path in ("config.json", "line.db", "artifacts/../../etc/passwd"):
            with self.assertRaises(ValueError, msg=path):
                approvals.request_share(self.store, a["id"], b["id"], path)
        # 软链逃逸
        link = self.store.line_dir(a["id"]) / "artifacts" / "link.txt"
        link.symlink_to("/etc/hosts")
        with self.assertRaises(ValueError):
            approvals.request_share(self.store, a["id"], b["id"], str(link))
        # materials 允许
        mat = self.store.line_dir(a["id"]) / "materials" / "素材.txt"
        mat.write_text("素材", encoding="utf-8")
        appr = approvals.request_share(self.store, a["id"], b["id"], str(mat))
        self.assertIn("共享素材", appr["summary"])
        result = approvals.approve(self.store, appr["id"])["result"]
        self.assertTrue(Path(result["shared_path"]).is_file())
        # shared 回流禁止再转共享
        c = self.store.create_line("C")
        with self.assertRaises(ValueError):
            approvals.request_share(self.store, b["id"], c["id"],
                                    result["shared_path"])


class TestConcurrency(Base):
    """修复6：竞态原子迁移。"""

    def test_concurrent_approve_once(self):
        a = self.store.create_line("A")
        b = self.store.create_line("B")
        appr = approvals.request_transfer(self.store, a["id"], b["id"], "任务")
        results = []

        def worker():
            try:
                approvals.approve(self.store, appr["id"])
                results.append("ok")
            except Exception:
                results.append("conflict")

        threads = [threading.Thread(target=worker) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(len(tasks_mod.list_tasks(self.store, b["id"])), 1)

    def test_concurrent_run_once(self):
        line = self.verified_line()
        self.store.start_line(line["id"])
        task = tasks_mod.create_task(self.store, line["id"], "任务")
        calls = []

        def fake_adapter(line_config, task_dict):
            calls.append(1)
            time.sleep(0.2)
            return {"summary": "完成", "artifacts": [], "cost_cny": 2.0}

        results = []
        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter",
                                  return_value=fake_adapter):
            def worker():
                results.append(self.app.run_task(line["id"], task["id"])[0])
            threads = [threading.Thread(target=worker) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(len(calls), 1)
        self.assertEqual(results.count(200), 1)
        self.assertEqual(self.store.spent_today(line["id"]), 2.0)


class TestGateConsistency(Base):
    """修复7：门禁一致性 + SSRF。"""

    def test_vendor_and_docker_and_expiry(self):
        vendor = self.root / "vendor" / "deer-flow"
        vendor.mkdir(parents=True)
        (vendor / "LICENSE").write_text("MIT")
        status = server.setup_status(self.store, self.root)
        check = {c["id"]: c for c in status["checks"]}
        self.assertFalse(check["deerflow_vendor"]["ok"])  # 只有 LICENSE 不够
        # docker 命令存在但守护进程不可达 → 不通过
        server._docker_cache.update(ts=0, result=None)
        with mock.patch.object(server.shutil, "which",
                               return_value="/usr/bin/docker"), \
                mock.patch.object(server.subprocess, "run",
                                  return_value=mock.Mock(returncode=1)):
            self.assertFalse(server.docker_status()["ok"])
        server._docker_cache.update(ts=0, result=None)
        # verified 过期
        line = self.verified_line()
        with self.store.connect_global() as conn:
            conn.execute("UPDATE lines SET model_verified_at=? WHERE id=?",
                         ("2020-01-01T00:00:00", line["id"]))
            conn.commit()
        after = self.store.get_line(line["id"])
        self.assertFalse(after["model"]["verified"])
        self.assertTrue(after["model"]["verified_expired"])

    def test_ssrf_and_redirect_and_non_json(self):
        port, seen = self.stub_model()
        result = server.check_model(f"http://127.0.0.1:{port}/v1",
                                    FAKE_KEY, "stub-model")
        self.assertFalse(result["ok"])  # 未勾选 allow_local 拒绝内网
        self.assertNotIn("auth", seen)  # 未发出请求
        result = server.check_model("http://169.254.169.254/latest",
                                    FAKE_KEY, "m", allow_local=True)
        self.assertFalse(result["ok"])  # 元数据地址永远拒绝
        # 重定向不跟随、不转发 Authorization
        target_port, target_seen = self.stub_model()
        redir_port, _ = self.stub_model(
            redirect_to=f"http://127.0.0.1:{target_port}/v1/models")
        result = server.check_model(f"http://127.0.0.1:{redir_port}/v1",
                                    FAKE_KEY, "stub-model", allow_local=True)
        self.assertFalse(result["ok"])
        self.assertIn("重定向", result["detail"])
        self.assertNotIn("auth", target_seen)
        # 200 非 JSON 不算通过
        bad_port, _ = self.stub_model(body=b"<html>ok</html>")
        result = server.check_model(f"http://127.0.0.1:{bad_port}/v1",
                                    FAKE_KEY, "stub-model", allow_local=True)
        self.assertFalse(result["ok"])


class TestApprovals(Base):
    """修复8：审批校验/摘要/失败重试。"""

    def test_direct_create_validated_and_external_pending_manual(self):
        line = self.store.create_line("付款线")
        with self.assertRaises(KeyError):  # 不存在的来源线直创被拒
            approvals.create_approval(self.store, "cross_line", {
                "from_line": "line-nope", "to_line": line["id"],
                "task_title": "x"})
        with self.assertRaises(ValueError):  # 付款无金额
            approvals.create_approval(self.store, "payment",
                                      {"summary": "付供应商"})
        appr = approvals.create_approval(self.store, "payment", {
            "summary": "付供应商货款", "amount_cny": 500,
            "line_id": line["id"]})
        self.assertIn("付款", appr["summary"])
        self.assertIn("500", appr["summary"])
        done = approvals.approve(self.store, appr["id"])
        self.assertEqual(done["status"], "approved_pending_manual")
        self.assertFalse(done["result"]["executed"])
        self.assertIn("未自动", done["result"]["note"])

    def test_delete_summary_and_failed_retry(self):
        a = self.store.create_line("来源")
        b = self.store.create_line("目标")
        src = self.store.line_dir(a["id"]) / "artifacts" / "f.txt"
        src.write_text("x", encoding="utf-8")
        appr = approvals.request_share(self.store, a["id"], b["id"], str(src))
        src.unlink()  # 执行时源文件没了 → failed 不卡死
        with self.assertRaises(approvals.ApprovalExecutionError):
            approvals.approve(self.store, appr["id"])
        failed = approvals.get_approval(self.store, appr["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["result"]["retryable"])
        src.write_text("x", encoding="utf-8")  # 修复后重试成功
        done = approvals.approve(self.store, appr["id"])
        self.assertEqual(done["status"], "approved")
        # 删线摘要写清删哪条线
        victim = self.store.create_line("要删的线")
        delete_appr = approvals.request_delete_line(self.store, victim["id"])
        self.assertIn("要删的线", delete_appr["summary"])


class TestFakeSettings(Base):
    """修复9：假设置落地。"""

    def test_acceptance_permissions_roles_persist_and_used(self):
        line = self.verified_line()
        updated = self.app.update_line(line["id"], {
            "acceptance": "交付物必须含来源链接",
            "permissions": {"allow_web_search": False}})
        self.assertEqual(updated["acceptance"], "交付物必须含来源链接")
        self.assertFalse(updated["permissions"]["allow_web_search"])
        roles = tasks_mod.list_roles(self.store, line["id"])
        roles[2]["prompt"] = "制作岗位专属提示词XYZ"
        roles[2]["deliverable"] = "交付物XYZ"
        tasks_mod.save_roles(self.store, line["id"], roles)
        self.assertEqual(tasks_mod.list_roles(
            self.store, line["id"])[2]["prompt"], "制作岗位专属提示词XYZ")
        # 执行时真实注入岗位提示词/验收/权限
        self.store.start_line(line["id"])
        task = tasks_mod.create_task(self.store, line["id"], "任务",
                                     assignee_role="制作")
        self.assertEqual(task["acceptance"], "交付物必须含来源链接")
        captured = {}

        def fake_adapter(line_config, task_dict):
            captured.update(task_dict["execution_context"])
            captured["line_acceptance_cfg"] = line_config["acceptance"]
            return {"summary": "完成", "artifacts": [], "cost_cny": 0}

        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter",
                                  return_value=fake_adapter):
            code, _ = self.app.run_task(line["id"], task["id"])
        self.assertEqual(code, 200)
        self.assertEqual(captured["role_prompt"], "制作岗位专属提示词XYZ")
        self.assertFalse(captured["permissions"]["allow_web_search"])

    def test_permission_switches_enforced(self):
        a = self.store.create_line("A")
        b = self.store.create_line("B")
        self.app.update_line(a["id"], {"permissions": {
            "allow_cross_line_request": False}})
        with self.assertRaises(ValueError):  # 关闭跨线请求后被拦
            approvals.request_transfer(self.store, a["id"], b["id"], "任务")
        self.app.update_line(a["id"], {"permissions": {
            "allow_cross_line_request": True}})
        # 关闭跨线审批需审批：先生成审批单，未批准前仍需审批
        updated = self.app.update_line(a["id"], {"permissions": {
            "require_approval_cross_line": False}})
        self.assertTrue(updated["permissions"]["require_approval_cross_line"])
        approval = updated["pending_permission_approval"]
        approvals.approve(self.store, approval["id"])
        self.assertFalse(self.store.get_line(
            a["id"])["permissions"]["require_approval_cross_line"])
        # 关闭后转交直接生效并留痕
        transfer = approvals.request_transfer(self.store, a["id"], b["id"],
                                              "直达任务")
        self.assertEqual(transfer["status"], "approved")
        self.assertEqual(len(tasks_mod.list_tasks(self.store, b["id"])), 1)
        # 删除审批不可关闭
        with self.assertRaises(ValueError):
            self.app.update_line(a["id"], {"permissions": {
                "require_approval_delete": False}})

    def test_clone_no_key_no_verified_and_budget_rules(self):
        line = self.verified_line(budget_daily_cny=42)
        clone = self.store.clone_line(line["id"], "副本")
        self.assertFalse(clone["model"]["has_api_key"])
        self.assertFalse(clone["model"]["verified"])
        self.assertEqual(self.store.create_line("默认预算")["budget_daily_cny"],
                         20)
        for bad in (0, -1, float("inf"), float("nan"), "abc"):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.store.create_line("坏预算", budget_daily_cny=bad)


class TestInputValidation(HttpBase):
    """修复10：输入校验 + CSV 注入。"""

    def test_body_limits_and_bad_json_and_conflict(self):
        code, _ = self.req_json("POST", "/api/lines", raw=b"{bad json")
        self.assertEqual(code, 400)
        code, _ = self.req_json("POST", "/api/lines",
                                raw=b'{"name":"x","budget_daily_cny":NaN}')
        self.assertEqual(code, 400)
        code, _ = self.req_json("POST", "/api/lines",
                                raw=b'{"name":"' + b"x" * (2 * 1024 * 1024)
                                + b'"}')
        self.assertEqual(code, 413)
        code, _ = self.req_json("POST", "/api/lines", {"name": ["x"]})
        self.assertEqual(code, 400)  # 类型校验，不再 str() 强转
        _, line = self.req_json("POST", "/api/lines", {"name": "岗位线"})
        code, body = self.req_json(
            "PUT", f"/api/lines/{line['id']}/roles",
            {"roles": [{"id": "r1", "name": "甲"},
                       {"id": "r1", "name": "乙"}]})
        self.assertEqual(code, 409)  # 重复 id 冲突不 500

    def test_csv_injection_nan_and_chinese_headers(self):
        records = [
            {"date": "2026-12-01", "vendor": "=2+5+cmd|' /C calc'!A0",
             "invoice_no": "INV-1", "item": "@SUM(1+1)", "qty": 1,
             "unit": 10, "tax_rate": 0.06, "total": 10.6},
            {"date": "2026-12-02", "vendor": "乙", "invoice_no": "INV-2",
             "item": "x", "qty": float("nan"), "unit": 10,
             "tax_rate": 13, "total": 10},
        ]
        result = invoice.validate_records(records)
        types = {a["type"] for a in result["anomalies"]}
        self.assertIn("invalid_number", types)  # NaN 行判异常
        self.assertIn("invalid_tax_rate", types)  # 税率 13 提示
        self.assertEqual(result["summary"]["clean_rows"], 1)
        out = invoice.write_ledger(records, self.root / "out")
        text = Path(out["csv_path"]).read_text(encoding="utf-8-sig")
        self.assertIn("日期,供应商,发票号", text)  # 中文表头
        self.assertIn("'=2+5", text)  # 公式注入转义
        self.assertIn("'@SUM", text)
        self.assertIn("合计", text)  # 汇总行


class TestDataDir(Base):
    """修复11：数据目录与权限。"""

    def test_default_dirs_and_permissions(self):
        with mock.patch.dict(os.environ, {"APPDATA": "/tmp/appdata"}), \
                mock.patch.object(sys, "platform", "win32"):
            os.environ.pop("MLA_DATA_DIR", None)
            self.assertEqual(str(default_data_dir()),
                             "/tmp/appdata/MultiLineAgent")
        with mock.patch.dict(os.environ,
                             {"XDG_DATA_HOME": "/tmp/xdg-data"}), \
                mock.patch.object(sys, "platform", "linux"):
            os.environ.pop("MLA_DATA_DIR", None)
            self.assertEqual(str(default_data_dir()),
                             "/tmp/xdg-data/multi-line-agent")
        line = self.store.create_line("权限线")
        self.assertEqual(stat.S_IMODE(os.stat(
            self.store.root).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(
            self.store.line_dir(line["id"])).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(
            self.store.global_db).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(
            self.store.line_dir(line["id"]) / "line.db").st_mode), 0o600)


class TestCostAccounting(Base):
    """修复12：成本记账。"""

    def _run_with_adapter(self, line, result):
        self.store.start_line(line["id"])
        task = tasks_mod.create_task(self.store, line["id"], "任务")
        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter",
                                  return_value=lambda c, t: result):
            return self.app.run_task(line["id"], task["id"]), task

    def test_usage_pricing_and_unknown(self):
        line = self.store.create_line("计价线", model={
            "base_url": "https://example.invalid/v1", "model": "m",
            "api_key": FAKE_KEY,
            "pricing": {"input_cny_per_1k": 1.0,
                        "output_cny_per_1k": 2.0}})
        self.store.set_model_verified(line["id"], True)
        (code, body), _ = self._run_with_adapter(line, {
            "summary": "完成", "artifacts": [],
            "usage": {"input_tokens": 1000, "output_tokens": 500}})
        self.assertEqual(code, 200)
        self.assertEqual(body["cost"]["cost_cny"], 2.0)  # 1*1 + 0.5*2
        self.assertEqual(self.store.spent_today(line["id"]), 2.0)
        # 无 usage → unknown 如实显示，不冒充 0
        (code, body), _ = self._run_with_adapter(
            self.store.get_line(line["id"]),
            {"summary": "完成2", "artifacts": []})
        self.assertFalse(body["cost"]["cost_known"])
        costs = guardrails.list_costs(self.store, line["id"])
        unknown = [c for c in costs["costs"] if not c["cost_known"]]
        self.assertEqual(len(unknown), 1)
        self.assertIsNone(unknown[0]["amount_cny"])
        self.assertTrue(costs["has_unknown_costs"])
        self.assertEqual(costs["spent_today_cny"], 2.0)


class TestImportBackup(Base):
    """修复13：导入校验与全量备份。"""

    def test_bad_import_rejected_and_backup_roundtrip(self):
        for bad in ({}, {"name": "坏导入"},
                    {"export_version": 1, "name": "x", "template": "blank",
                     "budget_daily_cny": 20, "roles": []}):
            with self.assertRaises(ValueError):
                self.store.import_line(bad)
        line = self.verified_line()
        task = tasks_mod.create_task(self.store, line["id"], "备份任务")
        tasks_mod.set_task_status(self.store, line["id"], task["id"],
                                  "running")
        guardrails.record_cost(self.store, line["id"], 3.5, "成本")
        backup = self.store.export_backup()
        self.assertNotIn(FAKE_KEY, json.dumps(backup))
        self.assertFalse(backup["contains_api_keys"])
        result = self.store.import_backup(backup)
        self.assertEqual(result["count"], 1)
        new_id = result["imported_lines"][0]["line_id"]
        restored = tasks_mod.list_tasks(self.store, new_id)
        self.assertEqual(restored[0]["status"], "pending")  # running 重置
        self.assertEqual(self.store.spent_today(new_id), 3.5)
        self.assertFalse(self.store.get_line(new_id)["model"]["has_api_key"])
        with self.assertRaises(ValueError):
            self.store.import_backup({"backup_version": 2, "lines": []})


if __name__ == "__main__":
    unittest.main()
