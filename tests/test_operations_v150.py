import os
import pathlib
import tempfile
import unittest
from datetime import datetime, timedelta

os.environ.setdefault("MLA_DISABLE_SCHEDULER", "1")

from app import guardrails, knowledge as kb, operations as ops
from app import tasks as tasks_mod
from app.errors import ValidationError
from app.server import App, setup_status
from app.store import Store

ROOT = pathlib.Path(__file__).resolve().parent.parent


class OperationsV150Test(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.store = Store(pathlib.Path(self.td.name) / "data")
        self.line = self.store.create_line(
            name="测试业务线", goal="整理台账", template="blank")
        self.store.start_line(self.line["id"])
        self.task = tasks_mod.create_task(
            self.store, self.line["id"], title="整理本月台账",
            assignee_role="production")

    def tearDown(self):
        self.td.cleanup()

    def test_diagnostics_and_onboarding_real_state(self):
        setup = setup_status(self.store, ROOT)
        d = ops.diagnostics(self.store, ROOT, setup)
        ids = {i["id"] for i in d["items"]}
        self.assertTrue({"model_pool", "knowledge", "dependencies",
                         "backup", "schedules", "line_health"} <= ids)
        self.assertEqual(d["ok"] + d["warn"] + d["bad"], len(d["items"]))
        ob = ops.onboarding(self.store)
        steps = {s["id"]: s["done"] for s in ob["steps"]}
        self.assertTrue(steps["line"])       # 真实线已建
        self.assertTrue(steps["dispatch"])   # 已有任务
        self.assertFalse(steps["knowledge"])
        kb.import_bytes(self.store.root, "资料.txt", "变压器容量".encode())
        ob2 = ops.onboarding(self.store)
        self.assertTrue({s["id"]: s["done"]
                         for s in ob2["steps"]}["knowledge"])
        ops.save_onboarding(self.store, {"dismissed": True})
        self.assertTrue(ops.onboarding(self.store)["dismissed"])

    def test_cost_board_by_line_role_model(self):
        guardrails.record_cost(self.store, self.line["id"], 2.5,
                               "调用", task_id=self.task["id"],
                               model="deepseek-flash")
        guardrails.record_unknown_cost(self.store, self.line["id"],
                                       "无用量", task_id=self.task["id"])
        board = ops.cost_board(self.store, 7)
        self.assertEqual(board["total_cny"], 2.5)
        self.assertEqual(board["unknown_count"], 1)
        self.assertEqual(board["by_line"][0]["name"], "测试业务线")
        self.assertEqual(board["by_role"][0]["role"], "production")
        self.assertEqual(board["by_model"][0]["model"], "deepseek-flash")
        self.assertEqual(len(board["by_date"]), 7)

    def test_results_preview_and_file_guard(self):
        d = tasks_mod.task_artifacts_dir(
            self.store, self.line["id"], self.task["id"])
        (d / "台账.csv").write_text("供应商,金额\n华东,100\n",
                                    encoding="utf-8")
        (d / "报告.md").write_text("# 月度报告\n结论正常", encoding="utf-8")
        (d / "图.png").write_bytes(b"\x89PNG")
        items = ops.list_results(self.store)["items"]
        kinds = {i["name"]: i["kind"] for i in items}
        self.assertEqual(kinds["台账.csv"], "table")
        self.assertEqual(kinds["报告.md"], "document")
        self.assertEqual(kinds["图.png"], "image")
        csv_item = next(i for i in items if i["name"] == "台账.csv")
        self.assertIn("华东", csv_item["preview_text"])
        data, ctype, name = ops.result_file(
            self.store, self.line["id"], self.task["id"], "图.png")
        self.assertEqual(name, "图.png")
        with self.assertRaises(ValidationError):
            ops.result_file(self.store, self.line["id"],
                            self.task["id"], "../line.db")
        with self.assertRaises(ValidationError):
            ops.result_file(self.store, self.line["id"],
                            self.task["id"], "不存在.txt")

    def test_schedules_crud_run_and_due(self):
        r = ops.save_schedule(self.store, {
            "line_id": self.line["id"], "title": "每日整理台账",
            "goal": "整理昨日票据", "assignee_role": "production",
            "freq": "daily", "at_time": "09:00"})
        sched = r["saved"]
        self.assertTrue(sched["next_run"])
        with self.assertRaises(ValidationError):
            ops.save_schedule(self.store, {
                "line_id": self.line["id"], "title": "x",
                "freq": "hourly", "at_time": "09:00"})
        with self.assertRaises(ValidationError):
            ops.save_schedule(self.store, {
                "line_id": self.line["id"], "title": "x",
                "assignee_role": "不存在的岗位", "at_time": "25:00"})
        run = ops.run_schedule_now(self.store, sched["id"])
        self.assertEqual(run["task"]["title"], "每日整理台账")
        self.assertTrue(run["task"]["input"]["scheduled"])
        # 到点自动派活
        items = ops.list_schedules(self.store)
        items[0]["next_run"] = (datetime.now()
                                - timedelta(minutes=1)).isoformat()
        ops._save_schedules(self.store, items)
        created = ops.run_due_schedules(self.store)
        self.assertEqual(len(created), 1)
        ops.delete_schedule(self.store, sched["id"])
        self.assertEqual(ops.list_schedules(self.store), [])

    def test_backup_create_reminder_restore(self):
        status = ops.backup_status(self.store)
        self.assertTrue(status["reminder_due"])
        created = ops.create_backup(self.store)
        self.assertTrue(created["created"].startswith("backup-"))
        self.assertFalse(ops.backup_status(self.store)["reminder_due"])
        with self.assertRaises(ValidationError):
            ops.restore_backup(self.store,
                               {"name": created["created"]})
        restored = ops.restore_backup(
            self.store, {"name": created["created"], "confirm": True})
        self.assertEqual(restored["count"], 1)
        self.assertEqual(len(self.store.list_lines()), 2)  # 导入新线
        ops.save_backup_settings(self.store, {"reminder_days": 3})
        self.assertEqual(ops.backup_status(self.store)["reminder_days"], 3)

    def test_health_and_overview(self):
        health = ops.health_board(self.store)
        self.assertEqual(len(health["lines"]), 1)
        self.assertIn(health["lines"][0]["level"],
                      ("健康", "关注", "风险"))
        self.assertIn("规则评分", health["lines"][0]["source"])
        setup = setup_status(self.store, ROOT)
        ov = ops.overview(self.store, setup)
        self.assertEqual(ov["line_count"], 1)
        self.assertIn("knowledge_docs", ov)
        self.assertIn("onboarding", ov)

    def test_frontend_v150_wiring(self):
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        js = (ROOT / "static/app.js").read_text(encoding="utf-8")
        css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        for token in ('data-view="operations"', 'data-view="tasks"',
                      'data-view="modelpool"', "nav-group",
                      "gstat-ready", "gstat-kb", "office-info-panel",
                      "btn-diagnostics-run", "form-schedule",
                      "results-preview", "v1.7.0"):
            self.assertIn(token, html)
        for token in ("loadOperations", "runDiagnostics", "loadCosts",
                      "previewResult", "loadSchedules", "loadBackup",
                      "loadHealth", "renderOfficeInfoPanel",
                      "/api/operations/"):
            self.assertIn(token, js)
        self.assertIn(".ops-hero", css)
        self.assertIn(".office-info-panel", css)

    def test_app_office_status_has_overview(self):
        app = App(store=self.store, project_root=ROOT)
        status = app.office_status()
        self.assertIn("overview", status)
        self.assertIn("health", status["lines"][0])


if __name__ == "__main__":
    unittest.main()
