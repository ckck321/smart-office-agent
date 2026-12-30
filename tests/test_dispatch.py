"""派活对话框测试：派活落库/队列/优先级/交付物、上传资料落盘与任务关联、
取消/转派、未就绪排队提示、前端语音能力检测与草稿/模板静态校验。
运行：python3 -m unittest tests.test_dispatch -v
"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import materials as materials_mod  # noqa: E402
from app import server, tasks as tasks_mod  # noqa: E402
from app.errors import ConflictError, ValidationError  # noqa: E402
from app.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class DispatchStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.line = self.store.create_line("派活线", template="blank")

    def test_dispatch_lands_in_role_queue_with_priority_deliverable(self):
        task = tasks_mod.create_task(
            self.store, self.line["id"], title="整理台账",
            goal="把发票整理成台账", assignee_role="production",
            priority="high", deliverable="台账 Excel + 异常清单",
            input={"text": "把发票整理成台账", "materials": [],
                   "deadline": "2026-12-31T18:00", "budget_cny": 50,
                   "deliverable_format": "表格（Excel/CSV）"})
        self.assertEqual(task["status"], "pending")  # 排队中，不假装执行
        self.assertEqual(task["priority"], "high")
        self.assertEqual(task["deliverable"], "台账 Excel + 异常清单")
        self.assertEqual(task["input"]["budget_cny"], 50)
        queued = [t for t in tasks_mod.list_tasks(self.store, self.line["id"])
                  if t["assignee_role"] == "production"
                  and t["status"] == "pending"]
        self.assertEqual([t["id"] for t in queued], [task["id"]])

    def test_priority_order_and_validation(self):
        low = tasks_mod.create_task(self.store, self.line["id"], "低优",
                                    priority="low")
        high = tasks_mod.create_task(self.store, self.line["id"], "高优",
                                     priority="high")
        ordered = tasks_mod.list_tasks(self.store, self.line["id"])
        self.assertEqual(ordered[0]["id"], high["id"])
        self.assertEqual(ordered[-1]["id"], low["id"])
        with self.assertRaises(ValidationError):
            tasks_mod.create_task(self.store, self.line["id"], "坏优先级",
                                  priority="urgent")

    def test_cancel_and_reassign(self):
        task = tasks_mod.create_task(self.store, self.line["id"], "转派我",
                                     assignee_role="controller")
        moved = tasks_mod.reassign_task(self.store, self.line["id"],
                                        task["id"], "research")
        self.assertEqual(moved["assignee_role"], "research")
        self.assertEqual(moved["status"], "pending")
        with self.assertRaises(ValidationError):
            tasks_mod.reassign_task(self.store, self.line["id"],
                                    task["id"], "不存在的岗位")
        cancelled = tasks_mod.cancel_task(self.store, self.line["id"],
                                          task["id"])
        self.assertEqual(cancelled["status"], "cancelled")
        with self.assertRaises(ConflictError):
            tasks_mod.cancel_task(self.store, self.line["id"], task["id"])

    def test_material_upload_lands_and_associates(self):
        info = materials_mod.save_material(
            self.store, self.line["id"], "发票清单.csv",
            "date,total\n2026-12-01,113\n".encode())
        self.assertTrue(info["path"].startswith("materials/"))
        on_disk = self.store.line_dir(self.line["id"]) / info["path"]
        self.assertTrue(on_disk.is_file())
        cleaned = materials_mod.validate_task_materials(
            self.store, self.line["id"], [info["path"]])
        self.assertEqual(cleaned, [info["path"]])
        task = tasks_mod.create_task(
            self.store, self.line["id"], title="按资料整理",
            assignee_role="production",
            input={"text": "按资料整理", "materials": cleaned})
        self.assertEqual(task["input"]["materials"], [info["path"]])
        # 删除后关联校验如实报错
        materials_mod.delete_material(self.store, self.line["id"],
                                      info["path"])
        self.assertFalse(on_disk.exists())
        with self.assertRaises(ValidationError):
            materials_mod.validate_task_materials(
                self.store, self.line["id"], [info["path"]])

    def test_material_type_and_traversal_rejected(self):
        with self.assertRaises(ValidationError):
            materials_mod.save_material(self.store, self.line["id"],
                                        "evil.exe", b"MZ")
        with self.assertRaises(ValidationError):
            materials_mod.validate_task_materials(
                self.store, self.line["id"], ["../config.json"])
        with self.assertRaises(ValidationError):
            materials_mod.delete_material(self.store, self.line["id"],
                                          "config.json")


class DispatchHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.app = server.App(store=self.store)
        self.httpd = server.make_server(port=0, app=self.app)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)
        self.line = self.store.create_line("HTTP派活线", template="blank")

    def _request(self, method, path, body=None, raw=None, ctype=None):
        headers = {"X-MLA-Token": self.app.local_token}
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_upload_then_dispatch_queue_note_when_not_ready(self):
        name = urllib.parse.quote("商品资料.txt")
        code, info = self._request(
            "POST", f"/api/lines/{self.line['id']}/materials?name={name}",
            raw="商品卖点资料".encode(), ctype="application/octet-stream")
        self.assertEqual(code, 201, info)
        self.assertTrue(
            (self.store.line_dir(self.line["id"]) / info["path"]).is_file())
        code, task = self._request(
            "POST", f"/api/lines/{self.line['id']}/tasks",
            body={"title": "写文案", "goal": "按资料写文案",
                  "assignee_role": "production", "priority": "high",
                  "deliverable": "文案包",
                  "input": {"text": "按资料写文案",
                            "materials": [info["path"]],
                            "links": ["https://example.com"],
                            "deliverable_format": "文档（Word/Markdown）"}})
        self.assertEqual(code, 201, task)
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["input"]["materials"], [info["path"]])
        # 未就绪（无模型 Key）：如实排队提示，不假装执行
        self.assertFalse(task["dispatch"]["ready"])
        self.assertIn("排队", task["dispatch"]["queue_note"])
        self.assertIn("尚未执行", task["dispatch"]["queue_note"])
        # 办公室状态立即能看到该岗位排队任务
        code, office = self._request("GET", "/api/office/status")
        self.assertEqual(code, 200)
        roles = office["lines"][0]["roles"]
        production = [r for r in roles if r["role"] == "production"][0]
        self.assertEqual(production["task_counts"]["pending"], 1)
        self.assertEqual(production["state"], "queued")

    def test_upload_rejects_executable_and_no_token(self):
        code, body = self._request(
            "POST", f"/api/lines/{self.line['id']}/materials?name=evil.bat",
            raw=b"@echo hi", ctype="application/octet-stream")
        self.assertEqual(code, 400)
        self.assertIn("不支持的资料类型", body["error"])
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}"
            f"/api/lines/{self.line['id']}/materials?name=a.txt",
            data=b"hi", method="POST",
            headers={"Content-Type": "application/octet-stream"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)


class DispatchFrontendStaticTest(unittest.TestCase):
    """前端静态校验：语音能力检测降级、模板、草稿、上传入口真实存在。"""

    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "static" / "app.js").read_text()
        cls.html = (ROOT / "static" / "index.html").read_text()

    def test_voice_capability_detection_and_fallback_copy(self):
        self.assertIn("webkitSpeechRecognition", self.js)
        self.assertIn('recognition.lang = "zh-CN"', self.js)
        self.assertIn("不支持语音识别", self.js)  # 降级如实提示
        self.assertIn("语音输入", self.js)

    def test_templates_draft_and_upload_entry(self):
        self.assertIn("DISPATCH_TEMPLATES", self.js)
        self.assertIn("常用模板一键填充", self.js)
        self.assertIn("mla-dispatch-draft", self.js)  # 草稿自动保存
        self.assertIn("草稿已自动保存", self.js)
        self.assertIn("dispatch-dropzone", self.js)  # 拖拽上传
        self.assertIn("上传资料", self.js)
        self.assertIn("派给总控自动拆分", self.js)
        self.assertIn("交付物格式", self.js)
        self.assertIn("截止时间", self.js)
        self.assertIn("预算上限", self.js)
        self.assertIn("参考链接", self.js)

    def test_dispatch_entry_and_rename(self):
        self.assertIn("＋ 派活", self.html)
        self.assertIn("智能办公室 Agent", self.html)
        self.assertNotIn("多线 Agent", self.html)
        self.assertIn("给", self.js)
        self.assertIn("派活", self.js)


if __name__ == "__main__":
    unittest.main()
