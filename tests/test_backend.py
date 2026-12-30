"""后端自动化测试（标准库 unittest）。

测试替身只出现在本文件：本地 stub 模型端点、假 DeerFlow 适配层。
产品代码无模拟/降级运行模式。
运行：python3 -m unittest discover -s tests -v
"""
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import approvals, guardrails, invoice, quality, server  # noqa: E402
from app import tasks as tasks_mod  # noqa: E402
from app.store import Store  # noqa: E402

FAKE_KEY = "sk-test-1234567890abcdef"


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / "data")


class TestLineIsolationAndClone(StoreTestCase):
    def test_isolation(self):
        a = self.store.create_line("线A", template="blank")
        b = self.store.create_line("线B", template="research_report")
        # 独立目录与独立 SQLite
        self.assertTrue((self.store.line_dir(a["id"]) / "line.db").is_file())
        self.assertTrue((self.store.line_dir(b["id"]) / "line.db").is_file())
        self.assertNotEqual(self.store.line_dir(a["id"]),
                            self.store.line_dir(b["id"]))
        # 任务/成本/日志互不可见
        tasks_mod.create_task(self.store, a["id"], "A的任务")
        guardrails.record_cost(self.store, a["id"], 3.5, "测试成本")
        guardrails.log_event(self.store, a["id"], "only_in_a")
        self.assertEqual(len(tasks_mod.list_tasks(self.store, a["id"])), 1)
        self.assertEqual(len(tasks_mod.list_tasks(self.store, b["id"])), 0)
        self.assertEqual(self.store.spent_today(a["id"]), 3.5)
        self.assertEqual(self.store.spent_today(b["id"]), 0)
        self.assertEqual([l["action"] for l in
                          guardrails.list_logs(self.store, b["id"])], [])
        # 岗位卡默认四张
        roles = tasks_mod.list_roles(self.store, a["id"])
        self.assertEqual([r["name"] for r in roles],
                         ["总控", "研究", "制作", "审查"])

    def test_clone_copies_config_and_roles_not_tasks(self):
        a = self.store.create_line("原线", goal="目标", template="invoice_ocr",
                                   budget_daily_cny=42)
        tasks_mod.create_task(self.store, a["id"], "不应被复制的任务")
        guardrails.record_cost(self.store, a["id"], 9)
        clone = self.store.clone_line(a["id"], "副本线")
        self.assertNotEqual(clone["id"], a["id"])
        self.assertEqual(clone["goal"], "目标")
        self.assertEqual(clone["budget_daily_cny"], 42)
        self.assertEqual(len(tasks_mod.list_roles(self.store, clone["id"])), 4)
        self.assertEqual(tasks_mod.list_tasks(self.store, clone["id"]), [])
        self.assertEqual(self.store.spent_today(clone["id"]), 0)

    def test_start_stop(self):
        a = self.store.create_line("启停线")
        self.assertEqual(a["status"], "stopped")
        self.assertEqual(self.store.start_line(a["id"])["status"], "running")
        self.assertEqual(self.store.stop_line(a["id"])["status"], "stopped")

    def test_roles_crud(self):
        a = self.store.create_line("岗位线")
        added = tasks_mod.add_role(self.store, a["id"],
                                   {"name": "客服", "responsibility": "答疑",
             "deliverable": "答疑记录", "acceptance": "问题有明确答复"})
        self.assertEqual(len(tasks_mod.list_roles(self.store, a["id"])), 5)
        updated = tasks_mod.update_role(self.store, a["id"], added["id"],
                                        {"responsibility": "答疑与售后"})
        self.assertEqual(updated["responsibility"], "答疑与售后")
        tasks_mod.delete_role(self.store, a["id"], added["id"])
        self.assertEqual(len(tasks_mod.list_roles(self.store, a["id"])), 4)


class TestKeyHandling(StoreTestCase):
    def test_masked_export_no_plaintext_and_config_600(self):
        a = self.store.create_line(
            "密钥线", model={"base_url": "https://example.invalid/v1",
                             "model": "m1", "api_key": FAKE_KEY})
        full = self.store.get_line(a["id"])
        self.assertNotIn(FAKE_KEY, json.dumps(full))
        self.assertIn("****", full["model"]["api_key_masked"])
        self.assertTrue(full["model"]["has_api_key"])
        exported = self.store.export_line(a["id"])
        self.assertNotIn(FAKE_KEY, json.dumps(exported))
        self.assertNotIn("api_key", exported["model"])
        cfg = self.store.line_dir(a["id"]) / "config.json"
        self.assertEqual(stat.S_IMODE(os.stat(cfg).st_mode), 0o600)
        # 导入不带 Key、未验证
        imported = self.store.import_line(exported)
        self.assertFalse(imported["model"]["has_api_key"])
        self.assertFalse(imported["model"]["verified"])
        # 改模型配置后验证作废
        self.store.set_model_verified(a["id"], True)
        self.store.update_line(a["id"], {"model": {"model": "m2"}})
        self.assertFalse(self.store.get_line(a["id"])["model"]["verified"])


class TestTaskFlow(StoreTestCase):
    def test_pending_running_review_done_and_rejected(self):
        a = self.store.create_line("任务线")
        t = tasks_mod.create_task(self.store, a["id"], "任务1",
                                  assignee_role="制作")
        self.assertEqual(t["status"], "pending")
        # 未进 review 不能审查
        with self.assertRaises(ValueError):
            tasks_mod.review_task(self.store, a["id"], t["id"], True)
        tasks_mod.set_task_status(self.store, a["id"], t["id"], "running")
        path = str(tasks_mod.task_artifacts_dir(
            self.store, a["id"], t["id"]) / "方案.html")
        quality.generate_sample_document(path)
        t = tasks_mod.submit_receipt(self.store, a["id"], t["id"],
                                     summary="完成", artifacts=[path],
                                     manual=True)
        self.assertTrue(t["receipt_manual"])
        self.assertEqual(t["receipt_type"], "manual")
        self.assertEqual(t["status"], "review")
        artifacts = tasks_mod.list_artifacts(self.store, a["id"], t["id"])
        self.assertEqual(len(artifacts), 1)
        self.assertTrue(artifacts[0]["exists"])
        self.assertGreater(artifacts[0]["size"], 0)
        t = tasks_mod.review_task(self.store, a["id"], t["id"], True, "通过")
        self.assertEqual(t["status"], "done")
        # 打回路径
        t2 = tasks_mod.create_task(self.store, a["id"], "任务2")
        # pending 不能直接回执；人工执行须先 manual_start
        with self.assertRaises(ValueError):
            tasks_mod.submit_receipt(self.store, a["id"], t2["id"],
                                     summary="x", manual=True)
        tasks_mod.manual_start(self.store, a["id"], t2["id"])
        tasks_mod.submit_receipt(self.store, a["id"], t2["id"], summary="x",
                                 manual=True)
        t2 = tasks_mod.review_task(self.store, a["id"], t2["id"], False, "重做")
        self.assertEqual(t2["status"], "rejected")
        self.assertEqual(t2["review_comment"], "重做")
        # 打回后可重新提交回执，理由保留可查
        t2 = tasks_mod.resubmit_receipt(self.store, a["id"], t2["id"],
                                        summary="已重做", manual=True)
        self.assertEqual(t2["status"], "review")
        self.assertEqual(t2["review_history"][-1]["comment"], "重做")


class TestApprovals(StoreTestCase):
    def test_cross_line_transfer_only_after_approve(self):
        a = self.store.create_line("来源线")
        b = self.store.create_line("目标线")
        appr = approvals.request_transfer(self.store, a["id"], b["id"],
                                          "转交任务", {"goal": "做事"})
        self.assertEqual(tasks_mod.list_tasks(self.store, b["id"]), [])
        done = approvals.approve(self.store, appr["id"])
        self.assertEqual(done["status"], "approved")
        tasks_b = tasks_mod.list_tasks(self.store, b["id"])
        self.assertEqual(len(tasks_b), 1)
        self.assertEqual(tasks_b[0]["title"], "转交任务")
        with self.assertRaises(ValueError):  # 不能重复审批
            approvals.approve(self.store, appr["id"])

    def test_transfer_rejected_creates_nothing(self):
        a = self.store.create_line("来源线")
        b = self.store.create_line("目标线")
        appr = approvals.request_transfer(self.store, a["id"], b["id"], "任务")
        approvals.reject(self.store, appr["id"], "不批准")
        self.assertEqual(tasks_mod.list_tasks(self.store, b["id"]), [])

    def test_share_only_after_approve_and_path_guard(self):
        a = self.store.create_line("来源线")
        b = self.store.create_line("目标线")
        src = self.store.line_dir(a["id"]) / "artifacts" / "素材.txt"
        src.write_text("素材", encoding="utf-8")
        appr = approvals.request_share(self.store, a["id"], b["id"], str(src))
        self.assertEqual(approvals.list_shares(self.store, b["id"]), [])
        result = approvals.approve(self.store, appr["id"])["result"]
        self.assertTrue(Path(result["shared_path"]).is_file())
        self.assertEqual(len(approvals.list_shares(self.store, b["id"])), 1)
        with self.assertRaises(ValueError):  # 线目录外路径拒绝
            approvals.request_share(self.store, a["id"], b["id"], "/etc/hosts")

    def test_delete_requires_approval(self):
        a = self.store.create_line("待删线")
        appr = approvals.request_delete_line(self.store, a["id"])
        self.assertTrue(self.store.line_exists(a["id"]))  # 批准前还在
        approvals.approve(self.store, appr["id"])
        self.assertFalse(self.store.line_exists(a["id"]))
        self.assertFalse(self.store.line_dir(a["id"]).exists())


class TestBudget(StoreTestCase):
    def test_over_budget_auto_stop_and_gate(self):
        a = self.store.create_line("预算线", budget_daily_cny=10)
        self.store.start_line(a["id"])
        status = guardrails.record_cost(self.store, a["id"], 6, "第一笔")
        self.assertFalse(status["auto_stopped"])
        status = guardrails.record_cost(self.store, a["id"], 5, "第二笔")
        self.assertTrue(status["over_budget"])
        self.assertTrue(status["auto_stopped"])
        self.assertEqual(self.store.get_line(a["id"])["status"], "stopped")
        with self.assertRaises(guardrails.BudgetExceeded):
            guardrails.ensure_can_run(self.store, a["id"])
        costs = guardrails.list_costs(self.store, a["id"])
        self.assertEqual(costs["spent_today_cny"], 11)
        self.assertEqual(len(costs["costs"]), 2)
        actions = [l["action"] for l in guardrails.list_logs(self.store, a["id"])]
        self.assertIn("budget_exceeded_auto_stop", actions)


class TestInvoice(unittest.TestCase):
    def test_three_anomaly_types(self):
        result = invoice.validate_records(invoice.SAMPLE_RECORDS)
        self.assertEqual(result["summary"]["total_records"], 8)
        types = {a["type"] for a in result["anomalies"]}
        self.assertEqual(types, {"duplicate_invoice_no", "missing_tax_rate",
                                 "amount_mismatch"})
        by_no = {a["invoice_no"]: a for a in result["anomalies"]}
        self.assertEqual(by_no["INV-1001"]["type"], "duplicate_invoice_no")
        self.assertEqual(by_no["INV-1005"]["type"], "missing_tax_rate")
        mismatch = by_no["INV-1007"]
        self.assertIn("140.45", mismatch["detail"])
        self.assertIn("150.00", mismatch["detail"])
        # 容差内不报异常
        ok = invoice.validate_records([
            {"invoice_no": "X1", "qty": 3, "unit": 33.33,
             "tax_rate": 0.06, "total": 105.99}])
        self.assertEqual(ok["anomalies"], [])

    def test_write_ledger_csv_and_xlsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = invoice.run_sample(Path(tmp) / "out")
            self.assertTrue(Path(result["csv_path"]).is_file())
            self.assertTrue(Path(result["anomalies_csv_path"]).is_file())
            csv_text = Path(result["csv_path"]).read_text(encoding="utf-8-sig")
            self.assertIn("INV-1007", csv_text)
            self.assertIn("140.45", csv_text)
            try:
                import openpyxl  # noqa: F401
            except ImportError:
                self.assertFalse(result["xlsx_available"])
                self.assertIsNone(result["xlsx_path"])
            else:
                self.assertTrue(result["xlsx_available"])
                self.assertTrue(Path(result["xlsx_path"]).is_file())


class HttpTestCase(StoreTestCase):
    def setUp(self):
        super().setUp()
        # project_root 指向空临时目录：vendor 必然缺失，门禁必然未就绪
        app = server.App(store=self.store, project_root=self.root,
                         static_dir=self.root / "static")
        self.app = app
        self.httpd = server.make_server(port=0, app=app)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))

    def req(self, method, path, body=None, headers=None, raw_data=None):
        data = raw_data if raw_data is not None else (
            json.dumps(body).encode() if body is not None else None)
        if method in ("POST", "PUT", "DELETE") and data is None:
            data = b"{}"
        hdrs = {"Content-Type": "application/json",
                "X-MLA-Token": self.app.local_token}
        if headers is not None:
            hdrs = headers
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
            headers=hdrs)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())


class TestHttpGateAndApi(HttpTestCase):
    def test_setup_status_and_run_gate_409(self):
        code, status = self.req("GET", "/api/setup/status")
        self.assertEqual(code, 200)
        self.assertFalse(status["ready"])
        ids = [c["id"] for c in status["checks"]]
        # 沙箱模式决策：默认 local，检查项为 sandbox（不再是 docker 必填）
        self.assertEqual(ids, ["python_runtime", "data_dir_writable",
                               "deerflow_vendor", "sandbox", "model_api"])
        self.assertEqual(status["sandbox"]["mode"], "local")
        self.assertNotIn("docker", ids)
        code, line = self.req("POST", "/api/lines",
                              {"name": "门禁线", "template": "blank"})
        self.assertEqual(code, 201)
        code, task = self.req("POST", f"/api/lines/{line['id']}/tasks",
                              {"title": "普通任务", "assignee_role": "制作"})
        self.assertEqual(code, 201)
        code, body = self.req(
            "POST", f"/api/lines/{line['id']}/tasks/{task['id']}/run", {})
        self.assertEqual(code, 409)
        missing_ids = [m["id"] for m in body["missing"]]
        self.assertIn("model_api", missing_ids)
        self.assertIn("deerflow_vendor", missing_ids)
        # 默认 local 未确认风险：sandbox 未就绪；无 Docker 不再是缺项
        self.assertIn("sandbox", missing_ids)
        self.assertNotIn("docker", missing_ids)
        # 任务未被假装执行
        code, tasks = self.req("GET", f"/api/lines/{line['id']}/tasks")
        self.assertEqual(tasks[0]["status"], "pending")

    def test_delete_line_409_then_approve(self):
        _, line = self.req("POST", "/api/lines", {"name": "删线测试"})
        code, body = self.req("DELETE", f"/api/lines/{line['id']}")
        self.assertEqual(code, 409)
        self.assertTrue(body["approval_id"])
        code, lines = self.req("GET", "/api/lines")
        self.assertEqual(len(lines), 1)  # 未批准前还在
        code, _ = self.req("POST",
                           f"/api/approvals/{body['approval_id']}/approve", {})
        self.assertEqual(code, 200)
        code, lines = self.req("GET", "/api/lines")
        self.assertEqual(lines, [])

    def test_sample_invoice_endpoint_and_invoice_task(self):
        code, result = self.req("POST", "/api/sample/invoice-ledger/run", {})
        self.assertEqual(code, 200)
        self.assertEqual(result["summary"]["anomaly_count"], 3)
        self.assertTrue(Path(result["csv_path"]).is_file())
        # 发票线真实任务：必须带真实 records 且线已启动（样品不冒充）
        _, line = self.req("POST", "/api/lines",
                           {"name": "发票线", "template": "invoice_ocr"})
        _, bad = self.req("POST", f"/api/lines/{line['id']}/tasks",
                          {"title": "客户发票台账", "input": {"sample": True}})
        code, _ = self.req(
            "POST", f"/api/lines/{line['id']}/tasks/{bad['id']}/run", {})
        self.assertEqual(code, 400)  # 样品标记挂真实任务被拒
        self.req("POST", f"/api/lines/{line['id']}/start", {})
        _, task = self.req("POST", f"/api/lines/{line['id']}/tasks",
                           {"title": "发票台账校验",
                            "input": {"records": invoice.SAMPLE_RECORDS}})
        code, body = self.req(
            "POST", f"/api/lines/{line['id']}/tasks/{task['id']}/run", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["engine"], "local_invoice_validator")
        self.assertEqual(body["task"]["status"], "review")
        self.assertEqual(body["task"]["receipt_type"], "local_invoice")
        code, artifacts = self.req(
            "GET", f"/api/lines/{line['id']}/tasks/{task['id']}/artifacts")
        self.assertTrue(any(a["name"].endswith(".csv") for a in artifacts))

    def test_dashboard_and_export(self):
        _, line = self.req("POST", "/api/lines", {
            "name": "看板线",
            "model": {"base_url": "https://example.invalid/v1",
                      "model": "m", "api_key": FAKE_KEY}})
        code, dash = self.req("GET", "/api/dashboard")
        self.assertEqual(code, 200)
        self.assertEqual(dash["pending_approvals"], 0)
        self.assertEqual(len(dash["lines"]), 1)
        code, exported = self.req("GET", f"/api/lines/{line['id']}/export")
        self.assertNotIn(FAKE_KEY, json.dumps(exported))


class TestCheckModelAndAdapter(HttpTestCase):
    def _stub_model_server(self):
        seen = {}

        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen["path"] = self.path
                seen["auth"] = self.headers.get("Authorization")
                body = json.dumps({"data": [{"id": "stub-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close()))
        return httpd.server_address[1], seen

    def test_check_model_real_request_no_key_echo(self):
        port, seen = self._stub_model_server()
        _, line = self.req("POST", "/api/lines", {"name": "模型线"})
        code, result = self.req("POST", "/api/setup/check-model", {
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_key": FAKE_KEY, "model": "stub-model",
            "line_id": line["id"], "allow_local": True})
        self.assertEqual(code, 200)
        self.assertTrue(result["ok"], result)
        self.assertNotIn(FAKE_KEY, json.dumps(result))
        self.assertEqual(seen["path"], "/v1/models")
        self.assertEqual(seen["auth"], f"Bearer {FAKE_KEY}")
        # 验证结论落库，Key 只在 config.json
        self.assertTrue(self.store.get_line(line["id"])["model"]["verified"])
        # 模型不存在时如实报失败
        code, result = self.req("POST", "/api/setup/check-model", {
            "base_url": f"http://127.0.0.1:{port}/v1",
            "api_key": FAKE_KEY, "model": "no-such-model",
            "allow_local": True})
        self.assertFalse(result["ok"])
        # 连不上的服务如实报失败
        code, result = self.req("POST", "/api/setup/check-model", {
            "base_url": "http://127.0.0.1:1/v1", "api_key": FAKE_KEY,
            "model": "x", "allow_local": True})
        self.assertFalse(result["ok"])

    def test_adapter_missing_is_explicit_error_not_fake_success(self):
        _, line = self.req("POST", "/api/lines", {
            "name": "适配线",
            "model": {"base_url": "https://example.invalid/v1",
                      "model": "m", "api_key": FAKE_KEY}})
        self.store.set_model_verified(line["id"], True)
        self.req("POST", f"/api/lines/{line['id']}/start", {})
        _, task = self.req("POST", f"/api/lines/{line['id']}/tasks",
                           {"title": "智能体任务"})
        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(
                    server, "load_adapter",
                    side_effect=server.AdapterMissing("适配层未就绪")):
            code, body = self.req(
                "POST", f"/api/lines/{line['id']}/tasks/{task['id']}/run", {})
        self.assertEqual(code, 503)
        self.assertIn("未就绪", body["error"])
        _, tasks = self.req("GET", f"/api/lines/{line['id']}/tasks")
        self.assertEqual(tasks[0]["status"], "pending")  # 未假装跑通

    def test_adapter_success_flow_with_test_double(self):
        _, line = self.req("POST", "/api/lines", {
            "name": "适配线2", "budget_daily_cny": 10,
            "model": {"base_url": "https://example.invalid/v1",
                      "model": "m", "api_key": FAKE_KEY}})
        self.store.set_model_verified(line["id"], True)
        self.req("POST", f"/api/lines/{line['id']}/start", {})
        _, task = self.req("POST", f"/api/lines/{line['id']}/tasks",
                           {"title": "智能体任务"})

        def fake_run_task(line_config, task_dict):
            self.assertIn("api_key", line_config["model"])
            return {"summary": "替身回执", "artifacts": [], "cost_cny": 1.25}

        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter",
                                  return_value=fake_run_task):
            code, body = self.req(
                "POST", f"/api/lines/{line['id']}/tasks/{task['id']}/run", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["task"]["status"], "review")
        self.assertEqual(self.store.spent_today(line["id"]), 1.25)

    def test_adapter_running_status_keeps_task_running(self):
        # 适配层返回 status=running（已提交 DeerFlow、无回执）时
        # 任务保持 running，不冒充完成
        _, line = self.req("POST", "/api/lines", {
            "name": "适配线3",
            "model": {"base_url": "https://example.invalid/v1",
                      "model": "m", "api_key": FAKE_KEY}})
        self.store.set_model_verified(line["id"], True)
        self.req("POST", f"/api/lines/{line['id']}/start", {})
        _, task = self.req("POST", f"/api/lines/{line['id']}/tasks",
                           {"title": "长任务"})

        def fake_run_task(line_config, task_dict, data_root=None, api_key=""):
            self.assertTrue(line_config["model"]["api_key_set"] in (True, False))
            return {"status": "running", "engine": "deerflow",
                    "note": "已提交"}

        ready = {"ready": True, "checks": []}
        with mock.patch.object(server, "setup_status", return_value=ready), \
                mock.patch.object(server, "load_adapter",
                                  return_value=fake_run_task):
            code, body = self.req(
                "POST", f"/api/lines/{line['id']}/tasks/{task['id']}/run", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["task"]["status"], "running")


if __name__ == "__main__":
    unittest.main()
