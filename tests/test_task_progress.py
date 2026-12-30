import pathlib
import unittest
from datetime import datetime

from app.progress import line_flow, task_progress

ROOT = pathlib.Path(__file__).resolve().parent.parent


def task(status, **kw):
    base = {"id": "t1", "title": "整理台账", "status": status,
            "assignee_role": "production",
            "created_at": "2026-12-29T10:00:00",
            "updated_at": "2026-12-29T10:05:00",
            "heartbeat_at": "2026-12-29T10:02:00",
            "artifacts": [], "review_history": [], "error": ""}
    base.update(kw)
    return base


class TaskProgressTest(unittest.TestCase):
    def test_stages_from_real_status_no_fake_percent(self):
        now = datetime(2026, 12, 29, 10, 5)
        for status, stage in [("pending", "queued"), ("running", "executing"),
                              ("review", "review"), ("done", "done"),
                              ("rejected", "executing")]:
            pr = task_progress(task(status), now=now)
            self.assertEqual(pr["stage"], stage)
            self.assertNotIn("percent", pr)
            self.assertIn("非完成百分比", pr["note"])
            self.assertEqual(len(pr["segments"]), 4)
        pr = task_progress(task("running"), now=now)
        self.assertEqual(pr["elapsed"], "3 分 0 秒")
        self.assertEqual(pr["segments"][0]["state"], "done")
        self.assertEqual(pr["segments"][1]["state"], "current")

    def test_failed_and_rejected_segments(self):
        pr = task_progress(task("pending", error="模型超时"))
        self.assertEqual(pr["segments"][1]["state"], "failed")
        self.assertIn("模型超时", pr["current_action"])
        pr = task_progress(task("rejected", review_comment="金额对不上"))
        self.assertEqual(pr["segments"][1]["state"], "rejected")
        self.assertIn("金额对不上", pr["current_action"])

    def test_events_from_logs_history_artifacts(self):
        t = task("review", artifacts=["artifacts/a.xlsx"],
                 review_history=[{"approved": False, "comment": "补异常清单",
                                  "ts": "2026-12-29T10:03:00"}])
        logs = [{"action": "task_submitted_to_deerflow",
                 "input_summary": "整理台账", "ts": "2026-12-29T10:02:00"},
                {"action": "task_manual_start",
                 "input_summary": "别的任务", "ts": "2026-12-29T10:02:30"}]
        labels = [e["label"] for e in task_progress(t, logs)["events"]]
        self.assertIn("已提交智能体执行", labels)
        self.assertNotIn("人工开始执行", labels)
        self.assertTrue(any("审查打回" in x for x in labels))
        self.assertTrue(any("产物已生成" in x for x in labels))

    def test_line_flow_highlight_and_reject_edge(self):
        roles = [{"id": "r1", "name": "总控", "role": "controller"},
                 {"id": "r2", "name": "制作", "role": "production"},
                 {"id": "r3", "name": "审查", "role": "review"}]
        tasks = [task("running"), task("rejected", id="t2")]
        flow = line_flow(roles, tasks)
        self.assertEqual(flow["nodes"][1]["state"], "busy")
        self.assertTrue(any(e["kind"] == "reject" and e["active"]
                            for e in flow["edges"]))
        self.assertTrue(any(e["kind"] == "handoff" and e["active"]
                            for e in flow["edges"]))

    def test_frontend_wiring(self):
        app = (ROOT / "static/app.js").read_text(encoding="utf-8")
        for needle in ("taskProgressHtml", "lineFlowHtml", "taskEventsHtml",
                       "dashboard-active"):
            self.assertIn(needle, app)
        html = (ROOT / "static/index.html").read_text(encoding="utf-8")
        self.assertIn("进行中任务", html)
        self.assertIn("非完成百分比", html)
        office = (ROOT / "static/office3d.js").read_text(encoding="utf-8")
        self.assertIn("chip-progress", office)
        css = (ROOT / "static/style.css").read_text(encoding="utf-8")
        for needle in (".tp-seg", ".line-flow", ".flow-arrow.flow-active",
                       "prefers-reduced-motion"):
            self.assertIn(needle, css)
        server = (ROOT / "app/server.py").read_text(encoding="utf-8")
        self.assertIn("progress_mod.task_progress", server)
        self.assertIn("active_tasks", server)


if __name__ == "__main__":
    unittest.main()
